import { type ReactNode, type UIEvent, useCallback, useMemo, useState } from 'react'

type WindowedListProps<T> = {
  items: readonly T[]
  getKey: (item: T) => string
  renderItem: (item: T, index: number) => ReactNode
  /** Activate fixed-row windowing only above this count; small/medium lists render natively. */
  threshold?: number
  itemHeight?: number
  maxHeight?: number
  overscan?: number
  className?: string
  role?: string
  ariaLabel?: string
}

export function WindowedList<T>({
  items,
  getKey,
  renderItem,
  threshold = 100,
  itemHeight = 44,
  maxHeight = 560,
  overscan = 8,
  className,
  role,
  ariaLabel,
}: WindowedListProps<T>) {
  const [scrollTop, setScrollTop] = useState(0)
  const isWindowed = items.length > threshold

  const handleScroll = useCallback((event: UIEvent<HTMLDivElement>) => {
    setScrollTop(event.currentTarget.scrollTop)
  }, [])

  const range = useMemo(() => {
    if (!isWindowed) {
      return { start: 0, end: items.length, topPad: 0, bottomPad: 0 }
    }
    const maxScroll = Math.max(0, items.length * itemHeight - maxHeight)
    const clampedScroll = Math.min(Math.max(0, scrollTop), maxScroll)
    const start = Math.max(0, Math.floor(clampedScroll / itemHeight) - overscan)
    const visibleCount = Math.ceil(maxHeight / itemHeight)
    const end = Math.min(items.length, start + visibleCount + overscan * 2)
    return {
      start,
      end,
      topPad: start * itemHeight,
      bottomPad: Math.max(0, (items.length - end) * itemHeight),
    }
  }, [isWindowed, items.length, itemHeight, maxHeight, overscan, scrollTop])

  if (!isWindowed) {
    return (
      <div className={className} role={role} aria-label={ariaLabel}>
        {items.map((item, idx) => renderItem(item, idx))}
      </div>
    )
  }

  return (
    <div
      className={className}
      role={role}
      aria-label={ariaLabel}
      data-windowed="true"
      onScroll={handleScroll}
      style={{ maxHeight: `${maxHeight}px`, overflowY: 'auto' }}
    >
      {range.topPad > 0 ? <div aria-hidden="true" style={{ height: `${range.topPad}px`, flex: 'none' }} /> : null}
      {items.slice(range.start, range.end).map((item, offset) => {
        const index = range.start + offset
        return <div key={getKey(item)} style={{ minHeight: `${itemHeight}px` }}>{renderItem(item, index)}</div>
      })}
      {range.bottomPad > 0 ? (
        <div aria-hidden="true" style={{ height: `${range.bottomPad}px`, flex: 'none' }} />
      ) : null}
    </div>
  )
}
