import { AlertTriangle, ArrowDown, BookmarkPlus, RefreshCw, RotateCcw } from 'lucide-react'

import type {
  ArchiveSearchFacets,
  ArchiveSearchHit,
  ArchiveSearchMode,
  ArchiveSearchResponse,
  EvidenceBasketItem,
} from '../api/types'
import {
  type ArchiveSearchFilterDraft,
  buildUtf16HighlightSegments,
} from '../archiveSearchState'

type ArchiveSearchPanelProps = {
  corpusId?: string
  snapshotId: string
  activeWorkspaceSnapshotId: string
  facets?: ArchiveSearchFacets
  facetsLoading?: boolean
  filtersOpen: boolean
  filters: ArchiveSearchFilterDraft
  onFiltersChange: (next: ArchiveSearchFilterDraft) => void
  onApplyFilters: () => void
  onResetFilters: () => void
  onSwitchToLatestSnapshot: () => void
  response: ArchiveSearchResponse | null
  hits: ArchiveSearchHit[]
  pageCount: number
  selectedMessageId: string
  selectedRevisionId: string
  loading: boolean
  loadingMore: boolean
  error: string | null
  expiredRefNotice: string | null
  restartRequiredMessage: string | null
  onRestartSearch: () => void
  onLoadMore: () => void
  onSelectHit: (hit: ArchiveSearchHit) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  onCloseSearch: () => void
}

const avatarColors = ['blue', 'teal', 'violet', 'amber']
const dateTimeFormatter = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

const truncationLabels: Record<string, string> = {
  scan_cap_reached: 'достигнут предел сканирования снимка',
  lexical_candidate_cap_reached: 'достигнут предел лексических кандидатов',
  phrase_candidate_cap_reached: 'достигнут предел совпадений фразы',
}

function HighlightedHitText({ hit }: { hit: ArchiveSearchHit }) {
  const segments = buildUtf16HighlightSegments(hit.text, hit.match_spans)
  return (
    <p className="search-hit-text">
      {segments.map((segment) =>
        segment.highlighted ? (
          <mark className="search-match-mark" key={segment.key}>
            {segment.text}
          </mark>
        ) : (
          <span key={segment.key}>{segment.text}</span>
        ),
      )}
    </p>
  )
}

