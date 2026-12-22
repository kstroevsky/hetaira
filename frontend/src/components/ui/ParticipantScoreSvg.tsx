import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'

import { fetchConversationGraph } from '../../api/client'
import type { MessageItem } from '../../api/types'
import { pluralRu } from './pluralRu'
import { QuoteStrip } from './QuoteStrip'
import { useRovingMarks } from './useRovingMarks'

type PartnerEntry = {
  participant_id: string
  display_name: string
  pair_key: string
  sent_to_partner: number
  received_from_partner: number
}

export type ParticipantScoreSvgProps = {
  corpusId: string
  snapshotId: string
  participantId: string
  participantName: string
  messages?: MessageItem[]
  topPartners: PartnerEntry[]
  onOpenMessage?: (messageId: string) => void
}

const SESSION_GAP_MS = 8 * 60 * 60 * 1000
const MONTHS_GEN = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
]

function formatShortSessionDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  return `${d.getUTCDate()} ${MONTHS_GEN[d.getUTCMonth()]}`
}

function shortenLaneName(name: string): string {
  const compact = name.replace('(телефон)', '(тел.)').trim()
  return compact.length > 18 ? `${compact.slice(0, 17)}…` : compact
}

type ScoreNode = {
  id: string
  externalId: string
  senderKey: string
  senderName: string
  unresolved: boolean
  sentAt: string
  ts: number
  text: string
  replyCount: number
  sessionIdx: number
}

