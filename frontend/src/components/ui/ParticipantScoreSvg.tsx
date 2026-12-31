import { useMemo } from 'react'

import type { ParticipantScore, ParticipantScoreMessage } from '../../api/types'
import { layoutScore, scoreDate } from '../charts/scoreLayout'
import { pluralRu } from './pluralRu'
import { MarkHint } from './MarkHint'
import { QuoteStrip } from './QuoteStrip'
import { intRu, pctRangeRu, pctRu } from './formatRu'
import { useRovingMarks } from './useRovingMarks'
import { ScrollArea } from './ScrollArea'

type PartnerEntry = {
  participant_id: string
  display_name: string
  pair_key: string
  sent_to_partner: number
  received_from_partner: number
}

export type ParticipantScoreSvgProps = {
  participantId: string
  participantName: string
  score: ParticipantScore
  topPartners: PartnerEntry[]
  onOpenMessage?: (message: ParticipantScoreMessage) => void
  /** Steps through older turns; without it only the given page is shown. */
  pager?: {
    atLatest: boolean
    loading: boolean
    error: boolean
    onOlder: () => void
    onNewer: () => void
    onRetry: () => void
  }
}

const UNKNOWN_LANE = '__unresolved__'
const MAX_OTHER_LANES = 9

function shortenLaneName(name: string): string {
  const compact = name.replace('(телефон)', '(тел.)').trim()
  return compact.length > 15 ? `${compact.slice(0, 14)}…` : compact
}

