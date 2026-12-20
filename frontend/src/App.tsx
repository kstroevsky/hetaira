import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import {
  ArchiveSearchRestartError,
  fetchArchiveSearchFacets,
  fetchCorpora,
  fetchMicroscope,
  fetchWorkspace,
  searchArchive,
  uploadExport,
} from './api/client'
import type {
  ArchiveSearchHit,
  ArchiveSearchResponse,
  Microscope,
} from './api/types'
import {
  type ArchiveSearchFilterDraft,
  DEFAULT_ARCHIVE_SEARCH_FILTERS,
  countActiveFilters,
  createOpaqueSearchRef,
  dateInputToUtcIso,
  deduplicateMergeHits,
  loadSearchSessionRecord,
  pushOpaqueSearchRef,
  readSearchRefFromLocation,
  saveSearchSessionRecord,
} from './archiveSearchState'
import { AnalysisMicroscope } from './components/AnalysisMicroscope'
import { AnnotationWorkbench } from './components/AnnotationWorkbench'
import { ArchiveSearchPanel } from './components/ArchiveSearchPanel'
import { ConversationGraphWorkbench } from './components/ConversationGraphWorkbench'
import { EvidenceChain } from './components/EvidenceChain'
import { ImportDialog } from './components/ImportDialog'
import { MessageTimeline } from './components/MessageTimeline'
import { TooltipProvider } from './components/MetricTip'
import { LinguisticWorkbench } from './components/LinguisticWorkbench'
import { ReasoningGraphWorkbench } from './components/ReasoningGraphWorkbench'
import { RecoveryLabWorkbench } from './components/RecoveryLabWorkbench'
import { SemanticStateWorkbench } from './components/SemanticStateWorkbench'
import { SemanticIdentityWorkbench } from './components/SemanticIdentityWorkbench'
import { StanceTrajectoryWorkbench } from './components/StanceTrajectoryWorkbench'
import { OutcomeWorkbench } from './components/OutcomeWorkbench'
import { KnowledgeFlowWorkbench } from './components/KnowledgeFlowWorkbench'
import { NetworkSequenceWorkbench } from './components/NetworkSequenceWorkbench'
import { StatisticalSynthesisWorkbench } from './components/StatisticalSynthesisWorkbench'
import { ExperimentalDynamicsWorkbench } from './components/ExperimentalDynamicsWorkbench'
import { InteractionDynamicsWorkbench } from './components/InteractionDynamicsWorkbench'
import { ObservatoryOverview } from './components/ObservatoryOverview'
import { RunStrip } from './components/RunStrip'
import { Sidebar } from './components/Sidebar'
import { Topbar } from './components/Topbar'
import { selectDefaultCorpus } from './corpusSelection'

export default function App() {
  return <TooltipProvider><AppWorkspace /></TooltipProvider>
}

