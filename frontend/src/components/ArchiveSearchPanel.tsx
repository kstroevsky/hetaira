import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, Radar, RefreshCw } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'

import { fetchEmbeddingStatus, runLocalSemanticSearch, triggerEmbeddingIndex } from '../api/client'
import type {
  ArchiveSearchFacets,
  ArchiveSearchHit,
  ArchiveSearchMode,
  ArchiveSearchResponse,
  EvidenceBasketItem,
  LocalSemanticSearchHit,
  MessageItem,
} from '../api/types'
import {
  type ArchiveSearchFilterDraft,
  buildUtf16HighlightSegments,
} from '../archiveSearchState'
import { ArchiveMatchRibbon } from './search/ArchiveMatchRibbon'
import { MeaningSearch } from './search/MeaningSearch'
import { ModelIndexStatus } from './search/ModelIndexStatus'
import { countRu, dateTimeRu, intRu } from './ui/formatRu'
import { Fold } from './ui/MethodFrame'
import { QuoteItem } from './ui/ReadingKit'

type ArchiveSearchPanelProps = {
  corpusId?: string
  snapshotId: string
  activeWorkspaceSnapshotId: string
  /** Every message of the active snapshot; leave out when only a part is loaded. */
  messages?: MessageItem[]
  /** The query the shown results belong to, not the one being typed. */
  committedQuery?: string
  facets?: ArchiveSearchFacets
  facetsLoading?: boolean
  filtersOpen: boolean
  filters: ArchiveSearchFilterDraft
  onFiltersChange: (next: ArchiveSearchFilterDraft) => void
  onModeChange?: (mode: ArchiveSearchMode) => void
  onApplyFilters: () => void
  onResetFilters: () => void
  onClearQuery?: () => void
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
  /** Set while a found message is open beside the list. */
  onShowAllResults?: () => void
  /** Open on search by meaning. */
  startByMeaning?: boolean
}

type SearchWay = ArchiveSearchMode | 'meaning'

const WAYS: Array<{ way: SearchWay; label: string; how: string }> = [
  {
    way: 'lexical',
    label: 'Формы слов',
    how: 'Найдёт любую форму слова: «норма», «нормам», «норм».',
  },
  {
    way: 'phrase',
    label: 'Точная фраза',
    how: 'Найдёт только точное совпадение букв. Различает е и ё.',
  },
  {
    way: 'meaning',
    label: 'По смыслу',
    how: 'Сравнит начальные формы слов и покажет, насколько реплика близка к запросу.',
  },
]

const truncationLabels: Record<string, string> = {
  scan_cap_reached: 'достигнут предел сканирования снимка',
  lexical_candidate_cap_reached: 'достигнут предел лексических кандидатов',
  phrase_candidate_cap_reached: 'достигнут предел совпадений фразы',
}

function HighlightedHitText({ hit }: { hit: ArchiveSearchHit }) {
  return buildUtf16HighlightSegments(hit.text, hit.match_spans).map((segment) =>
    segment.highlighted ? (
      <mark className="search-match-mark" key={segment.key}>
        {segment.text}
      </mark>
    ) : (
      <span key={segment.key}>{segment.text}</span>
    ),
  )
}

const asArchiveHit = (hit: LocalSemanticSearchHit): ArchiveSearchHit => ({
  message_id: hit.message_id,
  revision_id: hit.revision_id,
  conversation_id: hit.conversation_id,
  sender_id: hit.sender_id,
  sender_name: hit.sender_name,
  sender_initials: hit.sender_name.slice(0, 2).toUpperCase(),
  sender_identity_status: hit.sender_identity_status,
  sent_at: hit.sent_at,
  text: hit.text,
  score: hit.score,
  exact_match: false,
  match_spans: [],
})

