import { useMemo } from 'react'

import type { ContinuingThreadDetail } from '../../api/types'
import type { SourceDeepLink } from '../../sourceLinkState'
import { pluralRu } from './pluralRu'
import { QuoteStrip } from './QuoteStrip'
import { useRovingMarks } from './useRovingMarks'

const BRANCH_LABELS_RU: Record<string, string> = {
  main: 'основная',
  mocks: 'моки',
  norms: 'нормы',
  metrics: 'метрики',
  infra: 'инфраструкт.',
  infrastructure: 'инфраструкт.',
  quorum: 'кворум',
}

const MONTHS_SHORT = [
  'янв.',
  'февр.',
  'марта',
  'апр.',
  'мая',
  'июня',
  'июля',
  'авг.',
  'сент.',
  'окт.',
  'нояб.',
  'дек.',
]

const TRANSITION_META: Record<string, { label: string; color: string }> = {
  first_observed: { label: 'Первое наблюдаемое', color: 'var(--ink)' },
  formulation: { label: 'Формулировка', color: 'var(--ink)' },
  objection: { label: 'Возражение', color: 'var(--con)' },
  distinction: { label: 'Новое различение', color: 'var(--accent)' },
  endorsement: { label: 'Одобрение', color: 'var(--pro)' },
  revision: { label: 'Пересмотр позиции', color: 'var(--accent)' },
  qualification: { label: 'Уточнение', color: 'var(--ink-3)' },
  unresolved_branch: { label: 'Открытая ветка', color: 'var(--warn)' },
  repetition: { label: 'Повтор', color: 'var(--ink-3)' },
  reuse_without_endorsement: { label: 'Повтор без одобрения', color: 'var(--ink-3)' },
  context: { label: 'Контекст', color: 'var(--ink-3)' },
}

function formatShortDate(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  return `${d.getUTCDate()} ${MONTHS_SHORT[d.getUTCMonth()]}`
}

function formatGapDays(hours: number | null): string {
  if (hours === null || Number.isNaN(hours)) return ''
  if (hours >= 48) return `${Math.round(hours / 24)} дн.`
  return `${Math.round(hours)} ч`
}

function branchLabel(raw: string): string {
  const key = raw.trim().toLowerCase()
  return BRANCH_LABELS_RU[key] ?? (raw.length > 14 ? `${raw.slice(0, 13)}…` : raw)
}

function shortFirstName(name: string, unresolved: boolean): string {
  if (unresolved) return 'неизв.'
  return name.trim().split(/\s+/)[0] || name
}

function renderGlyph(kind: string, x: number, y: number, s = 9.5) {
  const color = TRANSITION_META[kind]?.color ?? 'var(--ink)'
  if (kind === 'objection') {
    return <path d={`M${x} ${y - s}L${x + s} ${y}L${x} ${y + s}L${x - s} ${y}Z`} fill={color} />
  }
  if (kind === 'endorsement') {
    return (
      <rect
        x={x - s + 1.5}
        y={y - s + 1.5}
        width={2 * s - 3}
        height={2 * s - 3}
        rx={2.2}
        fill={color}
      />
    )
  }
  if (kind === 'unresolved_branch') {
    return (
      <circle
        cx={x}
        cy={y}
        r={s - 1.5}
        fill="var(--hole)"
        stroke={color}
        strokeWidth="2.4"
        strokeDasharray="3.5 2.5"
      />
    )
  }
  if (kind === 'revision') {
    return (
      <>
        <circle cx={x} cy={y} r={s - 1.8} fill="var(--hole)" stroke={color} strokeWidth="2.5" />
        <circle cx={x} cy={y} r={2.8} fill={color} />
      </>
    )
  }
  if (kind === 'first_observed') {
    return (
      <>
        <circle cx={x} cy={y} r={s - 0.6} fill="var(--hole)" stroke={color} strokeWidth="1.5" />
        <circle cx={x} cy={y} r={s - 3.3} fill={color} />
      </>
    )
  }
  if (kind === 'distinction') {
    return (
      <>
        <circle cx={x} cy={y} r={s - 0.5} fill={color} />
        <path
          d={`M${x - 3.5} ${y}h7M${x} ${y - 3.5}v7`}
          stroke="var(--hole)"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
      </>
    )
  }
  if (kind === 'qualification' || kind === 'context' || kind === 'repetition' || kind === 'reuse_without_endorsement') {
    return <circle cx={x} cy={y} r={s - 3.3} fill={color} />
  }
  return <circle cx={x} cy={y} r={s - 1.2} fill={color} />
}

