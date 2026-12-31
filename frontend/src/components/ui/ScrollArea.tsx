import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'

type Overflow = 'none' | 'start' | 'middle' | 'end'

/**
 * A wide table or chart that scrolls sideways when it does not fit.
 * The edge fades while there is more to see on that side, and the area takes focus,
 * so the arrow keys can scroll it. Where everything fits it is a plain box.
 */
export function ScrollArea({
  label,
  className,
  children,
}: {
  /** What is being scrolled, for screen readers. */
  label: string
  className?: string
  children: ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [overflow, setOverflow] = useState<Overflow>('none')

  const measure = useCallback(() => {
    const element = ref.current
    if (!element) return
    const hidden = element.scrollWidth - element.clientWidth
    const atStart = element.scrollLeft <= 1
    const atEnd = element.scrollLeft >= hidden - 1
    setOverflow(hidden <= 1 ? 'none' : atStart ? 'start' : atEnd ? 'end' : 'middle')
  }, [])

  useEffect(() => {
    const element = ref.current
    if (!element || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    for (const child of element.children) observer.observe(child)
    return () => observer.disconnect()
  }, [measure])

  const scrolls = overflow !== 'none'
  return (
    <div
      ref={ref}
      className={`hx-scroll ${className ?? ''}`.trim()}
      data-overflow={scrolls ? overflow : undefined}
      tabIndex={scrolls ? 0 : undefined}
      role={scrolls ? 'group' : undefined}
      aria-label={scrolls ? `${label}. Прокручивается вбок` : undefined}
      onScroll={measure}
    >
      {children}
    </div>
  )
}