export function ParticipantScoreSvg({
  corpusId,
  snapshotId,
  participantId,
  participantName,
  messages,
  topPartners,
  onOpenMessage,
}: ParticipantScoreSvgProps) {
  const hasMessages = Boolean(messages && messages.length > 0)

  const graphQuery = useQuery({
    queryKey: ['conversation-graph-for-score', corpusId, snapshotId],
    queryFn: () => fetchConversationGraph(corpusId),
    enabled: Boolean(corpusId && hasMessages),
    retry: false,
    staleTime: 60_000,
  })

  // Strict snapshot isolation: only consume conversation-graph edges when the run matches snapshotId.
  const matchingGraph =
    graphQuery.data &&
    graphQuery.data.run?.snapshot_id === snapshotId &&
    Array.isArray(graphQuery.data.messages) &&
    graphQuery.data.messages.length > 0
      ? graphQuery.data
      : null

  const model = useMemo(() => {
    const rawList: Array<{
      id: string
      externalId: string
      senderId: string | null
      senderName: string
      sentAt: string
      text: string
      replyCount: number
    }> = matchingGraph
      ? matchingGraph.messages.map((m) => ({
          id: m.id,
          externalId: m.external_id,
          senderId: m.sender_id,
          senderName: m.sender_name,
          sentAt: m.sent_at,
          text: m.text,
          replyCount: 0,
        }))
      : (messages ?? []).map((m) => ({
          id: m.id,
          externalId: m.external_id,
          senderId: m.sender_id,
          senderName: m.sender_name,
          sentAt: m.sent_at,
          text: m.text,
          replyCount: m.reply_count,
        }))

    if (rawList.length === 0) return null

    const sorted = rawList
      .map((m) => ({
        ...m,
        ts: new Date(m.sentAt).getTime(),
      }))
      .sort((a, b) => a.ts - b.ts || a.id.localeCompare(b.id))

    const edges = matchingGraph ? matchingGraph.explicit_replies : []
    const incomingByTarget = new Map<string, Array<{ sourceId: string; sourceSenderId: string | null }>>()
    const outgoingTargetBySource = new Map<string, string>()
    const byId = new Map(sorted.map((m) => [m.id, m]))

    for (const edge of edges) {
      const src = byId.get(edge.source_message_id)
      const tgt = byId.get(edge.target_message_id)
      if (!src || !tgt) continue
      outgoingTargetBySource.set(edge.source_message_id, edge.target_message_id)
      const list = incomingByTarget.get(edge.target_message_id) ?? []
      list.push({ sourceId: edge.source_message_id, sourceSenderId: src.senderId })
      incomingByTarget.set(edge.target_message_id, list)
    }

    // Build session breaks (8h gap)
    const sessions: Array<{ idx: number; label: string }> = []
    const nodes: ScoreNode[] = []
    let prevTs: number | null = null
    let sessionIdx = -1

    for (const m of sorted) {
      if (prevTs === null || m.ts - prevTs > SESSION_GAP_MS) {
        sessionIdx += 1
        sessions.push({ idx: sessionIdx, label: formatShortSessionDate(m.sentAt) })
      }
      prevTs = m.ts
      const senderKey = m.senderId ?? '__unresolved__'
      nodes.push({
        id: m.id,
        externalId: m.externalId,
        senderKey,
        senderName: m.senderId ? m.senderName : 'Автор неизвестен',
        unresolved: m.senderId === null,
        sentAt: m.sentAt,
        ts: m.ts,
        text: m.text,
        replyCount: matchingGraph ? (incomingByTarget.get(m.id)?.length ?? 0) : m.replyCount,
        sessionIdx,
      })
    }

    // Determine lanes: selected participant first, then partners sorted by dyad volume, then others, then unresolved last
    const partnerOrder = new Map<string, number>()
    topPartners.forEach((p, i) => partnerOrder.set(p.participant_id, i))

    const seenSenders = new Map<string, { key: string; name: string; count: number }>()
    for (const n of nodes) {
      const existing = seenSenders.get(n.senderKey)
      if (existing) {
        existing.count += 1
      } else {
        seenSenders.set(n.senderKey, { key: n.senderKey, name: n.senderName, count: 1 })
      }
    }

    const otherLanes = Array.from(seenSenders.values())
      .filter((s) => s.key !== participantId && s.key !== '__unresolved__')
      .sort((a, b) => {
        const pa = partnerOrder.get(a.key)
        const pb = partnerOrder.get(b.key)
        if (pa !== undefined && pb !== undefined) return pa - pb
        if (pa !== undefined) return -1
        if (pb !== undefined) return 1
        return b.count - a.count || a.name.localeCompare(b.name, 'ru')
      })

    const maxOtherLanes = 9
    const visibleOthers = otherLanes.slice(0, maxOtherLanes)
    const visibleSet = new Set([participantId, ...visibleOthers.map((l) => l.key)])
    const hasUnresolved = seenSenders.has('__unresolved__')
    if (hasUnresolved) visibleSet.add('__unresolved__')

    const lanes: Array<{ key: string; name: string }> = [
      { key: participantId, name: participantName },
      ...visibleOthers.map((l) => ({ key: l.key, name: l.name })),
      ...(hasUnresolved ? [{ key: '__unresolved__', name: 'Автор неизвестен' }] : []),
    ]

    // Downsample gracefully only if archive is very large (> 180 messages)
    const visibleNodes = nodes.filter((n) => visibleSet.has(n.senderKey))
    const ownNodes = visibleNodes.filter((n) => n.senderKey === participantId)
    if (ownNodes.length === 0) return null

    const stride = visibleNodes.length > 180 ? Math.ceil(visibleNodes.length / 180) : 1
    const plotNodes =
      stride === 1
        ? visibleNodes
        : visibleNodes.filter((n, idx) => n.senderKey === participantId || idx % stride === 0)

    const W = 820
    const L = 136
    const R = 18
    const T = 32
    const lh = 32
    const sessionCount = Math.max(1, sessions.length)
    const gap = sessionCount > 6 ? 10 : 18
    const totalGaps = Math.max(0, sessionCount - 1) * gap
    const step = (W - L - R - totalGaps) / Math.max(1, plotNodes.length)

    const xById = new Map<string, number>()
    const sessionHeads: Array<{ x: number; label: string }> = []
    let cx = L + 8
    let lastSess = -1

    for (const node of plotNodes) {
      if (node.sessionIdx !== lastSess) {
        if (lastSess !== -1) cx += gap
        sessionHeads.push({ x: cx, label: sessions[node.sessionIdx]?.label ?? '' })
        lastSess = node.sessionIdx
      }
      xById.set(node.id, cx)
      cx += step
    }

    const laneIdx = new Map(lanes.map((l, idx) => [l.key, idx]))
    const yOf = (key: string) => T + 16 + (laneIdx.get(key) ?? 0) * lh

    // Classify own messages: confirmed reply vs unresolved-only reply vs unanswered
    let ownUnanswered = 0
    let ownUnknownOnly = 0
    const nodeStatus = new Map<string, 'confirmed' | 'unanswered' | 'unknown'>()

    for (const node of plotNodes) {
      if (node.unresolved) {
        nodeStatus.set(node.id, 'unknown')
        continue
      }
      if (node.senderKey === participantId) {
        if (matchingGraph) {
          const inc = incomingByTarget.get(node.id) ?? []
          const hasResolvedOther = inc.some(
            (e) => e.sourceSenderId !== null && e.sourceSenderId !== participantId,
          )
          const hasUnresolved = inc.some((e) => e.sourceSenderId === null)
          if (hasResolvedOther) {
            nodeStatus.set(node.id, 'confirmed')
          } else if (hasUnresolved) {
            nodeStatus.set(node.id, 'unknown')
            ownUnknownOnly += 1
          } else {
            nodeStatus.set(node.id, 'unanswered')
            ownUnanswered += 1
          }
        } else if (node.replyCount > 0) {
          nodeStatus.set(node.id, 'confirmed')
        } else {
          nodeStatus.set(node.id, 'unanswered')
          ownUnanswered += 1
        }
      }
    }

    // Build chords involving selected participant
    const hotChords: Array<{
      id: string
      x1: number
      y1: number
      x2: number
      y2: number
      dashed: boolean
    }> = []
    const hotPartnerMsgIds = new Set<string>()

    if (matchingGraph) {
      for (const node of plotNodes) {
        const targetId = outgoingTargetBySource.get(node.id)
        if (!targetId) continue
        const target = byId.get(targetId)
        if (!target) continue
        const x1 = xById.get(target.id)
        const x2 = xById.get(node.id)
        if (x1 === undefined || x2 === undefined) continue
        const targetKey = target.senderId ?? '__unresolved__'
        if (!laneIdx.has(targetKey) || !laneIdx.has(node.senderKey)) continue
        const involves = node.senderKey === participantId || targetKey === participantId
        if (!involves) continue
        hotPartnerMsgIds.add(node.id)
        hotPartnerMsgIds.add(target.id)
        hotChords.push({
          id: `${target.id}->${node.id}`,
          x1,
          y1: yOf(targetKey),
          x2,
          y2: yOf(node.senderKey),
          dashed: node.unresolved || target.senderId === null,
        })
      }
    }

    const totalOwn = ownNodes.length
    let headline = `${participantName}: ${totalOwn} ${pluralRu(totalOwn, 'реплика', 'реплики', 'реплик')} по сессиям`
    if (ownUnanswered === 0 && ownUnknownOnly === 0) {
      headline = `Все ${totalOwn} ${pluralRu(totalOwn, 'реплика', 'реплики', 'реплик')} ${participantName} получили ответ`
    } else if (ownUnanswered === 1) {
      headline = `Без ответа осталась одна реплика ${participantName} из ${totalOwn}`
    } else if (ownUnanswered > 1) {
      headline = `Без ответа ${pluralRu(ownUnanswered, 'осталась', 'остались', 'остались')} ${ownUnanswered} ${pluralRu(ownUnanswered, 'реплика', 'реплики', 'реплик')} ${participantName} из ${totalOwn}`
    }

    return {
      W,
      H: T + lanes.length * lh + 10,
      L,
      T,
      lh,
      lanes,
      sessionHeads,
      plotNodes,
      xById,
      yOf,
      hotChords,
      hotPartnerMsgIds,
      nodeStatus,
      headline,
      hasGraph: Boolean(matchingGraph),
      hasUnresolved: hasUnresolved || ownUnknownOnly > 0,
    }
  }, [matchingGraph, messages, participantId, participantName, topPartners])

  const marks = useRovingMarks(
    useMemo(
      () => model?.plotNodes.filter((n) => model.xById.has(n.id)).map((n) => n.id) ?? [],
      [model],
    ),
    onOpenMessage,
  )

  if (!model) return null

  const statusLabelOf = (node: ScoreNode): string => {
    const status = model.nodeStatus.get(node.id)
    if (node.unresolved) return 'Автор неизвестен'
    if (status === 'unanswered') return 'Осталась без ответа'
    if (status === 'unknown') return 'Ответил неустановленный автор'
    if (node.senderKey === participantId) return 'Получила ответ'
    return model.hotPartnerMsgIds.has(node.id) ? 'Реплика собеседника' : 'Чужой разговор'
  }
  const activeNode = model.plotNodes.find((n) => n.id === marks.activeId) ?? null

  const hatchId = `hx-score-hatch-${participantId.replace(/[^a-zA-Z0-9_-]/g, '')}`

  return (
    <section className="hx-fig hx-score-fig" aria-label={`Партитура ответов участника ${participantName}`}>
      <header className="hx-fig-head">
        <h3>{model.headline}</h3>
        <p className="hx-fig-sub">
          Верхняя дорожка — {participantName}, ниже собеседники, от частых к редким.
          {model.hasGraph ? ' Линия — явный ответ.' : ' Точки показывают активность по сессиям.'}
        </p>
      </header>

      <div className="hx-svg-scroll" tabIndex={0} role="group" aria-label="Прокручиваемая партитура">
        <svg
          viewBox={`0 0 ${model.W} ${model.H}`}
          className="hx-score-svg"
          role="group"
          aria-label={`Партитура: ${model.plotNodes.length} сообщений по ${model.lanes.length} дорожкам`}
        >
          <defs>
            <pattern
              id={hatchId}
              width="5"
              height="5"
              patternUnits="userSpaceOnUse"
              patternTransform="rotate(45)"
            >
              <rect width="5" height="5" fill="var(--hole)" />
              <rect width="1.8" height="5" fill="var(--ink-3)" />
            </pattern>
          </defs>

          {/* Session vertical dividers & dates */}
          {model.sessionHeads.map((head, idx) => (
            <g key={`sess-${idx}`}>
              <line
                x1={head.x - 8}
                x2={head.x - 8}
                y1={model.T - 6}
                y2={model.T + model.lanes.length * model.lh}
                stroke="var(--line)"
                strokeWidth="1"
              />
              {model.sessionHeads.length <= 10 || idx % Math.ceil(model.sessionHeads.length / 8) === 0 ? (
                <text
                  x={head.x - 3}
                  y={16}
                  fontSize="12.5"
                  fontWeight="600"
                  fill="var(--ink)"
                >
                  {head.label}
                </text>
              ) : null}
            </g>
          ))}

          {/* Horizontal participant lanes */}
          {model.lanes.map((lane) => {
            const y = model.yOf(lane.key)
            const isPrimary = lane.key === participantId
            return (
              <g key={lane.key}>
                <line x1={model.L} x2={model.W - 4} y1={y} y2={y} stroke="var(--line)" strokeWidth="1" />
                <text
                  x={model.L - 10}
                  y={y + 4.5}
                  textAnchor="end"
                  fontSize="12.5"
                  fontWeight={isPrimary ? '600' : '400'}
                  fill={isPrimary ? 'var(--ink)' : 'var(--ink-2)'}
                >
                  {shortenLaneName(lane.name)}
                </text>
              </g>
            )
          })}

          {/* Curved reply chords */}
          {model.hotChords.map((chord) => (
            <path
              key={chord.id}
              d={`M${chord.x1} ${chord.y1}C${chord.x1 + 4} ${(chord.y1 + chord.y2) / 2},${chord.x2 - 4} ${(chord.y1 + chord.y2) / 2},${chord.x2} ${chord.y2}`}
              fill="none"
              stroke="var(--accent)"
              strokeWidth="1.45"
              strokeDasharray={chord.dashed ? '3 3' : undefined}
              opacity="0.82"
            />
          ))}

          {/* Message dots */}
          {model.plotNodes.map((node) => {
            const cx = model.xById.get(node.id)
            if (cx === undefined) return null
            const cy = model.yOf(node.senderKey)
            const isOwn = node.senderKey === participantId
            const status = model.nodeStatus.get(node.id)
            const isPartnerHot = !isOwn && model.hotPartnerMsgIds.has(node.id)

            const isHatched = node.unresolved || status === 'unknown'
            const isHollow = isOwn && status === 'unanswered'
            const r = isOwn ? 5.6 : isPartnerHot ? 4 : 3.1

            const fill = isHatched
              ? `url(#${hatchId})`
              : isHollow
                ? 'var(--hole)'
                : isOwn
                  ? 'var(--accent)'
                  : isPartnerHot
                    ? 'var(--ink-3)'
                    : 'var(--mute)'

            const stroke = isHatched
              ? 'var(--ink-3)'
              : isHollow
                ? 'var(--ink-2)'
                : 'var(--hole)'

            const statusLabel = statusLabelOf(node)
            const isActive = marks.activeId === node.id
            return (
              <circle
                key={node.id}
                cx={cx}
                cy={cy}
                r={isActive ? r + 2 : r}
                fill={fill}
                stroke={isActive ? 'var(--ink)' : stroke}
                strokeWidth={isActive ? 2.2 : isHollow ? 1.8 : 1}
                className={onOpenMessage ? 'hx-score-dot interactive' : 'hx-score-dot'}
                {...marks.markProps(
                  node.id,
                  `№ ${node.externalId}, ${node.senderName}, ${formatShortSessionDate(node.sentAt)}. ${statusLabel}. ${node.text.slice(0, 200)}`,
                )}
              >
                <title>
                  № {node.externalId} · {node.senderName} ({statusLabel})
                  {node.text ? ` — ${node.text.slice(0, 110)}` : ''}
                </title>
              </circle>
            )
          })}
        </svg>
      </div>

      <QuoteStrip
        hint="Наведите на точку или выберите её стрелками, чтобы прочитать реплику."
        quote={
          activeNode && {
            head: (
              <>
                <b>{activeNode.senderName}</b> · № {activeNode.externalId} ·{' '}
                <span>{formatShortSessionDate(activeNode.sentAt)}</span> ·{' '}
                <span className="hx-chip">{statusLabelOf(activeNode)}</span>
              </>
            ),
            text: activeNode.text,
          }
        }
      />

      <div className="hx-ribbon-key">
        <span>
          <i className="hx-mk hx-mk-round" /> Получила ответ
        </span>
        <span>
          <i className="hx-mk hx-mk-round hx-mk-hollow" /> Осталась без ответа
        </span>
        {model.hasUnresolved ? (
          <span>
            <i className="hx-mk hx-mk-round hx-mk-hatch" /> Неизвестно: ответил неустановленный автор
          </span>
        ) : null}
        <span>
          <i className="hx-mk hx-mk-round hx-mk-partner" /> Реплика собеседника
        </span>
        <span>
          <i className="hx-mk hx-mk-round hx-mk-mute" /> Чужой разговор
        </span>
        {onOpenMessage ? (
          <span className="hx-key-hint">Нажмите на точку, чтобы открыть реплику</span>
        ) : null}
      </div>
    </section>
  )
}

