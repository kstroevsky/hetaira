import { EpistemicMark } from './EpistemicMarks'

/* ── 1. Kitagawa & Missingness Bounds Common-Scale Comparison Rows ── */

export type WhyComparisonRow = {
  id: string
  question: string
  subtitle: string
  answer: string
  kind: 'solid' | 'bounds' | 'neutral'
  value?: number
  low?: number
  high?: number
}

type WhyComparisonListProps = {
  rows: WhyComparisonRow[]
  ariaLabel?: string
}

export function WhyComparisonList({
  rows,
  ariaLabel = 'Разложение сдвига и границы пропусков на общей шкале',
}: WhyComparisonListProps) {
  const numericPoints: number[] = [0]
  for (const row of rows) {
    if (typeof row.value === 'number' && Number.isFinite(row.value)) numericPoints.push(row.value)
    if (typeof row.low === 'number' && Number.isFinite(row.low)) numericPoints.push(row.low)
    if (typeof row.high === 'number' && Number.isFinite(row.high)) numericPoints.push(row.high)
  }
  const rawMin = Math.min(...numericPoints, -5)
  const rawMax = Math.max(...numericPoints, 10)
  const pad = Math.max((rawMax - rawMin) * 0.12, 3)
  const minVal = rawMin - pad
  const maxVal = rawMax + pad
  const span = Math.max(maxVal - minVal, 1)
  const toPct = (v: number) => Math.max(0, Math.min(100, ((v - minVal) / span) * 100))
  const zeroPct = toPct(0)

  return (
    <ul className="hx-asks" aria-label={ariaLabel}>
      {rows.map((row) => {
        let leftPct = zeroPct
        let widthPct = 0
        if (row.kind === 'bounds' && typeof row.low === 'number' && typeof row.high === 'number') {
          leftPct = toPct(Math.min(row.low, row.high))
          widthPct = Math.max(toPct(Math.max(row.low, row.high)) - leftPct, 1.5)
        } else if (typeof row.value === 'number') {
          const start = Math.min(0, row.value)
          const end = Math.max(0, row.value)
          leftPct = toPct(start)
          widthPct = Math.max(toPct(end) - leftPct, 1.5)
        }

        return (
          <li key={row.id}>
            <div className="hx-wq">
              <b>{row.question}</b>
              <span>{row.subtitle}</span>
            </div>
            <div className="hx-wa mono-num">{row.answer}</div>
            <div className="hx-wb" aria-hidden="true">
              <span className="hx-wt" style={{ left: `${zeroPct}%`, transform: 'translateX(-50%)' }}>
                0 п.п.
              </span>
              <div className="hx-wl">
                <span className="hx-zero" style={{ left: `${zeroPct}%` }} />
                {row.kind === 'neutral' ? (
                  <i className="n" style={{ left: `calc(${zeroPct}% - 4.5px)` }} />
                ) : (
                  <i
                    className={row.kind === 'bounds' ? 'u' : undefined}
                    style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  />
                )}
              </div>
            </div>
          </li>
        )
      })}
    </ul>
  )
}

/* ── 2. Conversation Health 4-of-9 Strip (Measured Solid vs Unmeasured Hatched) ── */

type HealthStripProps = {
  measured: Array<{ label: string; value: string; note?: string }>
  unmeasured: string[]
}

