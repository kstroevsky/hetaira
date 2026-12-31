import { type ReactNode, useState } from 'react'

export type EpistemicKind = 'solid' | 'hollow' | 'hatched' | 'dashed'

const MARK_LABELS: Record<EpistemicKind, string> = {
  solid: 'Наблюдается',
  hollow: 'Отсутствие подтверждено',
  hatched: 'Неизвестно / не измерено',
  dashed: 'Предварительно / не подтверждено',
}

const MARK_CLASS: Record<EpistemicKind, string> = {
  solid: '',
  hollow: 'absent',
  hatched: 'unknown',
  dashed: 'provisional',
}

type EpistemicMarkProps = {
  kind: EpistemicKind
  label?: string
  showLabel?: boolean
  className?: string
}

export function EpistemicMark({
  kind,
  label,
  showLabel = false,
  className = '',
}: EpistemicMarkProps) {
  const resolvedLabel = label ?? MARK_LABELS[kind]
  const modifier = MARK_CLASS[kind]
  return (
    <span className={`hx-key-item ${className}`.trim()} title={resolvedLabel}>
      <i className={`hx-mk ${modifier}`.trim()} aria-hidden="true" />
      {showLabel ? <span>{resolvedLabel}</span> : <span className="sr-only">{resolvedLabel}</span>}
    </span>
  )
}

type MarkLegendProps = {
  items?: Array<{ kind: EpistemicKind; label?: string }>
  className?: string
}

const DEFAULT_LEGEND: Array<{ kind: EpistemicKind; label: string }> = [
  { kind: 'solid', label: 'Наблюдается' },
  { kind: 'hollow', label: 'Ноль подтверждён' },
  { kind: 'hatched', label: 'Неизвестно' },
  { kind: 'dashed', label: 'Не подтверждено' },
]

export function MarkLegend({ items = DEFAULT_LEGEND, className = '' }: MarkLegendProps) {
  return (
    <div className={`hx-key ${className}`.trim()} aria-label="Обозначения полноты данных">
      {items.map((item) => (
        <EpistemicMark
          key={`${item.kind}-${item.label ?? ''}`}
          kind={item.kind}
          label={item.label}
          showLabel={true}
        />
      ))}
    </div>
  )
}

type UnitSquareItem = {
  kind: 'solid' | 'hollow' | 'hatched'
  title?: string
}

type UnitSquaresProps = {
  items: UnitSquareItem[]
  early?: boolean
  label?: string
  className?: string
}

export function UnitSquares({
  items,
  early = false,
  label,
  className = '',
}: UnitSquaresProps) {
  return (
    <div
      className={`hx-units ${early ? 'early' : ''} ${className}`.trim()}
      role="img"
      aria-label={label ?? `Единичная шкала: ${items.length}`}
    >
      {items.map((item, idx) => (
        <i
          key={idx}
          className={item.kind === 'hatched' ? 'u' : item.kind === 'hollow' ? 'n' : undefined}
          title={item.title}
          aria-hidden="true"
        />
      ))}
    </div>
  )
}

type RangeBarProps = {
  value: number
  max?: number
  upperBound?: number
  label?: string
  className?: string
}

/**
 * Common-scale range bar:
 * solid fill = observed/confirmed minimum; hatched band = missingness upper bound.
 */
export function RangeBar({
  value,
  max = 1,
  upperBound,
  label,
  className = '',
}: RangeBarProps) {
  const safeMax = max > 0 ? max : 1
  const pct = Math.max(0, Math.min(100, (value / safeMax) * 100))
  const hasBound = typeof upperBound === 'number' && upperBound > value
  const upperPct = hasBound ? Math.max(pct, Math.min(100, (upperBound / safeMax) * 100)) : pct

  return (
    <div className={`hx-rng ${className}`.trim()} role="img" aria-label={label}>
      <i style={{ left: '0%', width: `${pct}%` }} aria-hidden="true" />
      {hasBound ? (
        <i
          className="bound"
          style={{ left: `${pct}%`, width: `${Math.max(upperPct - pct, 1)}%` }}
          aria-hidden="true"
        />
      ) : null}
    </div>
  )
}

type CollapsibleFoldProps = {
  title: string
  takeaway?: ReactNode
  defaultOpen?: boolean
  /** When true, defer mounting body children until the fold is opened at least once. */
  lazy?: boolean
  className?: string
  children: ReactNode
}

export function CollapsibleFold({
  title,
  takeaway,
  defaultOpen = false,
  lazy = false,
  className = '',
  children,
}: CollapsibleFoldProps) {
  const [hasOpened, setHasOpened] = useState(defaultOpen)
  const shouldRenderBody = !lazy || hasOpened
  return (
    <details
      className={`hx-fsec ${className}`.trim()}
      open={defaultOpen}
      onToggle={(event) => {
        if (event.currentTarget.open && !hasOpened) {
          setHasOpened(true)
        }
      }}
    >
      <summary
        onClick={() => {
          if (!hasOpened) setHasOpened(true)
        }}
      >
        <b>{title}</b>
        {takeaway ? <span className="hx-fsec-takeaway">{takeaway}</span> : null}
      </summary>
      {shouldRenderBody ? <div className="hx-fsec-body">{children}</div> : null}
    </details>
  )
}