export function ArchiveSearchPanel({
  corpusId,
  snapshotId,
  activeWorkspaceSnapshotId,
  messages,
  committedQuery = '',
  facets,
  facetsLoading = false,
  filtersOpen,
  filters,
  onFiltersChange,
  onModeChange,
  onApplyFilters,
  onResetFilters,
  onClearQuery,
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
  onShowAllResults,
  startByMeaning = false,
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
  const allMessages = messages && !isHistoricalSnapshot ? messages : null
  const hasSubstringFallback = Boolean(
    response?.warnings.includes('no_lexical_terms_substring_fallback') ||
      response?.effective_mode === 'substring_fallback',
  )

  const [meaningOpen, setMeaningOpen] = useState(startByMeaning)
  const [meaningQuery, setMeaningQuery] = useState('')
  const meaningInputRef = useRef<HTMLInputElement | null>(null)
  const meaningSearch = useMutation({
    mutationFn: (q: string) =>
      runLocalSemanticSearch(corpusId!, {
        query: q,
        snapshot_id: resolvedSnapshotId || null,
        participant_id: filters.participantId || null,
        limit: 25,
      }),
  })
  // A word search started from the top bar must not stay hidden behind the other mode.
  const [wasLoading, setWasLoading] = useState(loading)
  if (loading !== wasLoading) {
    setWasLoading(loading)
    if (loading) setMeaningOpen(false)
  }
  const byMeaning = meaningOpen && Boolean(corpusId)
  const queryClient = useQueryClient()
  const modelStatusKey = ['embedding-status', corpusId, resolvedSnapshotId]
  const modelStatus = useQuery({
    queryKey: modelStatusKey,
    enabled: byMeaning,
    queryFn: ({ signal }) => fetchEmbeddingStatus(corpusId!, resolvedSnapshotId || null, signal),
    refetchInterval: (query) => {
      const job = query.state.data?.latest_job?.status
      return job === 'queued' || job === 'running' ? 2000 : false
    },
  })
  const readByModel = useMutation({
    mutationFn: () => triggerEmbeddingIndex(corpusId!, { snapshot_id: resolvedSnapshotId || null }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: modelStatusKey }),
  })
  const modelReady = Boolean(modelStatus.data?.configured && modelStatus.data.indexed_turns > 0)
  // Links and pins need the snapshot the hits came from, so results of another one are dropped.
  const meaningResult =
    meaningSearch.data?.snapshot_id === resolvedSnapshotId ? meaningSearch.data : undefined
  const way: SearchWay = byMeaning ? 'meaning' : filters.mode
  const meaningHits = meaningResult?.hits.length

  const status = loading ? null : response?.status
  const nothing = status === 'complete' && hits.length === 0
  const found = hits.length > 0 && response !== null
  const total = response?.candidate_count ?? hits.length
  const quoted = `«${committedQuery.trim()}»`
  const title = byMeaning
    ? meaningHits === undefined
      ? 'Поиск по смыслу'
      : meaningHits === 0
        ? 'Близких по смыслу реплик не найдено'
        : meaningHits % 10 === 1 && meaningHits % 100 !== 11
          ? `К запросу близка ${meaningHits} реплика`
          : `К запросу близки ${countRu(meaningHits, 'реплика', 'реплики', 'реплик')}`
    : nothing
      ? 'Ничего не найдено'
      : found
        ? `${response.candidate_set_complete ? '' : 'Не меньше: '}${countRu(total, 'реплика', 'реплики', 'реплик')}${
            committedQuery.trim() ? ` по запросу ${quoted}` : ''
          }`
        : 'Поиск по архиву'

  const pin = (hit: ArchiveSearchHit | LocalSemanticSearchHit) => {
    if (!onPinEvidence || !corpusId || !resolvedSnapshotId) return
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
  const canPin = Boolean(onPinEvidence && corpusId && resolvedSnapshotId)
  const externalIdByMessageId = useMemo(() => {
    const map = new Map<string, string>()
    if (!allMessages) return map
    for (const message of allMessages) {
      map.set(message.id, message.external_id)
    }
    return map
  }, [allMessages])
  const numberOf = (hit: ArchiveSearchHit) => externalIdByMessageId.get(hit.message_id)

  return (
    <section
      className="vw-page mt-page sr-page"
      aria-label="Результаты поиска по архиву"
    >
      <div className="vw-main">
        <header className="vw-head sr-head">
          <h1>{title}</h1>
          <div className="vw-acts">
            {onShowAllResults ? (
              <button className="vw-btn" type="button" onClick={onShowAllResults}>
                <ArrowLeft aria-hidden="true" size={15} /> Все результаты
              </button>
            ) : null}
            <button className="vw-btn" type="button" onClick={onCloseSearch}>
              {onShowAllResults ? null : <ArrowLeft aria-hidden="true" size={15} />} К ленте
            </button>
          </div>
        </header>

        <div className="sr-ways">
          <div className="vw-seg" role="group" aria-label="Способ поиска">
            {WAYS.filter((item) => item.way !== 'meaning' || corpusId).map((item) => (
              <button
                key={item.way}
                type="button"
                aria-pressed={way === item.way}
                onClick={() => {
                  if (item.way === 'meaning') {
                    setMeaningOpen(true)
                    return
                  }
                  setMeaningOpen(false)
                  if (item.way === filters.mode) return
                  if (onModeChange) onModeChange(item.way)
                  else onFiltersChange({ ...filters, mode: item.way })
                }}
              >
                {item.way === 'meaning' ? <Radar aria-hidden="true" size={16} /> : null}
                {item.label}
              </button>
            ))}
          </div>
          <p className="ov-note">{way === 'meaning' && modelReady
              ? 'Сравнит смысл с помощью локальной модели: найдёт и мысль, сказанную другими словами.'
              : WAYS.find((item) => item.way === way)?.how}</p>
        </div>

        {isHistoricalSnapshot ? (
          <div className="search-banner info" role="status">
            <span>
              Закреплён исторический снимок {resolvedSnapshotId.slice(0, 8)} (текущий снимок
              корпуса: {activeWorkspaceSnapshotId.slice(0, 8)}).
            </span>
            <button className="vw-btn sm" type="button" onClick={onSwitchToLatestSnapshot}>
              Искать в новом снимке
            </button>
          </div>
        ) : null}

        {byMeaning ? (
          <MeaningSearch
            modelStatus={
              <ModelIndexStatus
                status={modelStatus.data ?? null}
                starting={readByModel.isPending}
                startError={readByModel.error}
                onStart={() => readByModel.mutate()}
              />
            }
            inputRef={meaningInputRef}
            query={meaningQuery}
            onQueryChange={setMeaningQuery}
            onSubmit={() => meaningSearch.mutate(meaningQuery.trim())}
            pending={meaningSearch.isPending}
            error={meaningSearch.error}
            result={meaningResult ?? null}
            messages={allMessages}
            participantName={
              filters.participantId
                ? (facets?.participants.find((item) => item.id === filters.participantId)
                    ?.display_name ?? 'из фильтра')
                : undefined
            }
            onClearParticipant={() => onFiltersChange({ ...filters, participantId: '' })}
            onOpen={(hit) => onSelectHit(asArchiveHit(hit))}
            onPin={canPin ? pin : undefined}
            onSearchWords={() => setMeaningOpen(false)}
          />
        ) : (
          <>
            {filtersOpen ? (
              <form
                className="hx-fig sr-filters"
                aria-label="Фильтры поиска по архиву"
                onSubmit={(event) => {
                  event.preventDefault()
                  if (!hasInvertedDates) onApplyFilters()
                }}
              >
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
                    className="vw-in"
                    aria-label="Дата начала"
                    type="date"
                    value={filters.dateFrom}
                    onChange={(event) =>
                      onFiltersChange({ ...filters, dateFrom: event.target.value })
                    }
                  />
                </label>
                <label>
                  <span>До даты, не включая</span>
                  <input
                    className="vw-in"
                    aria-label="Дата окончания (исключительно)"
                    type="date"
                    value={filters.dateToExclusive}
                    onChange={(event) =>
                      onFiltersChange({ ...filters, dateToExclusive: event.target.value })
                    }
                  />
                </label>
                <div className="vw-acts">
                  <button className="vw-btn primary" type="submit" disabled={hasInvertedDates}>
                    Применить
                  </button>
                  <button
                    className="vw-btn sr-plain"
                    type="button"
                    disabled={loading}
                    onClick={onResetFilters}
                  >
                    Сбросить
                  </button>
                </div>
                {hasInvertedDates ? (
                  <p className="mt-error" role="alert">
                    Дата окончания должна быть позже даты начала.
                  </p>
                ) : null}
              </form>
            ) : null}

            {expiredRefNotice ? (
              <div className="search-banner info" role="status">
                {expiredRefNotice}
              </div>
            ) : null}
            {loading ? (
              <p className="ov-note" role="status">
                Ищем по снимку архива…
              </p>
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
                <button className="vw-btn sm" type="button" onClick={onRestartSearch}>
                  <RefreshCw aria-hidden="true" size={14} /> Начать поиск заново
                </button>
              </div>
            ) : null}
            {error ? (
              <div className="search-banner error" role="alert">
                Ошибка поиска: {error}
              </div>
            ) : null}
            {status === 'unavailable' ? (
              <div className="search-banner error" role="alert">
                <strong>Поиск недоступен для выбранного снимка.</strong>{' '}
                {response?.status_message ?? 'Проверьте наличие импортированного снимка и индексов.'}
              </div>
            ) : null}
            {status === 'partial' ? (
              <div className="search-banner partial" role="status">
                <div className="search-banner-title">
                  <AlertTriangle aria-hidden="true" />
                  <strong>Неполный просмотр снимка</strong>
                </div>
                <p>
                  Отсутствие совпадений в ограниченном просмотре не доказывает отсутствие таких
                  сообщений в архиве. Уточните запрос или фильтры.
                </p>
                {response && response.truncation_reasons.length > 0 ? (
                  <p className="search-warning-detail">
                    Причины ограничения:{' '}
                    {response.truncation_reasons
                      .map((reason) => truncationLabels[reason] ?? reason)
                      .join('; ')}
                    .
                  </p>
                ) : null}
              </div>
            ) : null}
            {(status === 'partial' || status === 'complete') && hasSubstringFallback ? (
              <p className="ov-note" role="status">
                Лексические термины не выделены — применён точный поиск подстроки.
              </p>
            ) : null}

            {(!response || status === 'empty_query') && !loading && !error ? (
              <div className="sr-start">
                <h2>Введите слово или фразу</h2>
                <p className="vw-lead">
                  Поиск идёт по всему снимку на компьютере, где запущена Hetaira. Дальше запросы не
                  отправляются.
                </p>
                {corpusId ? (
                  <p className="ov-note">Если помните мысль, но не слова, выберите «По смыслу».</p>
                ) : null}
              </div>
            ) : null}

            {response && (nothing || found) ? (
              <div className="sr-ribbon-block">
                <p className="ov-note">
                  {status === 'complete'
                    ? `Просмотрен весь снимок: ${countRu(response.snapshot_message_count, 'сообщение', 'сообщения', 'сообщений')}.`
                    : `Просмотрено: ${intRu(response.scanned_message_count ?? 0)} из ${countRu(response.snapshot_message_count, 'сообщения', 'сообщений', 'сообщений')}.`}
                  {found && allMessages
                    ? ` Черта — реплика, цветом отмечены ${response.has_more ? 'показанные совпадения' : 'совпадения'}.`
                    : ''}
                </p>
                {allMessages ? (
                  <ArchiveMatchRibbon
                    tall
                    messages={allMessages}
                    matches={new Map(hits.map((hit) => [hit.message_id, 100]))}
                    onOpen={(id) => {
                      const hit = hits.find((item) => item.message_id === id)
                      if (hit) onSelectHit(hit)
                    }}
                  />
                ) : null}
              </div>
            ) : null}

            {nothing && response ? (
              <div className="vw-wide vw-rule">
                <div>
                  <p className="vw-lead">
                    {committedQuery.trim()
                      ? `Запроса ${quoted} нет ни в одной реплике.`
                      : 'Совпадений нет ни в одной реплике.'}{' '}
                    Поиск не обрывался по лимиту, поэтому это полный ответ для снимка{' '}
                    {resolvedSnapshotId.slice(0, 8)}.
                  </p>
                  <div className="vw-acts">
                    {onClearQuery ? (
                      <button type="button" className="vw-btn primary" onClick={onClearQuery}>
                        Очистить запрос
                      </button>
                    ) : null}
                    {corpusId ? (
                      <button
                        type="button"
                        className="vw-btn"
                        onClick={() => {
                          setMeaningQuery(committedQuery)
                          setMeaningOpen(true)
                        }}
                      >
                        <Radar aria-hidden="true" size={16} /> Искать по смыслу, локально
                      </button>
                    ) : null}
                  </div>
                </div>
                <div className="sr-why">
                  <h2>Почему могло не найтись</h2>
                  <ul>
                    {Object.values(response.filters).some(Boolean) ? (
                      <li>Реплику скрывают фильтры</li>
                    ) : null}
                    <li>Сообщение удалили до экспорта</li>
                    <li>В источнике другая буква: е вместо ё</li>
                    <li>Реплика есть в другом снимке</li>
                  </ul>
                </div>
              </div>
            ) : null}

            {found ? (
              <ul className="vw-quotes sr-hits">
                {hits.map((hit) => {
                  const number = numberOf(hit)
                  return (
                    <QuoteItem
                      key={`${hit.message_id}:${hit.revision_id}`}
                      current={
                        hit.message_id === selectedMessageId &&
                        (!selectedRevisionId || hit.revision_id === selectedRevisionId)
                      }
                      name={hit.sender_name}
                      meta={`${number ? `№ ${number}, ` : ''}${dateTimeRu(hit.sent_at)}`}
                      tag={
                        <>
                          {hit.sender_identity_status === 'unresolved' ? (
                            <span className="vw-chip dash">автор неизвестен</span>
                          ) : hit.sender_identity_status === 'service' ? (
                            <span className="vw-chip">служебное</span>
                          ) : null}
                          {hit.exact_match ? (
                            <span className="vw-chip acc">точное совпадение</span>
                          ) : null}
                        </>
                      }
                      text={<HighlightedHitText hit={hit} />}
                      onOpen={() => onSelectHit(hit)}
                      pins={canPin ? [{ label: 'В доказательства', onPin: () => pin(hit) }] : []}
                    />
                  )
                })}
              </ul>
            ) : null}

            {found && response.has_more && response.next_cursor ? (
              <button
                className="vw-btn sr-more"
                type="button"
                disabled={loadingMore || loading}
                onClick={onLoadMore}
              >
                {loadingMore ? 'Загружаем…' : `Показать ещё, сейчас ${intRu(hits.length)} из ${intRu(total)}`}
              </button>
            ) : null}

            {response && (nothing || found) ? (
              <Fold title="Пределы поиска">
                <dl className="ov-dl">
                  <dt>Лексика</dt>
                  <dd>
                    {countRu(response.bounds.lexical_candidate_cap, 'кандидат', 'кандидата', 'кандидатов')}
                  </dd>
                  <dt>Фраза</dt>
                  <dd>
                    {countRu(response.bounds.phrase_candidate_cap, 'кандидат', 'кандидата', 'кандидатов')}
                  </dd>
                  {response.bounds.scan_cap !== null ? (
                    <>
                      <dt>Просмотр</dt>
                      <dd>
                        {countRu(response.bounds.scan_cap, 'сообщение', 'сообщения', 'сообщений')}
                      </dd>
                    </>
                  ) : null}
                  <dt>Снимок</dt>
                  <dd>
                    <code>{resolvedSnapshotId.slice(0, 8)}</code>
                  </dd>
                  <dt>Движок</dt>
                  <dd>
                    <code>{response.strategy}</code>
                  </dd>
                  <dt>Страниц загружено</dt>
                  <dd>{pageCount}</dd>
                </dl>
              </Fold>
            ) : null}
          </>
        )}
      </div>
    </section>
  )
}