export function ParticipantScoreSvg({
  participantId,
  participantName,
  score,
  topPartners,
  onOpenMessage,
  pager,
}: ParticipantScoreSvgProps) {
  const model = useMemo(() => {
    const messages = score.messages
    if (!messages.some((m) => m.own)) return null

    // Accounts counted as this participant share the top lane.
    const laneOf = (m: ParticipantScoreMessage) =>
      m.own ? participantId : (m.sender_id ?? UNKNOWN_LANE)
    const byId = new Map(messages.map((m) => [m.message_id, m]))
    const linked = new Set(score.replies.flatMap((r) => [r.source_id, r.target_id]))

    const others = new Map<string, { key: string; name: string; count: number; linked: boolean }>()
    for (const m of messages) {
      const key = laneOf(m)
      if (key === participantId || key === UNKNOWN_LANE) continue
      const lane = others.get(key) ?? { key, name: m.sender_name, count: 0, linked: false }
      lane.count += 1
      lane.linked ||= linked.has(m.message_id)
      others.set(key, lane)
    }
    const rank = new Map(topPartners.map((p, i) => [p.participant_id, i]))
    const byRank = (a: { key: string; count: number }, b: { key: string; count: number }) =>
      (rank.get(a.key) ?? rank.size) - (rank.get(b.key) ?? rank.size) || b.count - a.count
    // Those who exchanged replies with the participant get a lane first.
    const visibleOthers = Array.from(others.values())
      .sort((a, b) => Number(b.linked) - Number(a.linked) || byRank(a, b))
      .slice(0, MAX_OTHER_LANES)
      .sort(byRank)
    const hasUnknownLane = messages.some((m) => laneOf(m) === UNKNOWN_LANE)
    const lanes = [
      { key: participantId, name: participantName },
      ...visibleOthers,
      ...(hasUnknownLane ? [{ key: UNKNOWN_LANE, name: 'Автор неизвестен' }] : []),
    ]
    const laneIdx = new Map(lanes.map((l, idx) => [l.key, idx]))
    const plotNodes = messages.filter((m) => laneIdx.has(laneOf(m)))

    const W = 820
    const L = 136
    const R = 18
    const T = 32
    const lh = 32
    const { x, breaks } = layoutScore(
      plotNodes.map((m) => new Date(m.sent_at).getTime()),
      L + 8,
      W - R,
    )
    const xById = new Map(plotNodes.map((m, i) => [m.message_id, x[i]]))
    const yOf = (key: string) => T + 16 + (laneIdx.get(key) ?? 0) * lh

    const hotPartnerMsgIds = new Set<string>()
    const hotChords = score.replies.flatMap((reply) => {
      const source = byId.get(reply.source_id)
      const target = byId.get(reply.target_id)
      const x1 = xById.get(reply.target_id)
      const x2 = xById.get(reply.source_id)
      if (!source || !target || x1 === undefined || x2 === undefined) return []
      hotPartnerMsgIds.add(source.message_id)
      hotPartnerMsgIds.add(target.message_id)
      return [
        {
          id: `${reply.target_id}->${reply.source_id}`,
          x1,
          y1: yOf(laneOf(target)),
          x2,
          y2: yOf(laneOf(source)),
          dashed: source.sender_id === null || target.sender_id === null,
        },
      ]
    })

    const total = score.own_total
    const turns = `${intRu(total)} ${pluralRu(total, 'реплика', 'реплики', 'реплик')}`
    let headline = `${turns} по сессиям`
    if (score.own_unanswered > 0) {
      headline = `Без ответа ${intRu(score.own_unanswered)} из ${intRu(total)} ${pluralRu(total, 'реплики', 'реплик', 'реплик')}`
    } else if (score.own_unknown === 0) {
      headline = total === 1 ? 'Единственная реплика получила ответ' : 'Все реплики получили ответ'
    }

    return {
      W,
      H: T + lanes.length * lh + 10,
      L,
      T,
      lh,
      lanes,
      breaks,
      plotNodes,
      xById,
      yOf,
      laneOf,
      hotChords,
      hotPartnerMsgIds,
      headline,
      hasUnknownAuthor:
        hasUnknownLane || plotNodes.some((m) => m.status === 'unknown_author'),
      hasTooEarly: plotNodes.some((m) => m.status === 'too_early'),
    }
  }, [score, participantId, participantName, topPartners])

  const open = (id: string) => {
    const message = model?.plotNodes.find((n) => n.message_id === id)
    if (message) onOpenMessage?.(message)
  }
  const marks = useRovingMarks(
    useMemo(() => model?.plotNodes.map((n) => n.message_id) ?? [], [model]),
    onOpenMessage ? open : undefined,
  )

  if (!model) return null

  const last = score.own_total - score.own_offset
  const first = last - score.own_shown + 1
  const partial = score.own_shown < score.own_total
  const shownTurns = `${intRu(score.own_shown)} ${pluralRu(score.own_shown, 'реплика', 'реплики', 'реплик')}`
  const note = !partial
    ? ''
    : score.own_offset === 0
      ? ` Показаны последние ${shownTurns} из ${intRu(score.own_total)} и сообщения рядом с ними.`
      : ' Показаны более ранние реплики и сообщения рядом с ними.'

  const statusLabelOf = (node: ParticipantScoreMessage): string => {
    if (node.own) {
      if (node.status === 'unanswered') return 'Осталась без ответа'
      if (node.status === 'unknown_author') return 'Ответил неустановленный автор'
      if (node.status === 'too_early') return 'Ещё рано судить об ответе'
      return 'Получила ответ'
    }
    if (node.sender_id === null) return 'Автор неизвестен'
    return model.hotPartnerMsgIds.has(node.message_id) ? 'Реплика собеседника' : 'Чужой разговор'
  }
  const activeNode = model.plotNodes.find((n) => n.message_id === marks.activeId) ?? null

  const hatchId = `hx-score-hatch-${participantId.replace(/[^a-zA-Z0-9_-]/g, '')}`

  return (
    <section className="hx-fig hx-score-fig" aria-label={`Партитура ответов участника ${participantName}`}>
      <header className="hx-fig-head">
        <h3>{model.headline}</h3>
        <p className="hx-fig-sub">
          Верхняя дорожка — {participantName}, ниже собеседники, от частых к редким. Линия — явный
          ответ.
          {note}
        </p>
      </header>

      {pager && partial ? (
        <nav className="collection-pagination hx-score-pager" aria-label="Страницы: реплики участника">
          <button
            type="button"
            className="vw-btn sm"
            disabled={pager.loading || first <= 1}
            onClick={pager.onOlder}
          >
            Раньше
          </button>
          <span aria-live="polite">
            {pager.loading
              ? 'Загружается…'
              : `${intRu(first)}–${intRu(last)} из ${intRu(score.own_total)}`}
          </span>
          <button
            type="button"
            className="vw-btn sm"
            disabled={pager.loading || pager.atLatest}
            onClick={pager.onNewer}
          >
            Позже
          </button>
          {pager.error ? (
            <span role="alert">
              Не удалось загрузить.{' '}
              <button type="button" className="vw-btn sm" onClick={pager.onRetry}>
                Повторить
              </button>
            </span>
          ) : null}
        </nav>
      ) : null}

      <ScrollArea className="hx-svg-scroll" label="Партитура ответов">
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
          {model.breaks.map((mark, idx) => (
            <g key={`sess-${idx}`}>
              <line
                x1={mark.x - 4}
                x2={mark.x - 4}
                y1={model.T - 6}
                y2={model.T + model.lanes.length * model.lh}
                stroke="var(--line)"
                strokeWidth="1"
              />
              {mark.label ? (
                <text x={mark.labelX} y={16} fontSize="13.5" fontWeight="600" fill="var(--ink)">
                  {mark.label}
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
                  fontSize="13.5"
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
            const cx = model.xById.get(node.message_id) ?? 0
            const cy = model.yOf(model.laneOf(node))
            const isPartnerHot = !node.own && model.hotPartnerMsgIds.has(node.message_id)

            const isHatched = node.own
              ? node.status === 'unknown_author' || node.status === 'too_early'
              : node.sender_id === null
            const isHollow = node.status === 'unanswered'
            const r = node.own ? 5.6 : isPartnerHot ? 4 : 3.1

            const fill = isHatched
              ? `url(#${hatchId})`
              : isHollow
                ? 'var(--hole)'
                : node.own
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
            const isActive = marks.activeId === node.message_id
            return (
              <circle
                key={node.message_id}
                cx={cx}
                cy={cy}
                r={isActive ? r + 2 : r}
                fill={fill}
                stroke={isActive ? 'var(--ink)' : stroke}
                strokeWidth={isActive ? 2.2 : isHollow ? 1.8 : 1}
                className={onOpenMessage ? 'hx-score-dot interactive' : 'hx-score-dot'}
                {...marks.markProps(
                  node.message_id,
                  `№ ${node.external_id}, ${node.sender_name}, ${scoreDate(Date.parse(node.sent_at))}. ${statusLabel}. ${node.excerpt}`,
                )}
              >
                <title>
                  № {node.external_id} · {node.sender_name} ({statusLabel})
                  {node.excerpt ? ` — ${node.excerpt.slice(0, 110)}` : ''}
                </title>
              </circle>
            )
          })}
        </svg>
      </ScrollArea>

      <QuoteStrip
        floating
        quote={
          activeNode && {
            head: (
              <>
                <b>{activeNode.sender_name}</b> · № {activeNode.external_id} ·{' '}
                <span>{scoreDate(Date.parse(activeNode.sent_at), true)}</span> ·{' '}
                <span className="hx-chip">{statusLabelOf(activeNode)}</span>
              </>
            ),
            text: activeNode.excerpt,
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
        {model.hasUnknownAuthor ? (
          <span>
            <i className="hx-mk hx-mk-round hx-mk-hatch" /> Неизвестно: автор не установлен
          </span>
        ) : null}
        {model.hasTooEarly ? (
          <span>
            <i className="hx-mk hx-mk-round hx-mk-hatch" /> Ещё рано судить: конец архива
          </span>
        ) : null}
        <span>
          <i className="hx-mk hx-mk-round hx-mk-partner" /> Реплика собеседника
        </span>
        <span>
          <i className="hx-mk hx-mk-round hx-mk-mute" /> Чужой разговор
        </span>
        <MarkHint on="на точку" what="реплику" opens={Boolean(onOpenMessage)} />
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
          const pctText = pctRangeRu(lo, hi)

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
                    title={`Медиана участников: ${pctRu(base)}`}
                  />
                ) : null}
              </div>
              <span className="hx-vs-val">
                <b>{row.countText}</b>
                <small>{pctText}</small>
                {base !== null ? <small>медиана {pctRu(base)}</small> : null}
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
    ? `Чаще всего обмен идёт с одним собеседником: ${topPartner.display_name}`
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
