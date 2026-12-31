import { useState } from 'react'

export type MoreList = { rest: number; next: number; showMore: () => void }

/** Shows the first items and adds the rest in steps, so a large archive stays light. */
export function useMore<T>(items: T[], first: number, step = 50): MoreList & { shown: T[] } {
  const [limit, setLimit] = useState(first)
  const rest = Math.max(0, items.length - limit)
  return {
    shown: items.slice(0, limit),
    rest,
    next: Math.min(step, rest),
    showMore: () => setLimit(limit + step),
  }
}