export type MeanTickRow = {
  label: string
  sublabel?: string
  valueLowPct: number
  valueHighPct: number
  baselinePct: number | null
  countText: string
}

export function MeanTickComparison({
  title,
  subtitle,
  rows,
  footnote,
}: {
  title: string
  subtitle: string
  rows: MeanTickRow[]
  footnote?: string
}) {
  return (
    <section className="hx-people-col" aria-label={title}>
      <header className="hx-people-col-head">
        <h3>{title}</h3>
        <p>{subtitle}</p>
      </header>

      <div className="hx-vs">
        {rows.map((row) => {
          const lo = Math.max(0, Math.min(100, row.valueLowPct))
          const hi = Math.max(lo, Math.min(100, row.valueHighPct))
          const base =
            row.baselinePct !== null && !Number.isNaN(row.baselinePct)
              ? Math.max(0, Math.min(100, row.baselinePct))
              : null
          const pctText =
            Math.abs(hi - lo) > 0.05
              ? `${lo.toFixed(1)}–${hi.toFixed(1)}%`
              : `${lo.toFixed(lo === Math.round(lo) ? 0 : 1)}%`

          return (
            <div className="hx-vs-row" key={row.label}>
              <span className="hx-vs-label">
                <b>{row.label}</b>
                {row.sublabel ? <small>{row.sublabel}</small> : null}
              </span>
              <div className="hx-vs-track">
                <span className="hx-rng">
                  <i className="hx-rng-fill" style={{ width: `${lo}%` }} />
                  {hi > lo ? (
                    <i
                      className="hx-rng-uncertain"
                      style={{ left: `${lo}%`, width: `${hi - lo}%` }}
                    />
                  ) : null}
                </span>
                {base !== null ? (
                  <span
                    className="hx-vs-mean-tick"
                    style={{ left: `${base}%` }}
                    title={`У остальных участников: ${base.toFixed(1)}%`}
                  />
                ) : null}
              </div>
              <span className="hx-vs-val">
                <b>{row.countText}</b>
                <small>
                  {pctText}
                  {base !== null ? ` · др. ${base.toFixed(1)}%` : ''}
                </small>
              </span>
            </div>
          )
        })}
      </div>

      {footnote ? <p className="hx-people-col-foot">{footnote}</p> : null}
    </section>
  )
}

