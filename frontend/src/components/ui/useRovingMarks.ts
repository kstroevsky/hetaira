import { useRef, useState, type KeyboardEvent } from 'react'

/**
 * Pointer and keyboard access to the marks of a chart. The whole chart is one Tab stop;
 * arrows, Home and End move between marks, Enter or Space opens one.
 * `ids` must be in reading order.
 */
export function useRovingMarks(ids: string[], onOpen?: (id: string) => void) {
  const [hoveredId, setHoveredId] = useState<string | null>(null)
  const [focusedId, setFocusedId] = useState<string | null>(null)
  const [lastId, setLastId] = useState<string | null>(null)
  const elements = useRef(new Map<string, HTMLElement | SVGElement>())
  const tabStopId = lastId !== null && ids.includes(lastId) ? lastId : ids[0]

  const onKeyDown = (event: KeyboardEvent, id: string) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return
    if (onOpen && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault()
      onOpen(id)
      return
    }
    const at = ids.indexOf(id)
    const next = {
      ArrowRight: at + 1,
      ArrowDown: at + 1,
      ArrowLeft: at - 1,
      ArrowUp: at - 1,
      Home: 0,
      End: ids.length - 1,
    }[event.key]
    if (next === undefined) return
    event.preventDefault()
    elements.current.get(ids[Math.min(ids.length - 1, Math.max(0, next))])?.focus()
  }

  return {
    activeId: hoveredId ?? focusedId,
    markProps: (id: string, label: string) => ({
      ref: (element: HTMLElement | SVGElement | null) => {
        if (element) elements.current.set(id, element)
        else elements.current.delete(id)
      },
      role: onOpen ? 'button' : 'img',
      'aria-label': label,
      tabIndex: id === tabStopId ? 0 : -1,
      onMouseEnter: () => setHoveredId(id),
      onMouseLeave: () => setHoveredId(null),
      onFocus: () => {
        setFocusedId(id)
        setLastId(id)
      },
      onBlur: () => setFocusedId(null),
      onClick: onOpen ? () => onOpen(id) : undefined,
      onKeyDown: (event: KeyboardEvent) => onKeyDown(event, id),
    }),
  }
}