export function ArchiveSearchPanel({
  corpusId,
  snapshotId,
  activeWorkspaceSnapshotId,
  facets,
  facetsLoading = false,
  filtersOpen,
  filters,
  onFiltersChange,
  onApplyFilters,
  onResetFilters,
  onSwitchToLatestSnapshot,
  response,
  hits,
  pageCount,
  selectedMessageId,
  selectedRevisionId,
  loading,
  loadingMore,
  error,
  expiredRefNotice,
  restartRequiredMessage,
  onRestartSearch,
  onLoadMore,
  onSelectHit,
  onPinEvidence,
  onCloseSearch,
}: ArchiveSearchPanelProps) {
  const hasInvertedDates = Boolean(
    filters.dateFrom && filters.dateToExclusive && filters.dateFrom >= filters.dateToExclusive,
  )
  const resolvedSnapshotId = response?.snapshot_id ?? snapshotId
  const isHistoricalSnapshot = Boolean(
    resolvedSnapshotId &&
      activeWorkspaceSnapshotId &&
      resolvedSnapshotId !== activeWorkspaceSnapshotId,
  )
  const hasSubstringFallback = Boolean(
    response?.warnings.includes('no_lexical_terms_substring_fallback') ||
      response?.effective_mode === 'substring_fallback',
  )

  return (
    <section className="archive-search-pane" aria-label="Результаты поиска по архиву">
      <div className="pane-heading">
        <h2>Поиск по архиву</h2>
        <button className="search-back-timeline" type="button" onClick={onCloseSearch}>
          К ленте переписки
        </button>
      </div>

      {filtersOpen ? (
        <div className="search-filters-bar" aria-label="Фильтры поиска по архиву">
          <div className="search-filter-grid">
            <label>
              <span>Режим</span>
              <select
                aria-label="Режим поиска"
                value={filters.mode}
                onChange={(event) =>
                  onFiltersChange({
                    ...filters,
                    mode: event.target.value as ArchiveSearchMode,
                  })
                }
              >
                <option value="lexical">Лексический (формы слов)</option>
                <option value="phrase">Точная фраза</option>
              </select>
            </label>

            <label>
              <span>Участник</span>
              <select
                aria-label="Фильтр по участнику"
                value={filters.participantId}
                disabled={facetsLoading}
                onChange={(event) =>
                  onFiltersChange({ ...filters, participantId: event.target.value })
                }
              >
                <option value="">Все участники</option>
                {(facets?.participants ?? []).map((participant) => (
                  <option key={participant.id} value={participant.id}>
                    {participant.display_name}
                  </option>
                ))}
              </select>
            </label>

            <label>
              <span>Беседа</span>
              <select
                aria-label="Фильтр по беседе"
                value={filters.conversationId}
                disabled={facetsLoading}
                onChange={(event) =>
                  onFiltersChange({ ...filters, conversationId: event.target.value })
                }
              >
                <option value="">Все беседы</option>
                {(facets?.conversations ?? []).map((conversation) => (
                  <option key={conversation.id} value={conversation.id}>
                    {conversation.title} ({conversation.message_count})
                  </option>
                ))}
              </select>
            </label>

            <label>
              <span>С даты</span>
              <input
                aria-label="Дата начала"
                type="date"
                value={filters.dateFrom}
                onChange={(event) =>
                  onFiltersChange({ ...filters, dateFrom: event.target.value })
                }
              />
            </label>

            <label>
              <span>По дату (искл.)</span>
              <input
                aria-label="Дата окончания (исключительно)"
                type="date"
                value={filters.dateToExclusive}
                onChange={(event) =>
                  onFiltersChange({ ...filters, dateToExclusive: event.target.value })
                }
              />
            </label>
          </div>

          {hasInvertedDates ? (
            <div className="search-banner error" role="alert">
              Дата окончания должна быть позже даты начала.
            </div>
          ) : null}

          <div className="search-filter-actions">
            <button
              className="primary-small"
              type="button"
              disabled={hasInvertedDates}
              onClick={onApplyFilters}
            >
              Применить фильтры
            </button>
            <button
              className="secondary-small"
              type="button"
              disabled={loading}
              onClick={onResetFilters}
            >
              <RotateCcw aria-hidden="true" /> Сбросить
            </button>
          </div>
        </div>
      ) : null}

      <div className="search-scope-meta" aria-label="Границы и снимок поиска">
        <span>Снимок {resolvedSnapshotId ? resolvedSnapshotId.slice(0, 8) : '—'}</span>
        {response ? (
          <span>
            Кандидатов: {response.candidate_count} · показано: {hits.length} (стр. {pageCount}) ·
            в снимке: {response.snapshot_message_count}
          </span>
        ) : (
          <span>Поиск по всему снимку</span>
        )}
      </div>

      {response ? (
        <div className="search-bounds-meta">
          <span>
            Пределы: лексика {response.bounds.lexical_candidate_cap} · фраза{' '}
            {response.bounds.phrase_candidate_cap}
            {response.bounds.scan_cap !== null ? ` · скан ${response.bounds.scan_cap}` : ''}
          </span>
          <span>{response.strategy}</span>
        </div>
      ) : null}

      <div className="search-results-scroll">
        {isHistoricalSnapshot ? (
          <div className="search-banner info" role="status">
            <span>
              Закреплён исторический снимок {resolvedSnapshotId.slice(0, 8)} (текущий снимок
              корпуса: {activeWorkspaceSnapshotId.slice(0, 8)}).
            </span>
            <button
              className="secondary-small"
              type="button"
              onClick={onSwitchToLatestSnapshot}
            >
              Искать в новом снимке
            </button>
          </div>
        ) : null}

        {expiredRefNotice ? (
          <div className="search-banner info" role="status">
            {expiredRefNotice}
          </div>
        ) : null}

        {loading ? (
          <div className="search-banner info" role="status">
            Ищем по снимку архива…
          </div>
        ) : null}

        {restartRequiredMessage ? (
          <div className="search-banner restart" role="alert">
            <div className="search-banner-title">
              <AlertTriangle aria-hidden="true" />
              <strong>Требуется перезапуск поиска</strong>
            </div>
            <p>
              Контекст поиска изменился (снимок, запрос, фильтры или индекс):{' '}
              {restartRequiredMessage}
            </p>
            <button className="primary-small" type="button" onClick={onRestartSearch}>
              <RefreshCw aria-hidden="true" /> Начать поиск заново
            </button>
          </div>
        ) : null}

        {error ? (
          <div className="search-banner error" role="alert">
            Ошибка поиска: {error}
          </div>
        ) : null}

        {!loading && response?.status === 'empty_query' ? (
          <div className="search-banner info" role="status">
            Введите поисковый запрос, чтобы искать по всему снимку архива.
          </div>
        ) : null}

        {!loading && response?.status === 'unavailable' ? (
          <div className="search-banner error" role="alert">
            <strong>Поиск недоступен для выбранного снимка.</strong>{' '}
            {response.status_message ?? 'Проверьте наличие импортированного снимка и индексов.'}
          </div>
        ) : null}

        {!loading && response?.status === 'partial' ? (
          <div className="search-banner partial" role="status">
            <div className="search-banner-title">
              <AlertTriangle aria-hidden="true" />
              <strong>Неполный просмотр снимка</strong>
            </div>
            <p>
              Отсутствие совпадений в ограниченном просмотре не доказывает отсутствие таких
              сообщений в архиве. Уточните запрос или фильтры.
            </p>
            {response.truncation_reasons.length > 0 ? (
              <p className="search-warning-detail">
                Причины ограничения:{' '}
                {response.truncation_reasons
                  .map((reason) => truncationLabels[reason] ?? reason)
                  .join('; ')}
                .
              </p>
            ) : null}
            {hasSubstringFallback ? (
              <p className="search-warning-detail">
                Лексические термины не выделены — применён точный поиск подстроки.
              </p>
            ) : null}
          </div>
        ) : null}

        {!loading && response?.status === 'complete' && hasSubstringFallback ? (
          <div className="search-banner info" role="status">
            Лексические термины не выделены — применён точный поиск подстроки.
          </div>
        ) : null}

        {!loading && response?.status === 'complete' && hits.length === 0 ? (
          <div className="search-banner info" role="status">
            Совпадений не найдено в полном просмотре снимка (проверено сообщений:{' '}
            {response.scanned_message_count ?? response.snapshot_message_count}).
          </div>
        ) : null}

        {hits.map((hit, index) => (
          <div className="search-hit-row-wrap" key={`${hit.message_id}:${hit.revision_id}`}>
            <button
              type="button"
              className={
                hit.message_id === selectedMessageId &&
                (!selectedRevisionId || hit.revision_id === selectedRevisionId)
                  ? 'message-row selected'
                  : 'message-row'
              }
              onClick={() => onSelectHit(hit)}
            >
              <time>{dateTimeFormatter.format(new Date(hit.sent_at))}</time>
              <div className={`avatar ${avatarColors[index % avatarColors.length]}`}>
                {hit.sender_initials}
              </div>
              <div className="message-body">
                <div className="message-author">
                  <strong>{hit.sender_name}</strong>
                  {hit.sender_identity_status === 'unresolved' ? (
                    <span className="identity-chip unresolved">неустановлен</span>
                  ) : hit.sender_identity_status === 'service' ? (
                    <span className="identity-chip service">система</span>
                  ) : null}
                  {hit.exact_match ? <span className="exact-chip">точное</span> : null}
                  <span className="revision-chip">rev {hit.revision_id.slice(0, 8)}</span>
                </div>
                <HighlightedHitText hit={hit} />
              </div>
            </button>
            {onPinEvidence && corpusId && resolvedSnapshotId ? (
              <button
                type="button"
                className="pin-evidence-btn search-hit-pin-btn"
                onClick={() =>
                  onPinEvidence({
                    corpus_id: corpusId,
                    snapshot_id: resolvedSnapshotId,
                    message_id: hit.message_id,
                    revision_id: hit.revision_id,
                    sender_name: hit.sender_name,
                    sent_at: hit.sent_at,
                    excerpt: hit.text.slice(0, 260),
                    role: 'support',
                    rationale: '',
                  })
                }
              >
                <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
              </button>
            ) : null}
          </div>
        ))}
      </div>

      {response?.has_more && response.next_cursor ? (
        <button
          className="load-more"
          type="button"
          disabled={loadingMore || loading}
          onClick={onLoadMore}
        >
          {loadingMore ? 'Загружаем следующую страницу…' : 'Показать ещё результаты'}{' '}
          <ArrowDown aria-hidden="true" />
        </button>
      ) : null}
    </section>
  )
}
