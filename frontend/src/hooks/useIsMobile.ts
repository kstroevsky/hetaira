import { useEffect, useState } from 'react'

export function useIsMobile(maxWidthPx = 700): boolean {
  const query = `(max-width: ${maxWidthPx}px)`

  const [isMobile, setIsMobile] = useState<boolean>(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return false
    }
    return window.matchMedia(query).matches
  })

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return
    }
    const mql = window.matchMedia(query)
    setIsMobile(mql.matches)
    const onChange = (event: MediaQueryListEvent) => setIsMobile(event.matches)
    if (typeof mql.addEventListener === 'function') {
      mql.addEventListener('change', onChange)
      return () => mql.removeEventListener('change', onChange)
    }
    return undefined
  }, [query])

  return isMobile
}
