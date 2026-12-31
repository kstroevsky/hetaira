import type { PagedItems } from './pagedCollection'

export function CollectionPagination({
  label,
  pagination,
}: {
  label: string
  pagination: Pick<
    PagedItems<unknown>,
    'page' | 'pageCount' | 'start' | 'end' | 'total' | 'setPage'
  >
}) {
  if (pagination.pageCount <= 1) return null

  return (
    <nav className="collection-pagination" aria-label={`${label} pagination`}>
      <button
        aria-label={`Previous ${label} page`}
        disabled={pagination.page === 0}
        onClick={() => pagination.setPage(pagination.page - 1)}
        type="button"
      >
        ← Назад
      </button>
      <span>
        {pagination.start + 1}–{pagination.end} / {pagination.total} · страница{' '}
        {pagination.page + 1}/{pagination.pageCount}
      </span>
      <button
        aria-label={`Next ${label} page`}
        disabled={pagination.page + 1 >= pagination.pageCount}
        onClick={() => pagination.setPage(pagination.page + 1)}
        type="button"
      >
        Дальше →
      </button>
    </nav>
  )
}