export function ConversationHealthStrip({ measured, unmeasured }: HealthStripProps) {
  return (
    <div style={{ display: 'grid', gap: '12px' }}>
      <div className="hx-health-measured" aria-label="Измеренные структурные примитивы">
        {measured.map((item) => (
          <div key={item.label}>
            <b className="mono-num">{item.value}</b>
            <span>{item.label}</span>
          </div>
        ))}
      </div>
      {unmeasured.length > 0 ? (
        <div
          className="hx-health-unmeasured"
          aria-label="Неизмеренные семантические измерения"
        >
          {unmeasured.map((label) => (
            <div key={label}>
              <span className="hx-hatch-bar" aria-hidden="true" />
              <p>
                <strong>{label}</strong> — не измерено
              </p>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}

/* ── 3. Bilateral Wings Comparison (Participant vs Baseline OR A→B vs B→A) ── */

export type BilateralWingRow = {
  label: string
  leftValue: number
  leftText: string
  rightValue: number
  rightText: string
  maxValue?: number
  leftUpperValue?: number
}

type BilateralWingsProps = {
  leftHeading: string
  rightHeading: string
  rows: BilateralWingRow[]
  ariaLabel?: string
}

export function BilateralWings({
  leftHeading,
  rightHeading,
  rows,
  ariaLabel = 'Двустороннее сравнение показателей',
}: BilateralWingsProps) {
  return (
    <div
      style={{
        display: 'grid',
        gap: '10px',
        padding: '14px 16px',
        borderRadius: '9px',
        background: 'var(--sunk)',
        border: '1px solid var(--line)',
      }}
      role="region"
      aria-label={ariaLabel}
    >
      <div
        className="hx-wings"
        style={{ fontSize: '12px', fontWeight: 600, color: 'var(--ink-3)', textTransform: 'uppercase', letterSpacing: '0.03em' }}
      >
        <div style={{ textAlign: 'right', color: 'var(--accent-2)' }}>{leftHeading}</div>
        <div style={{ textAlign: 'center' }}>Показатель</div>
        <div style={{ textAlign: 'left' }}>{rightHeading}</div>
      </div>

      {rows.map((row) => {
        const scale = row.maxValue ?? Math.max(row.leftValue, row.rightValue, row.leftUpperValue ?? 0, 1)
        const leftPct = Math.max(0, Math.min(100, (row.leftValue / scale) * 100))
        const rightPct = Math.max(0, Math.min(100, (row.rightValue / scale) * 100))
        const extraPct =
          typeof row.leftUpperValue === 'number' && row.leftUpperValue > row.leftValue
            ? Math.max(0, Math.min(100 - leftPct, ((row.leftUpperValue - row.leftValue) / scale) * 100))
            : 0

        return (
          <div key={row.label} className="hx-wings">
            <div className="hx-wing-left">
              <span className="mono-num" style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--ink)' }}>
                {row.leftText}
              </span>
              {extraPct > 0 ? (
                <span className="hx-bar hatch" style={{ width: `${Math.max(extraPct * 0.9, 6)}px` }} />
              ) : null}
              <span
                className="hx-bar accent"
                style={{ width: `${Math.max(leftPct, row.leftValue > 0 ? 4 : 0)}%` }}
              />
            </div>
            <div style={{ textAlign: 'center', fontSize: '12.5px', color: 'var(--ink-2)' }}>
              {row.label}
            </div>
            <div className="hx-wing-right">
              <span
                className="hx-bar"
                style={{ width: `${Math.max(rightPct, row.rightValue > 0 ? 4 : 0)}%` }}
              />
              <span className="mono-num" style={{ fontSize: '12.5px', color: 'var(--ink-2)' }}>
                {row.rightText}
              </span>
            </div>
          </div>
        )
      })}
    </div>
  )
}

/* ── 4. Relationship Exchange Ladder SVG (Directed A <-> B Flow) ── */

type ExchangeLadderSvgProps = {
  nameA: string
  nameB: string
  aToB: number
  bToA: number
  agreeCount?: number | null
  disagreeCount?: number | null
  repairCount?: number | null
}

export function ExchangeLadderSvg({
  nameA,
  nameB,
  aToB,
  bToA,
  agreeCount = null,
  disagreeCount = null,
  repairCount = null,
}: ExchangeLadderSvgProps) {
  const total = aToB + bToA
  const hasAlignment =
    typeof agreeCount === 'number' &&
    typeof disagreeCount === 'number' &&
    typeof repairCount === 'number'

  const maxReplies = Math.max(aToB, bToA, 1)
  const strokeA = 2 + (aToB / maxReplies) * 5
  const strokeB = 2 + (bToA / maxReplies) * 5

  return (
    <div style={{ display: 'grid', gap: '8px' }}>
      <svg
        viewBox="0 0 640 124"
        role="img"
        aria-label={`Схема направленных обменов: ${nameA} → ${nameB} (${aToB}), ${nameB} → ${nameA} (${bToA})`}
        style={{ width: '100%', height: 'auto', display: 'block', background: 'var(--sunk)', borderRadius: '8px', border: '1px solid var(--line)' }}
      >
        {/* Participant A rail */}
        <circle cx="52" cy="36" r="14" fill="var(--accent)" />
        <text x="52" y="41" textAnchor="middle" fill="var(--on)" fontSize="13" fontWeight="600">
          A
        </text>
        <text x="76" y="41" fill="var(--ink)" fontSize="14" fontWeight="600">
          {nameA.slice(0, 26)}
        </text>

        {/* Participant B rail */}
        <circle cx="52" cy="90" r="14" fill="var(--early)" />
        <text x="52" y="95" textAnchor="middle" fill="var(--on-early)" fontSize="13" fontWeight="600">
          Б
        </text>
        <text x="76" y="95" fill="var(--ink)" fontSize="14" fontWeight="600">
          {nameB.slice(0, 26)}
        </text>

        {/* Directed flow arrows */}
        <line
          x1="310"
          y1="36"
          x2="450"
          y2="82"
          stroke={aToB > 0 ? 'var(--accent)' : 'var(--line-2)'}
          strokeWidth={aToB > 0 ? strokeA : 1.5}
          strokeDasharray={aToB > 0 ? undefined : '4 4'}
        />
        <text x="466" y="44" fill="var(--ink)" fontSize="13" fontWeight="600">
          A → Б: {aToB}
        </text>

        <line
          x1="450"
          y1="36"
          x2="310"
          y2="82"
          stroke={bToA > 0 ? 'var(--early)' : 'var(--line-2)'}
          strokeWidth={bToA > 0 ? strokeB : 1.5}
          strokeDasharray={bToA > 0 ? undefined : '4 4'}
        />
        <text x="466" y="94" fill="var(--ink-2)" fontSize="13" fontWeight="600">
          Б → A: {bToA}
        </text>

        {/* Balance summary */}
        <text x="618" y="68" textAnchor="end" fill="var(--ink-3)" fontSize="12">
          всего {total}
        </text>
      </svg>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 16px', fontSize: '12.5px', color: 'var(--ink-2)' }}>
        <EpistemicMark kind="solid" showLabel={true} label="Явные ответы из источника" />
        {hasAlignment ? (
          <span>
            Согласие: <strong>{agreeCount}</strong> · Возражения: <strong>{disagreeCount}</strong> ·
            Уточнения: <strong>{repairCount}</strong>
          </span>
        ) : (
          <EpistemicMark
            kind="hatched"
            showLabel={true}
            label="Тональность согласия/возражения не рассчитана"
          />
        )}
      </div>
    </div>
  )
}

/* ── 5. Idea River Trajectory SVG (Episodes, Pauses, Objections & Branches) ── */

export type IdeaRiverEpisode = {
  episodeIndex: number
  startedAt: string
  turnCount: number
  gapHours: number | null
  isLongGap: boolean
  hasObjection: boolean
  hasEndorsement: boolean
  hasUnresolvedBranch: boolean
  branchLabels: string[]
}

type IdeaRiverSvgProps = {
  episodes: IdeaRiverEpisode[]
}

export function IdeaRiverSvg({ episodes }: IdeaRiverSvgProps) {
  if (episodes.length === 0) return null

  const stepX = 136
  const padX = 56
  const width = Math.max(480, padX * 2 + Math.max(episodes.length - 1, 1) * stepX)
  const mainY = 58
  const branchY = 104

  return (
    <div style={{ display: 'grid', gap: '8px' }}>
      <div style={{ overflowX: 'auto' }}>
        <svg
          viewBox={`0 0 ${width} 136`}
          role="img"
          aria-label={`Траектория ветки по ${episodes.length} эпизодам`}
          style={{
            width: '100%',
            minWidth: `${Math.min(width, 640)}px`,
            height: 'auto',
            display: 'block',
            background: 'var(--sunk)',
            borderRadius: '8px',
            border: '1px solid var(--line)',
          }}
        >
          {episodes.map((ep, idx) => {
            const cx = padX + idx * stepX
            const prevX = padX + (idx - 1) * stepX
            const r = Math.min(18, 9 + Math.sqrt(ep.turnCount) * 2.6)
            const hasSideBranch = ep.branchLabels.some((label) => label !== 'main')
            const dateText = ep.startedAt
              ? new Date(ep.startedAt).toLocaleDateString('ru-RU', {
                  day: '2-digit',
                  month: 'short',
                })
              : `Эп. ${ep.episodeIndex}`

            return (
              <g key={ep.episodeIndex}>
                {idx > 0 ? (
                  <>
                    <line
                      x1={prevX + 16}
                      y1={mainY}
                      x2={cx - 16}
                      y2={mainY}
                      stroke={ep.isLongGap ? 'var(--ink-3)' : 'var(--accent)'}
                      strokeWidth={ep.isLongGap ? 1.8 : 2.6}
                      strokeDasharray={ep.isLongGap ? '5 4' : undefined}
                    />
                    {ep.gapHours !== null && ep.gapHours >= 24 ? (
                      <text
                        x={(prevX + cx) / 2}
                        y={mainY - 12}
                        textAnchor="middle"
                        fill="var(--ink-3)"
                        fontSize="11"
                      >
                        {ep.gapHours >= 48
                          ? `${Math.round(ep.gapHours / 24)} дн.`
                          : `${Math.round(ep.gapHours)} ч`}
                      </text>
                    ) : null}
                  </>
                ) : null}

                {hasSideBranch ? (
                  <>
                    <path
                      d={`M${cx} ${mainY + r} Q${cx + 12} ${branchY - 10} ${cx + 26} ${branchY}`}
                      fill="none"
                      stroke="var(--ink-3)"
                      strokeWidth="1.6"
                      strokeDasharray={ep.hasUnresolvedBranch ? '4 3' : undefined}
                    />
                    <circle
                      cx={cx + 30}
                      cy={branchY}
                      r="5.5"
                      fill={ep.hasUnresolvedBranch ? 'var(--hole)' : 'var(--early)'}
                      stroke="var(--ink-3)"
                      strokeWidth="1.5"
                      strokeDasharray={ep.hasUnresolvedBranch ? '2 2' : undefined}
                    />
                  </>
                ) : null}

                <circle
                  cx={cx}
                  cy={mainY}
                  r={r}
                  fill={
                    ep.hasObjection
                      ? 'var(--con)'
                      : ep.hasEndorsement
                        ? 'var(--pro)'
                        : 'var(--accent)'
                  }
                />
                <text
                  x={cx}
                  y={mainY + 4}
                  textAnchor="middle"
                  fill="var(--on)"
                  fontSize="12"
                  fontWeight="600"
                >
                  {ep.turnCount}
                </text>
                <text x={cx} y={24} textAnchor="middle" fill="var(--ink-2)" fontSize="11.5" fontWeight="600">
                  Эп. {ep.episodeIndex}
                </text>
                <text x={cx} y={mainY + r + 18} textAnchor="middle" fill="var(--ink-3)" fontSize="11">
                  {dateText}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
      <div className="hx-key" aria-label="Обозначения траектории идеи">
        <span className="hx-key-item">
          <i className="hx-mk" aria-hidden="true" /> Развитие эпизода (число = реплик)
        </span>
        <span className="hx-key-item">
          <i className="hx-mk pro" aria-hidden="true" /> Есть одобрение
        </span>
        <span className="hx-key-item">
          <i className="hx-mk con" aria-hidden="true" /> Есть возражение
        </span>
        <span className="hx-key-item">
          <i className="hx-mk line-dash" aria-hidden="true" /> Длинная пауза / открытая ветка
        </span>
      </div>
    </div>
  )
}
