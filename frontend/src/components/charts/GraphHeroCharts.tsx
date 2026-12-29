import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { useMemo, useState } from 'react'

import { fetchGroupPortrait } from '../../api/client'
import { IMMUTABLE_SNAPSHOT_QUERY } from '../../api/queryOptions'
import type { ConversationGraphMessage, GroupPortraitResponse } from '../../api/types'
import type { SourceDeepLink } from '../../sourceLinkState'
import { countRu } from '../ui/formatRu'
import { MarkHint } from '../ui/MarkHint'
import { QuoteStrip } from '../ui/QuoteStrip'
import { useRovingMarks } from '../ui/useRovingMarks'
import { LargeArchiveFlowChart } from './LargeArchiveFlowChart'
import { Skel, SkeletonBox } from '../ui/Skeleton'
import { ScrollArea } from '../ui/ScrollArea'

type ExplicitReplyEdge = {
  source_message_id: string
  target_message_id: string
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

function shortDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  return `${d.getUTCDate()} ${MONTHS_GEN[d.getUTCMonth()]}`
}

function shorten(name: string): string {
  const compact = name.replace('(телефон)', '(тел.)').trim()
  return compact.length > 17 ? `${compact.slice(0, 16)}…` : compact
}

type ChainBin = {
  label: string
  chains: number
  messages: number
  isLong: boolean
}

function computeChainBins(
  messages: ConversationGraphMessage[],
  edges: ExplicitReplyEdge[],
): { bins: ChainBin[]; totalChains: number; singletons: number; totalMsgs: number } {
  const parent = new Map<string, string>()
  const find = (id: string): string => {
    let cur = id
    while (parent.get(cur) && parent.get(cur) !== cur) {
      cur = parent.get(cur)!
    }
    let walk = id
    while (parent.get(walk) && parent.get(walk) !== cur) {
      const next = parent.get(walk)!
      parent.set(walk, cur)
      walk = next
    }
    return cur
  }
  const union = (a: string, b: string) => {
    const ra = find(a)
    const rb = find(b)
    if (ra !== rb) parent.set(ra, rb)
  }

  for (const m of messages) parent.set(m.id, m.id)
  for (const e of edges) {
    if (parent.has(e.source_message_id) && parent.has(e.target_message_id)) {
      union(e.source_message_id, e.target_message_id)
    }
  }

  const sizes = new Map<string, number>()
  for (const m of messages) {
    const r = find(m.id)
    sizes.set(r, (sizes.get(r) ?? 0) + 1)
  }

  const defs: Array<{ label: string; min: number; max: number; isLong: boolean }> = [
    { label: '1 реплика', min: 1, max: 1, isLong: false },
    { label: '2–3', min: 2, max: 3, isLong: false },
    { label: '4–8', min: 4, max: 8, isLong: false },
    { label: '9–20', min: 9, max: 20, isLong: true },
    { label: '21+', min: 21, max: Infinity, isLong: true },
  ]

  const bins: ChainBin[] = defs.map((d) => ({
    label: d.label,
    chains: 0,
    messages: 0,
    isLong: d.isLong,
  }))

  let singletons = 0
  for (const sz of sizes.values()) {
    if (sz === 1) singletons += 1
    const idx = defs.findIndex((d) => sz >= d.min && sz <= d.max)
    if (idx >= 0) {
      bins[idx].chains += 1
      bins[idx].messages += sz
    }
  }

  return {
    bins: bins.filter((b) => b.chains > 0),
    totalChains: sizes.size,
    singletons,
    totalMsgs: messages.length,
  }
}

