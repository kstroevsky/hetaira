import {
  type KeyboardEvent,
  type ReactNode,
  type UIEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react'

type WindowedListProps<T> = {
  items: readonly T[]
  getKey: (item: T) => string
  renderItem: (item: T, index: number) => ReactNode
  /** Currently selected key (auto-scrolls into view when outside the mounted desktop window). */
  selectedKey?: string
  /** Activate row windowing on desktop only above this count; compact/small lists render natively. */
  threshold?: number
  itemHeight?: number
  maxHeight?: number
  overscan?: number
  className?: string
  role?: string
  ariaLabel?: string
}

/**
 * Matches Hetaira's tablet/mobile CSS breakpoints (`<=900px` multi-column grid, `<=700px`
 * horizontal scroll strip). On compact layouts we render native direct children (assisted by CSS
 * `content-visibility: auto`) so horizontal strips, flex `order: -1`, and multi-column grids work
 * without clipping or making items unreachable.
 */
function useIsCompactListViewport(): boolean {
  const [compact, setCompact] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
    return window.matchMedia('(max-width: 900px)').matches
  })
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mq = window.matchMedia('(max-width: 900px)')
    const sync = () => setCompact(mq.matches)
    sync()
    mq.addEventListener?.('change', sync)
    return () => mq.removeEventListener?.('change', sync)
  }, [])
  return compact
}

