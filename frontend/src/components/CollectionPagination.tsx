import type { PagedItems } from './pagedCollection'

export function CollectionPagination({
  label,
  pagination,
}: {
  /** What is being paged, in Russian: «записи реестра». */
  label: string
  pagination: Pick<
    PagedItems<unknown>,
    'page' | 'pageCount' | 'start' | 'end' | 'total' | 'setPage'
  >
}) {
  if (pagination.pageCount <= 1) return null

  return (
    <nav className="collection-pagination" aria-label={`Страницы: ${label}`}>
      <button
        className="vw-btn sm"
        disabled={pagination.page === 0}
        onClick={() => pagination.setPage(pagination.page - 1)}
        type="button"
      >
        Назад
      </button>
      <span aria-live="polite">
        {pagination.start + 1}–{pagination.end} из {pagination.total}
      </span>
      <button
        className="vw-btn sm"
        disabled={pagination.page + 1 >= pagination.pageCount}
        onClick={() => pagination.setPage(pagination.page + 1)}
        type="button"
      >
        Дальше
      </button>
    </nav>
  )
}