export function GraphHeroCharts({
  corpusId,
  snapshotId,
  messages,
  explicitReplies,
  partial,
  onOpenEvidence,
  onOpenSourceAnchor,
}: {
  corpusId: string
  snapshotId: string
  messages: ConversationGraphMessage[]
  explicitReplies: ExplicitReplyEdge[]
  /** The server sent only the first links. */
  partial: boolean
  onOpenEvidence: (messageId: string) => void
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  const defaultTab = messages.length > 140 ? 'chains' : 'score'
  const [tab, setTab] = useState<'score' | 'chains' | 'flow'>(defaultTab)

  const sortedMsgs = useMemo(
    () =>
      [...messages].sort(
        (a, b) => new Date(a.sent_at).getTime() - new Date(b.sent_at).getTime() || a.id.localeCompare(b.id),
      ),
    [messages],
  )

  const chainStats = useMemo(
    () => computeChainBins(sortedMsgs, explicitReplies),
    [sortedMsgs, explicitReplies],
  )

  // The graph payload holds at most one page of links, so it cannot tell "no reply" from "reply on
  // another page". The by-day tab reads the whole snapshot of this run instead.
  const activityQuery = useQuery({
    queryKey: ['group-portrait', corpusId, snapshotId, '', ''],
    queryFn: ({ signal }) => fetchGroupPortrait(corpusId, { snapshotId }, signal),
    enabled: tab === 'flow',
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  // Build compact interactive Reply-Score SVG (up to 160 messages & top 10 lanes for crisp speed)
  const scoreModel = useMemo(() => {
    if (sortedMsgs.length === 0) return null
    const sample = sortedMsgs.length > 160 ? sortedMsgs.slice(0, 160) : sortedMsgs
    const counts = new Map<string, { key: string; name: string; count: number }>()
    for (const m of sample) {
      const key = m.sender_id ?? '__unresolved__'
      const name = m.sender_id ? m.sender_name : 'Автор неизвестен'
      const cur = counts.get(key)
      if (cur) cur.count += 1
      else counts.set(key, { key, name, count: 1 })
    }

    const lanes = Array.from(counts.values())
      .sort((a, b) => {
        if (a.key === '__unresolved__') return 1
        if (b.key === '__unresolved__') return -1
        return b.count - a.count
      })
      .slice(0, 10)

    const laneSet = new Set(lanes.map((l) => l.key))
    const visible = sample.filter((m) => laneSet.has(m.sender_id ?? '__unresolved__'))
    const W = 860
    const L = 136
    const R = 18
    const T = 32
    const lh = 30

    const xById = new Map<string, number>()
    const heads: Array<{ x: number; label: string }> = []
    let prevTs: number | null = null
    let sessionCount = 0
    for (const m of visible) {
      const ts = new Date(m.sent_at).getTime()
      if (prevTs === null || ts - prevTs > SESSION_GAP_MS) sessionCount += 1
      prevTs = ts
    }

    const gap = sessionCount > 6 ? 10 : 18
    const step = (W - L - R - Math.max(0, sessionCount - 1) * gap) / Math.max(1, visible.length)
    let cx = L + 8
    prevTs = null
    for (const m of visible) {
      const ts = new Date(m.sent_at).getTime()
      if (prevTs === null || ts - prevTs > SESSION_GAP_MS) {
        if (prevTs !== null) cx += gap
        heads.push({ x: cx, label: shortDate(m.sent_at) })
      }
      prevTs = ts
      xById.set(m.id, cx)
      cx += step
    }

    const laneIdx = new Map(lanes.map((l, i) => [l.key, i]))
    const yOf = (key: string) => T + 16 + (laneIdx.get(key) ?? 0) * lh
    const byId = new Map(visible.map((m) => [m.id, m]))

    const chords = explicitReplies
      .map((e) => {
        const src = byId.get(e.source_message_id)
        const tgt = byId.get(e.target_message_id)
        if (!src || !tgt) return null
        const x1 = xById.get(tgt.id)
        const x2 = xById.get(src.id)
        if (x1 === undefined || x2 === undefined) return null
        return {
          id: `${tgt.id}->${src.id}`,
          x1,
          y1: yOf(tgt.sender_id ?? '__unresolved__'),
          x2,
          y2: yOf(src.sender_id ?? '__unresolved__'),
          dashed: src.sender_id === null || tgt.sender_id === null,
        }
      })
      .filter((c): c is NonNullable<typeof c> => c !== null)

    return {
      W,
      H: T + lanes.length * lh + 10,
      L,
      T,
      lh,
      lanes,
      heads,
      visible,
      xById,
      yOf,
      chords,
      truncated: sortedMsgs.length > 160,
    }
  }, [sortedMsgs, explicitReplies])

  const marks = useRovingMarks(
    useMemo(
      () => scoreModel?.visible.filter((m) => scoreModel.xById.has(m.id)).map((m) => m.id) ?? [],
      [scoreModel],
    ),
    onOpenEvidence,
  )

  if (sortedMsgs.length === 0) return null

  const activeMsg = scoreModel?.visible.find((m) => m.id === marks.activeId) ?? null

  const maxChainShare = Math.max(
    0.01,
    ...chainStats.bins.flatMap((b) => [
      b.chains / Math.max(1, chainStats.totalChains),
      b.messages / Math.max(1, chainStats.totalMsgs),
    ]),
  )

  return (
    <section className="hx-fig hx-graph-hero" aria-label="Визуальный обзор графа диалога">
      <header className="hx-fig-head hx-graph-hero-head">
        <div>
          <h2>
            {explicitReplies.length
              ? `${partial ? 'Загружено не всё: ' : ''}${countRu(explicitReplies.length, 'явный ответ связывает', 'явных ответа связывают', 'явных ответов связывают')} ${countRu(sortedMsgs.length, 'реплику', 'реплики', 'реплик')} в ${countRu(chainStats.totalChains, 'цепочку', 'цепочки', 'цепочек')}`
              : 'Явных ответов в источнике нет'}
          </h2>
          <p>
            {tab === 'score'
              ? 'Дорожка — участник, точка — реплика, линия — ответ на более раннюю реплику.'
              : tab === 'chains'
                ? 'Слева доля цепочек такой длины, справа доля реплик, которые в них попали.'
                : 'Весь снимок по дням: вверх реплики с ответом, вниз контуром без ответа.'}
          </p>
        </div>

        <div className="vw-seg" role="tablist" aria-label="Вид графика графа диалога">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'score'}
            onClick={() => setTab('score')}
          >
            Партитура
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'chains'}
            onClick={() => setTab('chains')}
          >
            Длины цепочек
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'flow'}
            onClick={() => setTab('flow')}
          >
            Лента по дням
          </button>
        </div>
      </header>

      {tab === 'score' && scoreModel ? (
        <>
          <ScrollArea className="hx-svg-scroll" label="Партитура явных ответов">
            <svg
              viewBox={`0 0 ${scoreModel.W} ${scoreModel.H}`}
              className="hx-score-svg"
              role="group"
              aria-label={`Партитура: ${scoreModel.visible.length} сообщений и ${scoreModel.chords.length} явных ответов`}
            >
              <defs>
                <pattern
                  id="hx-graph-hatch"
                  width="5"
                  height="5"
                  patternUnits="userSpaceOnUse"
                  patternTransform="rotate(45)"
                >
                  <rect width="5" height="5" fill="var(--hole)" />
                  <rect width="1.8" height="5" fill="var(--ink-3)" />
                </pattern>
              </defs>

              {scoreModel.heads.map((h, i) => (
                <g key={`h-${i}`}>
                  <line
                    x1={h.x - 8}
                    x2={h.x - 8}
                    y1={scoreModel.T - 6}
                    y2={scoreModel.T + scoreModel.lanes.length * scoreModel.lh}
                    stroke="var(--line)"
                  />
                  {scoreModel.heads.length <= 8 || i % Math.ceil(scoreModel.heads.length / 7) === 0 ? (
                    <text x={h.x - 3} y={16} fontSize="13" fontWeight="600" fill="var(--ink)">
                      {h.label}
                    </text>
                  ) : null}
                </g>
              ))}

              {scoreModel.lanes.map((lane) => {
                const y = scoreModel.yOf(lane.key)
                return (
                  <g key={lane.key}>
                    <line x1={scoreModel.L} x2={scoreModel.W - 4} y1={y} y2={y} stroke="var(--line)" />
                    <text
                      x={scoreModel.L - 10}
                      y={y + 4}
                      textAnchor="end"
                      fontSize="13"
                      fill="var(--ink-2)"
                    >
                      {shorten(lane.name)}
                    </text>
                  </g>
                )
              })}

              {scoreModel.chords.map((c) => (
                <path
                  key={c.id}
                  d={`M${c.x1} ${c.y1}C${c.x1 + 4} ${(c.y1 + c.y2) / 2},${c.x2 - 4} ${(c.y1 + c.y2) / 2},${c.x2} ${c.y2}`}
                  fill="none"
                  stroke="var(--ink-3)"
                  strokeWidth="1.35"
                  strokeDasharray={c.dashed ? '3 3' : undefined}
                  opacity="0.72"
                />
              ))}

              {scoreModel.visible.map((m) => {
                const cx = scoreModel.xById.get(m.id)
                if (cx === undefined) return null
                const cy = scoreModel.yOf(m.sender_id ?? '__unresolved__')
                const un = m.sender_id === null
                const isActive = marks.activeId === m.id
                return (
                  <circle
                    key={m.id}
                    cx={cx}
                    cy={cy}
                    r={isActive ? 6.2 : 4.2}
                    fill={un ? 'url(#hx-graph-hatch)' : 'var(--accent)'}
                    stroke={isActive ? 'var(--ink)' : un ? 'var(--ink-3)' : 'var(--hole)'}
                    strokeWidth={isActive ? 2 : 1}
                    className="hx-score-dot interactive"
                    {...marks.markProps(
                      m.id,
                      `№ ${m.external_id}, ${m.sender_name}, ${shortDate(m.sent_at)}. ${m.text.slice(0, 200)}`,
                    )}
                  >
                    <title>
                      № {m.external_id} · {m.sender_name}: {m.text.slice(0, 120)}
                    </title>
                  </circle>
                )
              })}
            </svg>
          </ScrollArea>

          <QuoteStrip
            floating
            quote={
              activeMsg && {
                head: (
                  <>
                    <b>{activeMsg.sender_name}</b>, № {activeMsg.external_id},{' '}
                    <span>{shortDate(activeMsg.sent_at)}</span>
                  </>
                ),
                text: activeMsg.text,
              }
            }
          />

          <div className="hx-ribbon-key">
            <span>
              <i className="hx-mk hx-mk-round" /> Установленный автор
            </span>
            <span>
              <i className="hx-mk hx-mk-round hx-mk-hatch" /> Автор неизвестен
            </span>
            <span>
              <i className="hx-mk hx-mk-line" /> Явный ответ
            </span>
            <span>
              <i className="hx-mk hx-mk-dashline" /> Автор одной из реплик неизвестен
            </span>
            <MarkHint on="на точку" what="реплику" />
            {scoreModel.truncated ? (
              <span className="hx-key-hint">
                Здесь первые 160 реплик. Все реплики — на вкладке «Лента по дням».
              </span>
            ) : null}
          </div>
          <p className="hx-cap">Если линии нет, это не значит, что реплику никто не прочёл.</p>
        </>
      ) : tab === 'chains' ? (
        <>
          <div className="hx-wingb" role="group" aria-label="Распределение длин цепочек">
            <span className="hx-wingb-hd right">Доля всех цепочек</span>
            <span className="hx-wingb-hd center">Реплик в цепочке</span>
            <span className="hx-wingb-hd">Доля всех сообщений</span>
            {chainStats.bins.map((b) => {
              const cShare = b.chains / Math.max(1, chainStats.totalChains)
              const mShare = b.messages / Math.max(1, chainStats.totalMsgs)
              return (
                <div className="hx-pwings-row" key={b.label}>
                  <span className="hx-wingb-side left">
                    <span className="hx-num">{(cShare * 100).toFixed(cShare < 0.01 ? 1 : 0)}%</span>
                    <span
                      className={`hx-wingb-bar${b.isLong ? ' accent' : ''}`}
                      style={{ width: `${Math.max(4, (cShare / maxChainShare) * 78)}%` }}
                    />
                  </span>
                  <span className="hx-wingb-bin">{b.label}</span>
                  <span className="hx-wingb-side">
                    <span
                      className={`hx-wingb-bar${b.isLong ? ' accent' : ''}`}
                      style={{ width: `${Math.max(4, (mShare / maxChainShare) * 78)}%` }}
                    />
                    <span className="hx-num">{(mShare * 100).toFixed(mShare < 0.01 ? 1 : 0)}%</span>
                  </span>
                </div>
              )
            })}
          </div>
          <p className="hx-cap">
            Реплик без адресата и без ответа: {chainStats.singletons}. Это не значит, что их никто не
            прочёл.
          </p>
        </>
      ) : (
        <GraphReplyActivity
          query={activityQuery}
          onOpenMessage={
            onOpenSourceAnchor
              ? (messageId) => onOpenSourceAnchor({ corpusId, snapshotId, messageId })
              : undefined
          }
        />
      )}
    </section>
  )
}

function GraphReplyActivity({
  query,
  onOpenMessage,
}: {
  query: UseQueryResult<GroupPortraitResponse | null>
  onOpenMessage?: (messageId: string) => void
}) {
  if (query.isPending) {
    return (
      <SkeletonBox label="Считаем ответы по дням…">
        <Skel h={200} r={8} />
      </SkeletonBox>
    )
  }
  if (query.isError) {
    return (
      <div className="mt-error" role="alert">
        Ответы по дням не загрузились.{' '}
        <button type="button" className="vw-btn sm" onClick={() => void query.refetch()}>
          Повторить
        </button>
      </div>
    )
  }
  const activity = query.data?.reply_activity
  if (!activity) return <p>Для этого снимка ответов по дням нет.</p>
  if (activity.days.length === 0) {
    return <p>В этом снимке нет сообщений.</p>
  }
  return (
    <LargeArchiveFlowChart
      days={activity.days}
      height={250}
      ariaLabel="Ответы по времени: выберите период"
      onOpenMessage={onOpenMessage}
    />
  )
}