function AppWorkspace() {
  const queryClient = useQueryClient()
  const [activeNav, setActiveNav] = useState('Обзор')
  const [requestedCorpusId, setRequestedCorpusId] = useState('')
  const [selectedMessageId, setSelectedMessageId] = useState('')
  const [selectedRevisionId, setSelectedRevisionId] = useState('')
  const [query, setQuery] = useState('')
  const [importOpen, setImportOpen] = useState(false)

  // Editable filter draft vs committed/submitted search scope (keeps pagination & Back consistent).
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [filters, setFilters] = useState<ArchiveSearchFilterDraft>(DEFAULT_ARCHIVE_SEARCH_FILTERS)
  const [committedQuery, setCommittedQuery] = useState('')
  const [committedFilters, setCommittedFilters] = useState<ArchiveSearchFilterDraft>(
    DEFAULT_ARCHIVE_SEARCH_FILTERS,
  )
  const [committedSnapshotId, setCommittedSnapshotId] = useState('')

  const [searchActive, setSearchActive] = useState(false)
  const [searchLoading, setSearchLoading] = useState(false)
  const [searchLoadingMore, setSearchLoadingMore] = useState(false)
  const [searchResponse, setSearchResponse] = useState<ArchiveSearchResponse | null>(null)
  const [searchHits, setSearchHits] = useState<ArchiveSearchHit[]>([])
  const [searchPageCount, setSearchPageCount] = useState(0)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [expiredRefNotice, setExpiredRefNotice] = useState<string | null>(null)
  const [restartRequiredMessage, setRestartRequiredMessage] = useState<string | null>(null)
  const [activeSearchRefId, setActiveSearchRefId] = useState<string | null>(null)

  const searchRequestSeqRef = useRef(0)
  const searchAbortRef = useRef<AbortController | null>(null)
  const activeCorpusRef = useRef('')
  const selectedMessageIdRef = useRef('')
  const selectedRevisionIdRef = useRef('')
  const searchHitsRef = useRef<ArchiveSearchHit[]>([])
  const searchPageCountRef = useRef(0)

  const updateSelection = useCallback((messageId: string, revisionId = '') => {
    selectedMessageIdRef.current = messageId
    selectedRevisionIdRef.current = revisionId
    setSelectedMessageId(messageId)
    setSelectedRevisionId(revisionId)
  }, [])

  const corporaQuery = useQuery({ queryKey: ['corpora'], queryFn: fetchCorpora })
  const defaultCorpus = selectDefaultCorpus(corporaQuery.data)
  const corpusId = requestedCorpusId || defaultCorpus?.id || ''
  activeCorpusRef.current = corpusId

  const workspaceQuery = useQuery({
    queryKey: ['workspace', corpusId],
    queryFn: () => fetchWorkspace(corpusId),
    enabled: Boolean(corpusId),
  })
  const activeSnapshotId = workspaceQuery.data?.overview.snapshot_id ?? ''
  const searchSnapshotId = committedSnapshotId || searchResponse?.snapshot_id || activeSnapshotId

  const facetsQuery = useQuery({
    queryKey: ['archive-search-facets', corpusId, searchSnapshotId],
    queryFn: ({ signal }) =>
      fetchArchiveSearchFacets(corpusId, searchSnapshotId || undefined, signal),
    enabled: Boolean(corpusId && (filtersOpen || searchActive)),
  })

  const effectiveMessageId = selectedMessageId || workspaceQuery.data?.selected_message_id || ''
  const microscopeQuery = useQuery({
    queryKey: ['microscope', corpusId, searchSnapshotId, effectiveMessageId, selectedRevisionId],
    queryFn: () => fetchMicroscope(effectiveMessageId),
    enabled: Boolean(effectiveMessageId),
  })

  const importMutation = useMutation({
    mutationFn: ({
      platform,
      file,
    }: {
      platform: 'telegram' | 'whatsapp'
      file: File
    }) => uploadExport(corpusId, platform, file),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspace', corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['corpora'] }),
        queryClient.invalidateQueries({ queryKey: ['archive-search-facets', corpusId] }),
      ])
    },
  })

  const resetSearchState = useCallback(
    (clearHistory = false) => {
      searchAbortRef.current?.abort()
      searchAbortRef.current = null
      searchRequestSeqRef.current += 1
      searchHitsRef.current = []
      searchPageCountRef.current = 0
      setQuery('')
      setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
      setCommittedQuery('')
      setCommittedFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
      setCommittedSnapshotId('')
      setFiltersOpen(false)
      setSearchActive(false)
      setSearchLoading(false)
      setSearchLoadingMore(false)
      setSearchResponse(null)
      setSearchHits([])
      setSearchPageCount(0)
      setSearchError(null)
      setExpiredRefNotice(null)
      setRestartRequiredMessage(null)
      setActiveSearchRefId(null)
      updateSelection('', '')
      if (clearHistory) {
        pushOpaqueSearchRef(null, true)
      }
    },
    [updateSelection],
  )

  // Restore opaque local search state on browser Back/Forward without putting queries in URL.
  useEffect(() => {
    const restoreFromLocation = () => {
      // Always cancel any in-flight request and invalidate its sequence before handling navigation.
      searchAbortRef.current?.abort()
      searchAbortRef.current = null
      searchRequestSeqRef.current += 1
      setSearchLoading(false)
      setSearchLoadingMore(false)
      setSearchError(null)
      setRestartRequiredMessage(null)

      const refId = readSearchRefFromLocation()
      if (!refId) {
        resetSearchState(false)
        return
      }
      const record = loadSearchSessionRecord(refId)
      if (!record) {
        searchHitsRef.current = []
        searchPageCountRef.current = 0
        setQuery('')
        setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
        setCommittedQuery('')
        setCommittedFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
        setCommittedSnapshotId('')
        setSearchHits([])
        setSearchResponse(null)
        setSearchPageCount(0)
        setActiveSearchRefId(null)
        setSearchActive(true)
        setActiveNav('Корпусы')
        setExpiredRefNotice('Сохранённая страница поиска устарела — выполните поиск повторно.')
        updateSelection('', '')
        return
      }
      if (record.corpusId && record.corpusId !== activeCorpusRef.current) {
        setRequestedCorpusId(record.corpusId)
      }
      const restoredSnapshot = record.snapshotId ?? record.response?.snapshot_id ?? ''
      searchHitsRef.current = record.hits
      searchPageCountRef.current = record.pageCount
      setQuery(record.query)
      setFilters(record.filters)
      setCommittedQuery(record.query)
      setCommittedFilters(record.filters)
      setCommittedSnapshotId(restoredSnapshot)
      setSearchHits(record.hits)
      setSearchResponse(record.response)
      setSearchPageCount(record.pageCount)
      setExpiredRefNotice(null)
      setActiveSearchRefId(record.refId)
      setSearchActive(true)
      setActiveNav('Корпусы')
      // Unconditionally restore selection (clearing prior selection when record had none).
      updateSelection(record.selectedMessageId, record.selectedRevisionId)
    }
    window.addEventListener('popstate', restoreFromLocation)
    return () => window.removeEventListener('popstate', restoreFromLocation)
  }, [resetSearchState, updateSelection])

  // Abort any outstanding request on unmount.
  useEffect(() => {
    return () => {
      searchAbortRef.current?.abort()
    }
  }, [])

  const executeArchiveSearch = useCallback(
    async (options: {
      queryText: string
      filterDraft: ArchiveSearchFilterDraft
      cursor?: string | null
      pinnedSnapshotId?: string | null
      append?: boolean
      existingRefId?: string | null
      preserveOnUnavailable?: boolean
    }) => {
      const targetCorpusId = activeCorpusRef.current
      if (!targetCorpusId) return
      const isAppend = Boolean(options.append && options.cursor)
      const resolvedSnap =
        options.pinnedSnapshotId ??
        (isAppend ? committedSnapshotId || searchResponse?.snapshot_id : null) ??
        activeSnapshotId ??
        null

      searchAbortRef.current?.abort()
      const controller = new AbortController()
      searchAbortRef.current = controller
      const seq = searchRequestSeqRef.current + 1
      searchRequestSeqRef.current = seq

      setActiveNav('Корпусы')
      setSearchActive(true)
      setSearchError(null)
      setExpiredRefNotice(null)
      setRestartRequiredMessage(null)
      if (isAppend) {
        setSearchLoadingMore(true)
      } else {
        setSearchLoading(true)
      }

      try {
        const result = await searchArchive(
          targetCorpusId,
          {
            query: options.queryText,
            mode: options.filterDraft.mode,
            limit: 20,
            participant_id: options.filterDraft.participantId || null,
            conversation_id: options.filterDraft.conversationId || null,
            date_from: dateInputToUtcIso(options.filterDraft.dateFrom),
            date_to_exclusive: dateInputToUtcIso(options.filterDraft.dateToExclusive),
            snapshot_id: resolvedSnap || null,
            cursor: options.cursor ?? null,
          },
          controller.signal,
        )
        // Guard against stale slow responses, navigation cancellation, or mid-flight corpus change.
        if (seq !== searchRequestSeqRef.current || activeCorpusRef.current !== targetCorpusId) {
          return
        }
        if (options.preserveOnUnavailable && result.status === 'unavailable') {
          setSearchError(
            result.status_message ?? 'Поиск недоступен для выбранного снимка.',
          )
          return
        }
        const nextHits = isAppend
          ? deduplicateMergeHits(searchHitsRef.current, result.hits)
          : result.hits
        const nextPageCount = isAppend
          ? searchPageCountRef.current + 1
          : result.status === 'empty_query'
            ? 0
            : 1
        const nextSnapshotId = result.snapshot_id ?? resolvedSnap ?? ''
        searchHitsRef.current = nextHits
        searchPageCountRef.current = nextPageCount

        setSearchResponse(result)
        setSearchHits(nextHits)
        setSearchPageCount(nextPageCount)
        setCommittedQuery(options.queryText)
        setCommittedFilters(options.filterDraft)
        setCommittedSnapshotId(nextSnapshotId)
        if (!isAppend) {
          updateSelection('', '')
        }

        const refId =
          isAppend && options.existingRefId ? options.existingRefId : createOpaqueSearchRef()
        setActiveSearchRefId(refId)
        saveSearchSessionRecord({
          refId,
          corpusId: targetCorpusId,
          snapshotId: nextSnapshotId || null,
          query: options.queryText,
          filters: options.filterDraft,
          hits: nextHits,
          response: result,
          pageCount: nextPageCount,
          // Read live refs so any selection made while pagination was in flight is preserved.
          selectedMessageId: isAppend ? selectedMessageIdRef.current : '',
          selectedRevisionId: isAppend ? selectedRevisionIdRef.current : '',
        })
        pushOpaqueSearchRef(refId, isAppend)
      } catch (err) {
        if (controller.signal.aborted) return
        if (seq !== searchRequestSeqRef.current || activeCorpusRef.current !== targetCorpusId) {
          return
        }
        if (err instanceof ArchiveSearchRestartError) {
          setRestartRequiredMessage(err.message)
        } else {
          setSearchError(err instanceof Error ? err.message : String(err))
        }
      } finally {
        if (seq === searchRequestSeqRef.current) {
          setSearchLoading(false)
          setSearchLoadingMore(false)
        }
      }
    },
    [activeSnapshotId, committedSnapshotId, searchResponse?.snapshot_id, updateSelection],
  )

  if (corporaQuery.error || workspaceQuery.error) {
    return (
      <div className="error-screen">
        <h1>Не удалось открыть рабочее пространство</h1>
        <p>{String(corporaQuery.error ?? workspaceQuery.error)}</p>
      </div>
    )
  }
  if (corporaQuery.isLoading || workspaceQuery.isLoading || !workspaceQuery.data) {
    return (
      <div className="loading-screen">
        <div className="loading-mark">P</div>
        <p>Открываем обсерваторию…</p>
      </div>
    )
  }

  const messages = workspaceQuery.data.messages
  const microscope: Microscope = microscopeQuery.data ?? workspaceQuery.data.microscope
  const corpus = workspaceQuery.data.corpus
  const selectedSearchHit = searchHits.find(
    (hit) =>
      hit.message_id === selectedMessageId &&
      (!selectedRevisionId || hit.revision_id === selectedRevisionId),
  )
  const hasHistoricalRevisionMismatch = Boolean(
    selectedRevisionId &&
      selectedSearchHit &&
      microscope.message.id === selectedSearchHit.message_id &&
      microscope.revision_id !== selectedRevisionId,
  )

  const openEvidence = (messageId: string) => {
    updateSelection(messageId, '')
    setActiveNav('Корпусы')
  }

  const handleSelectSearchHit = (hit: ArchiveSearchHit) => {
    updateSelection(hit.message_id, hit.revision_id)
    if (activeSearchRefId) {
      saveSearchSessionRecord({
        refId: activeSearchRefId,
        corpusId: corpus.id,
        snapshotId: committedSnapshotId || searchResponse?.snapshot_id || activeSnapshotId,
        // Persist committed search query & filters, never unsubmitted draft edits.
        query: committedQuery,
        filters: committedFilters,
        hits: searchHitsRef.current,
        response: searchResponse,
        pageCount: searchPageCountRef.current,
        selectedMessageId: hit.message_id,
        selectedRevisionId: hit.revision_id,
      })
      pushOpaqueSearchRef(activeSearchRefId, true)
    }
  }

  return (
    <div className="app-shell">
      <Sidebar active={activeNav} onChange={setActiveNav} />
      <div className="app-main">
        <Topbar
          corpora={corporaQuery.data ?? [corpus]}
          corpusId={corpus.id}
          query={query}
          onCorpusChange={(id) => {
            resetSearchState(true)
            setRequestedCorpusId(id)
          }}
          onQueryChange={setQuery}
          onSearchSubmit={() => {
            void executeArchiveSearch({
              queryText: query,
              filterDraft: filters,
              pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
            })
          }}
          onSearchClear={() => {
            resetSearchState(true)
          }}
          filtersOpen={filtersOpen}
          activeFilterCount={countActiveFilters(filters)}
          onToggleFilters={() => {
            setFiltersOpen((open) => {
              const next = !open
              if (next) {
                setActiveNav('Корпусы')
                setSearchActive(true)
              }
              return next
            })
          }}
          searching={searchLoading}
          onImport={() => setImportOpen(true)}
        />
        {!corpus.is_validated_language ? (
          <div className="english-warning">
            UNVALIDATED ENGLISH DEMO · результаты исключены из научных выводов и
            продвижения моделей
          </div>
        ) : null}
        <div className="snapshot-strip" aria-label="Активный снимок корпуса">
          Снимок {workspaceQuery.data.overview.snapshot_id.slice(0, 8)} · manifest{' '}
          {workspaceQuery.data.overview.snapshot_manifest_hash.slice(0, 12)}…
        </div>
        {activeNav === 'Обзор' ? (
          <ObservatoryOverview
            corpusId={corpus.id}
            onOpenEvidence={openEvidence}
          />
        ) : activeNav === 'Разметка' ? (
          <AnnotationWorkbench
            corpusId={corpus.id}
          />
        ) : activeNav === 'Граф диалога' ? (
          <ConversationGraphWorkbench
            corpusId={corpus.id}
            onOpenEvidence={openEvidence}
          />
        ) : activeNav === 'Лингвистика' ? (
          <LinguisticWorkbench
            corpusId={corpus.id}
            messages={messages}
            initialMessageId={effectiveMessageId}
            onOpenEvidence={openEvidence}
          />
        ) : activeNav === 'Аргументы' ? (
          <ReasoningGraphWorkbench corpusId={corpus.id} />
        ) : activeNav === 'Идентичность' ? (
          <SemanticIdentityWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
        ) : activeNav === 'Позиции' ? (
          <StanceTrajectoryWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
        ) : activeNav === 'Исходы' ? (
          <OutcomeWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
        ) : activeNav === 'Потоки знаний' ? (
          <KnowledgeFlowWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
        ) : activeNav === 'Динамика' ? (
          <InteractionDynamicsWorkbench corpusId={corpus.id} />
        ) : activeNav === 'Состояния' ? (
          <SemanticStateWorkbench corpusId={corpus.id} />
        ) : activeNav === 'Сети' ? (
          <NetworkSequenceWorkbench corpusId={corpus.id} />
        ) : activeNav === 'Статистика' ? (
          <StatisticalSynthesisWorkbench corpusId={corpus.id} />
        ) : activeNav === 'Надёжность' ? (
          <RecoveryLabWorkbench corpusId={corpus.id} />
        ) : activeNav === 'Эксперименты' ? (
          <ExperimentalDynamicsWorkbench corpusId={corpus.id} />
        ) : (
          <main className="workspace-grid">
            {searchActive ? (
              <ArchiveSearchPanel
                snapshotId={searchSnapshotId}
                activeWorkspaceSnapshotId={activeSnapshotId}
                facets={facetsQuery.data}
                facetsLoading={facetsQuery.isLoading}
                filtersOpen={filtersOpen}
                filters={filters}
                onFiltersChange={setFilters}
                onApplyFilters={() => {
                  // Stay pinned to the resolved search snapshot matching the displayed facets.
                  void executeArchiveSearch({
                    queryText: query,
                    filterDraft: filters,
                    pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                  })
                }}
                onResetFilters={() => {
                  setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
                  if (query.trim()) {
                    void executeArchiveSearch({
                      queryText: query,
                      filterDraft: DEFAULT_ARCHIVE_SEARCH_FILTERS,
                      pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                    })
                  }
                }}
                onSwitchToLatestSnapshot={() => {
                  // Only update committedSnapshotId after executeArchiveSearch succeeds & is available.
                  void executeArchiveSearch({
                    queryText: query || committedQuery,
                    filterDraft: filters,
                    pinnedSnapshotId: activeSnapshotId,
                    preserveOnUnavailable: true,
                  })
                }}
                response={searchResponse}
                hits={searchHits}
                pageCount={searchPageCount}
                selectedMessageId={selectedMessageId}
                selectedRevisionId={selectedRevisionId}
                loading={searchLoading}
                loadingMore={searchLoadingMore}
                error={searchError}
                expiredRefNotice={expiredRefNotice}
                restartRequiredMessage={restartRequiredMessage}
                onRestartSearch={() => {
                  void executeArchiveSearch({
                    queryText: query || committedQuery,
                    filterDraft: filters,
                    pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                  })
                }}
                onLoadMore={() => {
                  if (!searchResponse?.next_cursor) return
                  // Always paginate using committed query, filters, and snapshot — never unsubmitted drafts.
                  void executeArchiveSearch({
                    queryText: committedQuery,
                    filterDraft: committedFilters,
                    cursor: searchResponse.next_cursor,
                    pinnedSnapshotId: committedSnapshotId || searchResponse.snapshot_id,
                    append: true,
                    existingRefId: activeSearchRefId,
                  })
                }}
                onSelectHit={handleSelectSearchHit}
                onCloseSearch={() => {
                  searchAbortRef.current?.abort()
                  searchAbortRef.current = null
                  searchRequestSeqRef.current += 1
                  setSearchLoading(false)
                  setSearchLoadingMore(false)
                  setSearchActive(false)
                  setFiltersOpen(false)
                }}
              />
            ) : (
              <MessageTimeline
                messages={messages}
                selectedId={effectiveMessageId}
                onSelect={(id) => updateSelection(id, '')}
              />
            )}
            <div className="microscope-column">
              {hasHistoricalRevisionMismatch && selectedSearchHit ? (
                <div className="search-banner partial revision-mismatch-banner" role="alert">
                  <strong>Историческая ревизия отличается от последнего микроскопа:</strong>{' '}
                  выбранный результат закреплён за ревизией{' '}
                  <code>{selectedRevisionId.slice(0, 8)}</code> («{selectedSearchHit.text}»), а
                  микроскоп показывает более новую ревизию{' '}
                  <code>{microscope.revision_id.slice(0, 8)}</code>.
                </div>
              ) : null}
              <AnalysisMicroscope microscope={microscope} />
            </div>
            <EvidenceChain microscope={microscope} />
          </main>
        )}
        <RunStrip
          run={workspaceQuery.data.run}
          messageCount={workspaceQuery.data.overview.message_count}
        />
      </div>
      <ImportDialog
        open={importOpen}
        onClose={() => setImportOpen(false)}
        onSubmit={async (platform, file) => {
          await importMutation.mutateAsync({ platform, file })
        }}
      />
    </div>
  )
}
