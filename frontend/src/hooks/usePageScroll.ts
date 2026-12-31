import { useCallback, useEffect, useLayoutEffect, useRef } from 'react'

/**
 * On phones the whole page, header included, scrolls in one box that outlives its sections.
 * A new section starts from the top; each part of a section keeps its own place.
 */
export function usePageScroll(section: string, part: string) {
  const boxRef = useRef<HTMLDivElement>(null)
  const shown = useRef({ section, part })
  const places = useRef(new Map<string, number>())

  useLayoutEffect(() => {
    const box = boxRef.current
    const before = shown.current
    shown.current = { section, part }
    if (!box) return
    if (before.section !== section) {
      places.current.clear()
      box.scrollTop = 0
    } else if (before.part !== part) {
      const tabs = box.querySelector<HTMLElement>('.cs-parts')
      const top = tabs?.parentElement
        ? box.scrollTop + tabs.parentElement.getBoundingClientRect().top - box.getBoundingClientRect().top
        : 0
      box.scrollTop = places.current.get(part) ?? Math.min(box.scrollTop, top)
    }
  }, [section, part])

  // Runs after the children's effects: a list that reveals its selected row must not hide the header.
  useEffect(() => {
    if (boxRef.current) boxRef.current.scrollTop = 0
  }, [section])

  const onScroll = useCallback(() => {
    if (boxRef.current) places.current.set(shown.current.part, boxRef.current.scrollTop)
  }, [])

  return { boxRef, onScroll }
}