export function IdeaMatrixSvg({
  detail,
  onOpenSourceAnchor,
}: {
  detail: ContinuingThreadDetail
  onOpenSourceAnchor: (link: SourceDeepLink) => void
}) {
  const layout = useMemo(() => {
    if (detail.episodes.length === 0) return null

    // Collect distinct branch lanes in stable order
    const laneList: string[] = []
    const addLane = (label: string) => {
      if (!laneList.includes(label)) laneList.push(label)
    }
    for (const ep of detail.episodes) {
      for (const turn of ep.turns) {
        addLane(turn.branch_label || 'main')
      }
    }
    for (const br of detail.branches) {
      addLane(br.branch_label || 'main')
    }
    if (laneList.length === 0) laneList.push('main')

    const W = 800
    const L = 118
    const R = 20
    const T = 56
    const lh = 56
    const gp = detail.episodes.length > 6 ? 28 : 44

    // Build column list, inserting an explicit dashed 'тишина' column when a multi-month gap (>= 30 days) occurs
    const cols: Array<{
      key: string
      title: string
      dateLabel: string
      gapBefore: string
      isEmpty: boolean
      turns: ContinuingThreadDetail['episodes'][number]['turns']
      weight: number
    }> = []
    for (const ep of detail.episodes) {
      const longSilence =
        ep.gap_hours_since_previous !== null && ep.gap_hours_since_previous >= 720
      if (longSilence) {
        cols.push({
          key: `silence-${ep.episode_index}`,
          title: 'Пауза',
          dateLabel: formatGapDays(ep.gap_hours_since_previous),
          gapBefore: '',
          isEmpty: true,
          turns: [],
          weight: 1.15,
        })
      }
      cols.push({
        key: `ep-${ep.episode_index}`,
        title: `Эпизод ${ep.episode_index}`,
        dateLabel: formatShortDate(ep.started_at),
        gapBefore: longSilence ? '' : formatGapDays(ep.gap_hours_since_previous),
        isEmpty: ep.turns.length === 0,
        turns: ep.turns,
        weight: Math.max(ep.turns.length, 1.5),
      })
    }

    const totalWeight = cols.reduce((s, c) => s + c.weight, 0)
    const usableW = Math.max(240, W - L - R - gp * Math.max(0, cols.length - 1))
    const unit = usableW / Math.max(1, totalWeight)
    const yOf = (b: string) => T + 28 + Math.max(0, laneList.indexOf(b)) * lh

    let cx = L
    const positionedCols: Array<{
      key: string
      title: string
      dateLabel: string
      gapBefore: string
      gapX: number | null
      isEmpty: boolean
      x0: number
      w: number
    }> = []

    type PlotTurn = {
      membershipId: string
      messageId: string
      x: number
      y: number
      branch: string
      kind: string
      speakerShort: string
      speakerFull: string
      text: string
      labelAbove: boolean
      sourceAnchor: SourceDeepLink
    }

    const points: PlotTurn[] = []

    cols.forEach((col, i) => {
      const gapX = i > 0 ? cx - gp / 2 : null
      const w = col.weight * unit
      positionedCols.push({
        key: col.key,
        title: col.title,
        dateLabel: col.dateLabel,
        gapBefore: col.gapBefore,
        gapX,
        isEmpty: col.isEmpty,
        x0: cx,
        w,
      })

      col.turns.forEach((turn, j) => {
        const px = cx + ((j + 0.5) * w) / Math.max(1, col.turns.length)
        const branch = turn.branch_label || 'main'
        points.push({
          membershipId: turn.membership_id,
          messageId: turn.message_id,
          x: px,
          y: yOf(branch),
          branch,
          kind: turn.transition_kind,
          speakerShort: shortFirstName(
            turn.sender_name,
            turn.sender_identity_status === 'unresolved',
          ),
          speakerFull: turn.sender_name,
          text: turn.text,
          labelAbove: false,
          sourceAnchor: {
            corpusId: turn.source_anchor.corpus_id,
            snapshotId: turn.source_anchor.snapshot_id,
            messageId: turn.source_anchor.message_id,
            revisionId: turn.source_anchor.revision_id,
          },
        })
      })
      cx += w + gp
    })

    // Build same-branch connectors and cross-episode/branch links
    const byMsg = new Map(points.map((p) => [p.messageId, p]))
    const activeLinks = detail.links
      .filter((lk) => lk.review_status !== 'rejected')
      .map((lk) => {
        const from = byMsg.get(lk.source_message_id)
        const to = byMsg.get(lk.target_message_id)
        if (!from || !to) return null
        // Order left-to-right visually
        const a = from.x <= to.x ? from : to
        const z = from.x <= to.x ? to : from
        return {
          id: lk.id,
          a,
          z,
          dashed: lk.review_status !== 'accepted',
          rationale: lk.evidence_rationale,
        }
      })
      .filter((x): x is NonNullable<typeof x> => x !== null)

    // Avoid label collision between tight same-lane points
    const prevByBranch = new Map<string, PlotTurn>()
    const branchEdges: Array<{ id: string; x1: number; y1: number; x2: number; y2: number }> = []
    for (const pt of points) {
      const prev = prevByBranch.get(pt.branch)
      if (prev) {
        if (pt.x - prev.x < 56 && !prev.labelAbove) {
          pt.labelAbove = true
        }
        const alreadyDashedLink = activeLinks.some(
          (lk) => lk.dashed && lk.a.messageId === prev.messageId && lk.z.messageId === pt.messageId,
        )
        if (!alreadyDashedLink) {
          branchEdges.push({
            id: `br-${prev.messageId}-${pt.messageId}`,
            x1: prev.x,
            y1: prev.y,
            x2: pt.x,
            y2: pt.y,
          })
        }
      }
      prevByBranch.set(pt.branch, pt)
    }

    const hasAcceptedLink = activeLinks.some((lk) => !lk.dashed)
    const hasProvisionalLink = activeLinks.some((lk) => lk.dashed)
    const usedKinds = Array.from(new Set(points.map((p) => p.kind)))

    return {
      W,
      H: T + laneList.length * lh + 16,
      L,
      R,
      T,
      lh,
      laneList,
      positionedCols,
      points,
      branchEdges,
      activeLinks,
      yOf,
      hasAcceptedLink,
      hasProvisionalLink,
      usedKinds,
    }
  }, [detail])

  const marks = useRovingMarks(
    useMemo(() => layout?.points.map((pt) => pt.membershipId) ?? [], [layout]),
    (id) => {
      const pt = layout?.points.find((item) => item.membershipId === id)
      if (pt) onOpenSourceAnchor(pt.sourceAnchor)
    },
  )

  if (!layout) return null

  const activePt = layout.points.find((pt) => pt.membershipId === marks.activeId) ?? null
  const kindLabelOf = (kind: string) => TRANSITION_META[kind]?.label ?? kind
  const turnCount = layout.points.length
  const episodeCount = detail.episodes.length

  return (
    <section className="hx-fig hx-idea-fig" aria-label={`Траектория ветки «${detail.title}»`}>
      <header className="hx-fig-head">
        <h3>Траектория ветки по эпизодам и ответвлениям</h3>
        <p className="hx-fig-sub">
          Дорожки — ветви спора ({layout.laneList.length}), столбцы — эпизоды (
          {detail.episodes.length}). Паузы между эпизодами подписаны сверху.
        </p>
      </header>

      <div className="hx-svg-scroll" tabIndex={0} role="group" aria-label="Траектория ветки">
        <svg
          viewBox={`0 0 ${layout.W} ${layout.H}`}
          className="hx-idea-svg"
          role="group"
          aria-label={`Траектория ветки «${detail.title}»: ${turnCount} ${pluralRu(turnCount, 'реплика', 'реплики', 'реплик')}, ${episodeCount} ${pluralRu(episodeCount, 'эпизод', 'эпизода', 'эпизодов')}`}
        >
          {/* Episode columns & gap labels */}
          {layout.positionedCols.map((col) => (
            <g key={col.key}>
              {col.gapX !== null && col.gapBefore ? (
                <text
                  x={col.gapX}
                  y={layout.T - 8}
                  textAnchor="middle"
                  fontSize="12.5"
                  fill="var(--ink-3)"
                >
                  {col.gapBefore}
                </text>
              ) : null}

              {col.isEmpty ? (
                <>
                  <rect
                    x={col.x0}
                    y={layout.T}
                    width={col.w}
                    height={layout.laneList.length * layout.lh}
                    rx={6}
                    fill="none"
                    stroke="var(--line-2)"
                    strokeDasharray="4 4"
                  />
                  <text
                    x={col.x0 + col.w / 2}
                    y={layout.T + (layout.laneList.length * layout.lh) / 2 + 4}
                    textAnchor="middle"
                    fontSize="12.5"
                    fill="var(--ink-3)"
                    paintOrder="stroke"
                    stroke="var(--surface)"
                    strokeWidth="5"
                    strokeLinejoin="round"
                  >
                    тишина
                  </text>
                </>
              ) : (
                <rect
                  x={col.x0}
                  y={layout.T}
                  width={col.w}
                  height={layout.laneList.length * layout.lh}
                  rx={6}
                  fill="var(--sunk)"
                />
              )}

              <text x={col.x0 + 2} y={18} fontSize="13" fontWeight="600" fill="var(--ink)">
                {col.title}
              </text>
              <text x={col.x0 + 2} y={36} fontSize="12.5" fill="var(--ink-3)">
                {col.dateLabel}
              </text>
            </g>
          ))}

          {/* Horizontal branch lanes */}
          {layout.laneList.map((lane) => {
            const y = layout.yOf(lane)
            return (
              <g key={`lane-${lane}`}>
                <line
                  x1={layout.L}
                  x2={layout.W - layout.R}
                  y1={y}
                  y2={y}
                  stroke="var(--hole)"
                  strokeWidth="2"
                />
                <text
                  x={layout.L - 12}
                  y={y + 4.5}
                  textAnchor="end"
                  fontSize="13.5"
                  fontWeight="500"
                  fill="var(--ink)"
                >
                  {branchLabel(lane)}
                </text>
              </g>
            )
          })}

          {/* Same-branch sequential lines */}
          {layout.branchEdges.map((edge) => (
            <line
              key={edge.id}
              x1={edge.x1}
              y1={edge.y1}
              x2={edge.x2}
              y2={edge.y2}
              stroke="var(--ink-2)"
              strokeWidth="2"
            />
          ))}

          {/* Cross-episode / branch links */}
          {layout.activeLinks.map((lk) => {
            const mx = (lk.a.x + lk.z.x) / 2
            return (
              <path
                key={lk.id}
                d={`M${lk.a.x} ${lk.a.y}C${mx} ${lk.a.y},${mx} ${lk.z.y},${lk.z.x} ${lk.z.y}`}
                fill="none"
                stroke={lk.dashed ? 'var(--ink-3)' : 'var(--accent)'}
                strokeWidth={lk.dashed ? 2 : 3}
                strokeDasharray={lk.dashed ? '6 5' : undefined}
              />
            )
          })}

          {/* Semantic turn glyphs */}
          {layout.points.map((pt) => {
            const kindLabel = kindLabelOf(pt.kind)
            return (
              <g
                key={pt.membershipId}
                className="hx-idea-node"
                {...marks.markProps(
                  pt.membershipId,
                  `${pt.speakerFull}, ветвь «${branchLabel(pt.branch)}». ${kindLabel}. ${pt.text.slice(0, 200)}`,
                )}
              >
                <circle cx={pt.x} cy={pt.y} r={13} fill="var(--sunk)" />
                {renderGlyph(pt.kind, pt.x, pt.y, 9.5)}
                <text
                  x={pt.x}
                  y={pt.y + (pt.labelAbove ? -16 : 24)}
                  textAnchor="middle"
                  fontSize="12.5"
                  fill="var(--ink-2)"
                >
                  {pt.speakerShort}
                </text>
                <title>
                  {pt.speakerFull} · {kindLabel}: {pt.text.slice(0, 140)}
                </title>
              </g>
            )
          })}
        </svg>
      </div>

      <QuoteStrip
        hint="Наведите на знак или выберите его стрелками, чтобы прочитать реплику."
        quote={
          activePt && {
            head: (
              <>
                <b>{activePt.speakerFull}</b> · ветвь «{branchLabel(activePt.branch)}» ·{' '}
                <span className="hx-chip">{kindLabelOf(activePt.kind)}</span>
              </>
            ),
            text: activePt.text,
          }
        }
      />

      <div className="hx-ribbon-key">
        {layout.hasAcceptedLink ? (
          <span>
            <i className="hx-mk hx-mk-line" style={{ background: 'var(--accent)' }} /> Связь принял
            человек
          </span>
        ) : null}
        {layout.hasProvisionalLink ? (
          <span>
            <i className="hx-mk hx-mk-dashline" /> Связь ещё не проверена
          </span>
        ) : null}
        {layout.usedKinds.slice(0, 5).map((kind) => (
          <span key={kind}>
            <svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true">
              {renderGlyph(kind, 10, 10, 7.5)}
            </svg>
            {TRANSITION_META[kind]?.label ?? kind}
          </span>
        ))}
        <span className="hx-key-hint">Нажмите на знак, чтобы открыть реплику</span>
      </div>
    </section>
  )
}