export function WindowedList<T>({
  items,
  getKey,
  renderItem,
  selectedKey,
  threshold = 100,
  itemHeight = 46,
  maxHeight = 560,
  overscan = 8,
  className,
  role,
  ariaLabel,
}: WindowedListProps<T>) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [scrollTop, setScrollTop] = useState(0)
  const [measuredRowHeight, setMeasuredRowHeight] = useState(itemHeight)
  const isCompactViewport = useIsCompactListViewport()
  const isWindowed = !isCompactViewport && items.length > threshold
  const effectiveRowHeight = Math.max(itemHeight, measuredRowHeight)

  const handleScroll = useCallback((event: UIEvent<HTMLDivElement>) => {
    setScrollTop(event.currentTarget.scrollTop)
  }, [])

  // Measure actual rendered row heights on desktop so wrapped 2-line Russian participant/pair rows
  // (62-90px) never cause scroll-range drift or premature bottom truncation.
  useEffect(() => {
    if (!isWindowed) return
    const el = containerRef.current
    if (!el) return
    const measure = () => {
      const rows = el.querySelectorAll<HTMLElement>('[data-windowed-row="true"]')
      if (rows.length === 0) return
      let sum = 0
      let counted = 0
      for (const row of rows) {
        const h = row.offsetHeight
        if (h > 0) {
          sum += h + 2 // include .vw-picks 2px gap
          counted += 1
        }
      }
      if (counted > 0) {
        const avg = Math.ceil(sum / counted)
        setMeasuredRowHeight((prev) => (Math.abs(prev - avg) >= 2 ? Math.max(itemHeight, avg) : prev))
      }
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [isWindowed, items.length, itemHeight])

  // Keep selected item reachable when deep-linked or chosen from an external visualization
  // (e.g., DyadMatrixHeatmap click or folded pair expansion).
  const selectedIndex = useMemo(() => {
    if (!selectedKey) return -1
    return items.findIndex((item) => getKey(item) === selectedKey)
  }, [items, getKey, selectedKey])

  useEffect(() => {
    if (!isWindowed) return
    const el = containerRef.current
    if (!el) return
    if (selectedIndex >= 0) {
      const itemTop = selectedIndex * effectiveRowHeight
      const itemBottom = itemTop + effectiveRowHeight
      const currentTop = el.scrollTop
      const viewBottom = currentTop + maxHeight
      if (itemTop < currentTop || itemBottom > viewBottom) {
        const nextTop = Math.max(0, itemTop - Math.floor((maxHeight - effectiveRowHeight) / 2))
        el.scrollTop = nextTop
        setScrollTop(nextTop)
      }
    } else if (el.scrollTop > items.length * effectiveRowHeight) {
      el.scrollTop = 0
      setScrollTop(0)
    }
  }, [isWindowed, selectedIndex, effectiveRowHeight, maxHeight, items.length])

  // Reset scrollTop to top whenever the filtered list shrinks below the current scroll offset.
  useEffect(() => {
    if (!isWindowed) return
    const el = containerRef.current
    if (!el) return
    const maxScroll = Math.max(0, items.length * effectiveRowHeight - maxHeight)
    if (el.scrollTop > maxScroll) {
      el.scrollTop = 0
      setScrollTop(0)
    }
  }, [isWindowed, items.length, effectiveRowHeight, maxHeight])

  const range = useMemo(() => {
    if (!isWindowed) {
      return { start: 0, end: items.length, topPad: 0, bottomPad: 0 }
    }
    const maxScroll = Math.max(0, items.length * effectiveRowHeight - maxHeight)
    const clampedScroll = Math.min(Math.max(0, scrollTop), maxScroll)
    const start = Math.max(0, Math.floor(clampedScroll / effectiveRowHeight) - overscan)
    const visibleCount = Math.ceil(maxHeight / effectiveRowHeight)
    const end = Math.min(items.length, start + visibleCount + overscan * 2)
    return {
      start,
      end,
      topPad: start * effectiveRowHeight,
      bottomPad: Math.max(0, (items.length - end) * effectiveRowHeight),
    }
  }, [isWindowed, items.length, effectiveRowHeight, maxHeight, overscan, scrollTop])

  const focusIndex = useCallback(
    (targetIdx: number) => {
      const clamped = Math.max(0, Math.min(items.length - 1, targetIdx))
      const el = containerRef.current
      if (!el) return
      const itemTop = clamped * effectiveRowHeight
      const itemBottom = itemTop + effectiveRowHeight
      if (itemTop < el.scrollTop) {
        el.scrollTop = itemTop
        setScrollTop(itemTop)
      } else if (itemBottom > el.scrollTop + maxHeight) {
        const nextTop = Math.max(0, itemBottom - maxHeight)
        el.scrollTop = nextTop
        setScrollTop(nextTop)
      }
      requestAnimationFrame(() => {
        const targetBtn = el.querySelector<HTMLElement>(
          `[data-windowed-index="${clamped}"] button, [data-windowed-index="${clamped}"][role="option"]`,
        )
        targetBtn?.focus()
      })
    },
    [items.length, effectiveRowHeight, maxHeight],
  )

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      if (!isWindowed || items.length === 0) return
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
      const activeEl = document.activeElement as HTMLElement | null
      const rowWrapper = activeEl?.closest<HTMLElement>('[data-windowed-index]')
      const currentIndex = rowWrapper ? Number(rowWrapper.dataset.windowedIndex) : selectedIndex
      if (event.key === 'ArrowDown') {
        event.preventDefault()
        focusIndex((Number.isFinite(currentIndex) && currentIndex >= 0 ? currentIndex : -1) + 1)
      } else if (event.key === 'ArrowUp') {
        event.preventDefault()
        focusIndex((Number.isFinite(currentIndex) && currentIndex >= 0 ? currentIndex : 1) - 1)
      } else if (event.key === 'Home') {
        event.preventDefault()
        focusIndex(0)
      } else if (event.key === 'End') {
        event.preventDefault()
        focusIndex(items.length - 1)
      }
    },
    [isWindowed, items.length, selectedIndex, focusIndex],
  )

  if (!isWindowed) {
    return (
      <div className={className} role={role} aria-label={ariaLabel}>
        {items.map((item, idx) => renderItem(item, idx))}
      </div>
    )
  }

  return (
    <div
      ref={containerRef}
      className={className}
      role={role}
      aria-label={ariaLabel}
      data-windowed="true"
      onScroll={handleScroll}
      onKeyDown={handleKeyDown}
      style={{ maxHeight: `${maxHeight}px`, overflowY: 'auto' }}
    >
      {range.topPad > 0 ? (
        <div role="presentation" aria-hidden="true" style={{ height: `${range.topPad}px`, flex: 'none' }} />
      ) : null}
      {items.slice(range.start, range.end).map((item, offset) => {
        const index = range.start + offset
        return (
          <div
            key={getKey(item)}
            role="presentation"
            data-windowed-row="true"
            data-windowed-index={index}
            style={{ minHeight: `${itemHeight}px` }}
          >
            {renderItem(item, index)}
          </div>
        )
      })}
      {range.bottomPad > 0 ? (
        <div role="presentation" aria-hidden="true" style={{ height: `${range.bottomPad}px`, flex: 'none' }} />
      ) : null}
    </div>
  )
}