export function PartnerReplyWings({
  participantName,
  partners,
  onSelectPair,
  footnote,
}: {
  participantName: string
  partners: PartnerEntry[]
  onSelectPair: (pairKey: string) => void
  footnote?: string
}) {
  const sorted = [...partners]
    .filter((p) => p.sent_to_partner + p.received_from_partner > 0)
    .sort(
      (a, b) =>
        b.sent_to_partner + b.received_from_partner - (a.sent_to_partner + a.received_from_partner),
    )
    .slice(0, 7)

  const topPartner = sorted[0]
  const maxVal = Math.max(1, ...sorted.flatMap((p) => [p.sent_to_partner, p.received_from_partner]))

  const title = topPartner
    ? `Чаще всего обменивается с ${topPartner.display_name}`
    : 'С кем обменивается ответами'

  return (
    <section className="hx-people-col" aria-label={title}>
      <header className="hx-people-col-head">
        <h3>{title}</h3>
        <p>Число явных ответов в каждую сторону.</p>
      </header>

      {sorted.length === 0 ? (
        <p className="muted-note">Явных направленных обменов с другими участниками пока нет.</p>
      ) : (
        <div className="hx-pwings">
          <span className="hx-pwings-hd right">{participantName} отвечает</span>
          <span />
          <span className="hx-pwings-hd">отвечают участнику</span>

          {sorted.map((p) => {
            const leftPct = (p.sent_to_partner / maxVal) * 82
            const rightPct = (p.received_from_partner / maxVal) * 82
            return (
              <div className="hx-pwings-row" key={p.participant_id}>
                <span className="hx-pwings-side left">
                  <b className="hx-num">{p.sent_to_partner}</b>
                  <span
                    className="hx-pwing-bar solid"
                    style={{ width: `${Math.max(p.sent_to_partner > 0 ? 5 : 0, leftPct)}%` }}
                  />
                </span>
                <button
                  type="button"
                  className="hx-pwings-name"
                  onClick={() => onSelectPair(p.pair_key)}
                >
                  {shortenLaneName(p.display_name)}
                </button>
                <span className="hx-pwings-side right">
                  <span
                    className="hx-pwing-bar soft"
                    style={{ width: `${Math.max(p.received_from_partner > 0 ? 5 : 0, rightPct)}%` }}
                  />
                  <b className="hx-num">{p.received_from_partner}</b>
                </span>
              </div>
            )
          })}
        </div>
      )}

      {footnote ? <p className="hx-people-col-foot">{footnote}</p> : null}
    </section>
  )
}
