import { useEffect, useMemo, useState } from 'react'

export const DEFAULT_COLLECTION_PAGE_SIZE = 20

export type PagedItems<T> = {
  items: T[]
  page: number
  pageCount: number
  start: number
  end: number
  total: number
  setPage: (page: number) => void
}

export function usePagedItems<T>(
  items: readonly T[],
  pageSize = DEFAULT_COLLECTION_PAGE_SIZE,
): PagedItems<T> {
  const [page, setPageState] = useState(0)
  const pageCount = Math.max(1, Math.ceil(items.length / pageSize))

  useEffect(() => {
    setPageState((current) => Math.min(current, pageCount - 1))
  }, [pageCount])

  const safePage = Math.min(page, pageCount - 1)
  const start = safePage * pageSize
  const pageItems = useMemo(
    () => items.slice(start, start + pageSize),
    [items, pageSize, start],
  )
  const end = Math.min(start + pageItems.length, items.length)

  return {
    items: pageItems,
    page: safePage,
    pageCount,
    start,
    end,
    total: items.length,
    setPage: (nextPage) => {
      setPageState(Math.min(Math.max(nextPage, 0), pageCount - 1))
    },
  }
}
