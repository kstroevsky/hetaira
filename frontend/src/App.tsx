import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import {
  ArchiveSearchRestartError,
  createCorpus,
  deleteCorpus,
  fetchArchiveSearchFacets,
  fetchBootstrap,
  fetchContinuingThreads,
  fetchCorpora,
  fetchCorpusMessages,
  fetchCorpusParticipants,
  fetchCorpusSnapshots,
  fetchGroupPortrait,
  fetchMicroscope,
  fetchRelationshipPairs,
  fetchSavedInvestigations,
  runBaseAnalysis,
  fetchScopedMicroscope,
  fetchScopedSource,
  fetchWorkspace,
  renameCorpus,
  searchArchive,
  uploadExport,
  uploadMergedExports,
} from './api/client'
import {
  IMMUTABLE_SNAPSHOT_QUERY,
  LIVE_COORDINATION_QUERY,
  attachPrefetchInvalidationGuard,
  invalidateAfterImport as invalidateCorpusAfterImport,
  removeDeletedCorpusQueries,
} from './api/queryOptions'
import { reconcileCorpusReadEpochs } from './api/idbCache'
import { evictFactsPackForCorpus } from './workers/columnarClient'
import type {
  ArchiveSearchHit,
  ArchiveSearchResponse,
  EvidenceBasketItem,
  ImportPlatform,
  InterpretationLens,
  Microscope,
  ReactionNames,
  SavedInvestigationRead,
  ScopedSourceTurn,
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
import {
  type SourceDeepLink,
  pushSearchRefClearingDeepLink,
  readSourceDeepLinkFromLocation,
  writeSourceDeepLinkToHistory,
} from './sourceLinkState'
import { AnalysisMicroscope } from './components/AnalysisMicroscope'
import { ArchiveSearchPanel } from './components/ArchiveSearchPanel'
import { EvidenceChain } from './components/EvidenceChain'
import { GroupPortraitPanel } from './components/GroupPortraitPanel'
import { RecalculationBanner } from './components/RecalculationBanner'
import { WorkspaceRecovery } from './components/WorkspaceRecovery'
import { ImportDialog } from './components/ImportDialog'
import { ImportReportDialog } from './components/ImportReport'
import { InvestigationComposerModal } from './components/InvestigationComposerModal'
import {
  GroupLiveFindingsStrip,
  PeopleInvestigationsView,
} from './components/InvestigationsWorkspace'
import { MessageTimeline } from './components/MessageTimeline'
import { TooltipProvider } from './components/MetricTip'
import { PREVIEW_LIMIT } from './components/search/SearchPreview'
import { SourceContextReader } from './components/SourceContextReader'
import { ThreadComposerModal } from './components/ThreadComposerModal'
import { EvidenceBasketTray } from './components/EvidenceBasketTray'
import { ExcludedPeoplePanel } from './components/ExcludedPeoplePanel'
import type { GuideChapterId } from './components/guide/HowToReadView'
import { MobileNavigation } from './components/MobileNavigation'
import { ObservatoryOverview } from './components/ObservatoryOverview'
import { RunStrip } from './components/RunStrip'
import { ScopeBar } from './components/ScopeBar'
import { METHOD_GROUPS, type NavigationMode, Sidebar } from './components/Sidebar'
import { Topbar } from './components/Topbar'
import { LazyViewBoundary } from './components/ui/LazyViewBoundary'
import { OpenGuideContext } from './components/ui/openGuide'
import { selectDefaultCorpus } from './corpusSelection'
import { useIsMobile } from './hooks/useIsMobile'
import { usePageScroll } from './hooks/usePageScroll'
import { useTheme } from './hooks/useTheme'
import {
  LazyAnnotationWorkbench,
  LazyCapabilitiesWorkbench,
  LazyConversationGraphWorkbench,
  LazyExperimentalDynamicsWorkbench,
  LazyHowToReadView,
  LazyIdeaHistoryView,
  LazyInteractionDynamicsWorkbench,
  LazyKnowledgeFlowWorkbench,
  LazyLinguisticWorkbench,
  LazyMethodsHubView,
  LazyNetworkSequenceWorkbench,
  LazyOutcomeWorkbench,
  LazyReasoningGraphWorkbench,
  LazyRecoveryLabWorkbench,
  LazyRelationshipAtlasView,
  LazySavedInvestigationsView,
  LazySemanticIdentityWorkbench,
  LazySemanticStateWorkbench,
  LazyStanceTrajectoryWorkbench,
  LazyStatisticalSynthesisWorkbench,
  preloadNavChunk,
} from './lazyViews'
import { AppSkeleton, SkeletonDetail, SkeletonPage } from './components/ui/Skeleton'

const NAV_MODE_STORAGE_KEY = 'hetaira.navMode'
/** Sections with a list on the left. */
const LIST_NAVS = new Set(['Участники', 'Отношения', 'Идеи и споры', 'Исследования'])
const PILOT_ONLY_NAVS = new Set(['Обзор', 'Участники', 'Отношения', 'Идеи и споры'])

function readSavedNavMode(): NavigationMode {
  try {
    return window.localStorage.getItem(NAV_MODE_STORAGE_KEY) === 'legacy' ? 'legacy' : 'pilot'
  } catch {
    return 'pilot'
  }
}

function writeSavedNavMode(mode: NavigationMode) {
  try {
    window.localStorage.setItem(NAV_MODE_STORAGE_KEY, mode)
  } catch {
    // Ignore storage failures in restricted browser environments.
  }
}

const VALID_INVESTIGATION_LENSES = new Set<InterpretationLens>([
  'intellectual',
  'social',
  'relational',
  'cultural',
  'personal',
  'historical',
])

const INVESTIGATION_VIEW_PARAMS = [
  'view',
  'corpus',
  'scope_snapshot',
  'subject',
  'lens',
  'investigation',
  'pair',
  'topic',
  'idea',
  'version',
  'idea_snapshot',
  'chapter',
  'method',
  'plan',
] as const

const METHOD_ITEMS: ReadonlyArray<{ label: string; runType: string }> = METHOD_GROUPS.flatMap(
  ({ items }) => [...items],
)

/** A method's stable name in the address; undefined for a section that is not a method. */
function methodKeyOf(nav: string): string | undefined {
  return METHOD_ITEMS.find(({ label }) => label === nav)?.runType
}

function methodNavOf(key: string): string {
  return METHOD_ITEMS.find(({ runType }) => runType === key)?.label ?? 'Методы и проверка'
}

const VALID_GUIDE_CHAPTERS = new Set<GuideChapterId>([
  'signs',
  'chain',
  'kitagawa',
  'snapshots',
  'authors',
  'protocols',
])

type InvestigationViewName =
  | 'group'
  | 'people'
  | 'relationships'
  | 'ideas'
  | 'investigations'
  | 'methods'
  | 'guide'
  | 'corpora'
  | ''

function readInvestigationViewFromLocation(): {
  view: InvestigationViewName
  corpus: string
  scopeSnapshot: string
  subject: string
  lens: InterpretationLens | ''
  investigation: string
  pair: string
  topic: string
  idea: string
  version: number | null
  ideaSnapshot: string
  chapter: GuideChapterId
  method: string
  plan: boolean
} {
  const params = new URLSearchParams(window.location.search)
  const rawView = params.get('view')
  const view: InvestigationViewName =
    rawView === 'group' ||
    rawView === 'people' ||
    rawView === 'relationships' ||
    rawView === 'ideas' ||
    rawView === 'investigations' ||
    rawView === 'methods' ||
    rawView === 'guide' ||
    rawView === 'corpora'
      ? rawView
      : ''
  const corpus = view ? (params.get('corpus') ?? '') : ''
  const ideaSnapshot = params.get('idea_snapshot') ?? ''
  const scopeSnapshot = params.get('scope_snapshot') ?? ideaSnapshot
  const subject = params.get('subject') ?? ''
  const rawLens = params.get('lens') ?? ''
  const lens = VALID_INVESTIGATION_LENSES.has(rawLens as InterpretationLens)
    ? (rawLens as InterpretationLens)
    : ''
  const investigation = params.get('investigation') ?? ''
  const pair = params.get('pair') ?? ''
  const topic = params.get('topic') ?? ''
  const idea = params.get('idea') ?? ''
  const rawVersion = params.get('version')
  const parsedVersion = rawVersion && /^\d+$/.test(rawVersion) ? Number.parseInt(rawVersion, 10) : null
  const version = parsedVersion && parsedVersion >= 1 ? parsedVersion : null
  const rawChapter = params.get('chapter') ?? ''
  const chapter: GuideChapterId = VALID_GUIDE_CHAPTERS.has(rawChapter as GuideChapterId)
    ? (rawChapter as GuideChapterId)
    : 'signs'
  return {
    view,
    corpus,
    scopeSnapshot,
    subject,
    lens,
    investigation,
    pair,
    topic,
    idea,
    version,
    ideaSnapshot,
    chapter,
    method: params.get('method') ?? '',
    plan: params.get('plan') === '1',
  }
}

function stripInvestigationViewParamsInPlace(keepCorpus = false) {
  const url = new URL(window.location.href)
  const hasActiveSourceDeepLink =
    url.searchParams.has('snapshot') && url.searchParams.has('message')
  let changed = false
  for (const key of INVESTIGATION_VIEW_PARAMS) {
    if (key === 'corpus' && (keepCorpus || hasActiveSourceDeepLink)) continue
    if (url.searchParams.has(key)) {
      url.searchParams.delete(key)
      changed = true
    }
  }
  if (changed) {
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  }
}

function writeInvestigationViewToHistory(
  params: {
    view: Exclude<InvestigationViewName, ''>
    corpus?: string
    scopeSnapshot?: string
    subject?: string
    lens?: InterpretationLens | ''
    investigation?: string
    pair?: string
    topic?: string
    idea?: string
    version?: number | null
    ideaSnapshot?: string
    chapter?: GuideChapterId
    method?: string
    plan?: boolean
  },
  replace = false,
) {
  const url = new URL(window.location.href)
  for (const key of [
    'search_ref',
    'corpus',
    'snapshot',
    'message',
    'revision',
    'start',
    'end',
    'span_hash',
    ...INVESTIGATION_VIEW_PARAMS,
  ]) {
    url.searchParams.delete(key)
  }
  url.searchParams.set('view', params.view)
  if (params.corpus) url.searchParams.set('corpus', params.corpus)
  const resolvedScopeSnap = params.scopeSnapshot || params.ideaSnapshot || ''
  if (resolvedScopeSnap && params.view !== 'investigations') {
    url.searchParams.set('scope_snapshot', resolvedScopeSnap)
  }
  if (params.view === 'people' && params.subject) url.searchParams.set('subject', params.subject)
  if (params.view === 'people' && params.plan) url.searchParams.set('plan', '1')
  if (params.view === 'relationships') {
    if (params.pair) url.searchParams.set('pair', params.pair)
    if (params.topic) url.searchParams.set('topic', params.topic)
  }
  if (params.view === 'ideas') {
    if (params.idea) url.searchParams.set('idea', params.idea)
    if (params.version && params.version >= 1) url.searchParams.set('version', String(params.version))
    if (resolvedScopeSnap) url.searchParams.set('idea_snapshot', resolvedScopeSnap)
  }
  if (
    (params.view === 'people' ||
      params.view === 'group' ||
      params.view === 'relationships' ||
      params.view === 'ideas') &&
    params.lens
  ) {
    url.searchParams.set('lens', params.lens)
  }
  if (params.view === 'investigations' && params.investigation) {
    url.searchParams.set('investigation', params.investigation)
  }
  if (params.view === 'guide' && params.chapter) {
    url.searchParams.set('chapter', params.chapter)
  }
  if (params.view === 'methods' && params.method) {
    url.searchParams.set('method', params.method)
  }
  const next = `${url.pathname}${url.search}${url.hash}`
  if (replace) {
    window.history.replaceState(window.history.state, '', next)
  } else {
    window.history.pushState({ hetairaView: params }, '', next)
  }
}

export default function App() {
  return <TooltipProvider><AppWorkspace /></TooltipProvider>
}

function AppWorkspace() {
  const queryClient = useQueryClient()
  const { theme, toggleTheme } = useTheme()
  const isMobile = useIsMobile()
  const initialDeepLinkRef = useRef<SourceDeepLink | null | undefined>(undefined)
  if (initialDeepLinkRef.current === undefined) {
    initialDeepLinkRef.current = readSourceDeepLinkFromLocation()
  }
  const initialDeepLink = initialDeepLinkRef.current
  const initialInvViewRef = useRef<ReturnType<typeof readInvestigationViewFromLocation> | undefined>(
    undefined,
  )
  if (initialInvViewRef.current === undefined) {
    initialInvViewRef.current = readInvestigationViewFromLocation()
  }
  const initialInvView = initialInvViewRef.current

  const [navMode, setNavMode] = useState<NavigationMode>(() => {
    if (
      initialInvView.view === 'group' ||
      initialInvView.view === 'people' ||
      initialInvView.view === 'relationships' ||
      initialInvView.view === 'ideas'
    ) {
      return 'pilot'
    }
    return readSavedNavMode()
  })
  const navModeRef = useRef<NavigationMode>(navMode)
  navModeRef.current = navMode

  const [overviewPage, setOverviewPage] = useState<'community' | 'how-we-speak'>('community')
  const [howWeSpeakRequest, setHowWeSpeakRequest] = useState(0)
  const [activeNav, setActiveNav] = useState(() => {
    if (initialDeepLink) return 'Корпусы'
    if (initialInvView.view === 'people') return 'Участники'
    if (initialInvView.view === 'relationships') return 'Отношения'
    if (initialInvView.view === 'ideas') return 'Идеи и споры'
    if (initialInvView.view === 'investigations') return 'Исследования'
    if (initialInvView.view === 'methods') return methodNavOf(initialInvView.method)
    if (initialInvView.view === 'corpora') return 'Корпусы'
    if (initialInvView.view === 'guide') return 'Как читать'
    if (initialInvView.view === 'group') return 'Обзор'
    return readSavedNavMode() === 'legacy' ? 'Корпусы' : 'Обзор'
  })
  const [guideChapter, setGuideChapter] = useState<GuideChapterId>(initialInvView.chapter)
  const [selectedPeopleSubjectId, setSelectedPeopleSubjectId] = useState(initialInvView.subject)
  const [ownerPlanOpen, setOwnerPlanOpen] = useState(initialInvView.plan)
  const [ownerPlanSuggestedId, setOwnerPlanSuggestedId] = useState('')
  const [selectedPairKey, setSelectedPairKey] = useState(initialInvView.pair)
  const [selectedPairTopic, setSelectedPairTopic] = useState(initialInvView.topic)
  const [selectedIdeaKey, setSelectedIdeaKey] = useState(initialInvView.idea)
  const [selectedIdeaVersion, setSelectedIdeaVersion] = useState<number | null>(
    initialInvView.version,
  )
  const [selectedScopeSnapshotId, setSelectedScopeSnapshotId] = useState(
    initialInvView.scopeSnapshot,
  )
  const [originScope, setOriginScope] = useState<{
    corpusId: string
    label: string
    href: string
  } | null>(null)
  const [selectedLens, setSelectedLens] = useState<InterpretationLens | ''>(initialInvView.lens)
  const [selectedInvestigationId, setSelectedInvestigationId] = useState(
    initialInvView.investigation,
  )
  const [requestedCorpusId, setRequestedCorpusId] = useState(
    initialDeepLink?.corpusId || initialInvView.corpus || '',
  )
  const [selectedMessageId, setSelectedMessageId] = useState(initialDeepLink?.messageId ?? '')
  const [selectedRevisionId, setSelectedRevisionId] = useState(initialDeepLink?.revisionId ?? '')
  const [activeSourceLink, setActiveSourceLink] = useState<SourceDeepLink | null>(initialDeepLink)
  const [query, setQuery] = useState('')
  const [querySyncKey, setQuerySyncKey] = useState(0)
  const queryDraftRef = useRef('')
  const syncQuery = useCallback((value: string) => {
    queryDraftRef.current = value
    setQuery(value)
    setQuerySyncKey((key) => key + 1)
  }, [])
  const prefetchTimerRef = useRef<number | null>(null)
  const cancelPrefetchNav = useCallback(() => {
    if (prefetchTimerRef.current !== null) {
      window.clearTimeout(prefetchTimerRef.current)
      prefetchTimerRef.current = null
    }
  }, [])
  useEffect(() => cancelPrefetchNav, [cancelPrefetchNav])
  useEffect(() => attachPrefetchInvalidationGuard(queryClient), [queryClient])
  const [importOpen, setImportOpen] = useState(false)
  const [importReport, setImportReport] = useState<ReactionNames | null>(null)
  const [composerOpen, setComposerOpen] = useState(false)
  const [composerMountedForCorpus, setComposerMountedForCorpus] = useState('')
  const [threadComposerOpen, setThreadComposerOpen] = useState(false)
  const [threadComposerMountedForCorpus, setThreadComposerMountedForCorpus] = useState('')
  const openComposer = useCallback(() => {
    setComposerMountedForCorpus(activeCorpusRef.current)
    setComposerOpen(true)
  }, [])
  const openThreadComposer = useCallback(() => {
    setThreadComposerMountedForCorpus(activeCorpusRef.current)
    setThreadComposerOpen(true)
  }, [])
  const [evidenceBasket, setEvidenceBasket] = useState<EvidenceBasketItem[]>([])

  // Editable filter draft vs committed/submitted search scope (keeps pagination & Back consistent).
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [filters, setFilters] = useState<ArchiveSearchFilterDraft>(DEFAULT_ARCHIVE_SEARCH_FILTERS)
  const [committedQuery, setCommittedQuery] = useState('')
  const [committedFilters, setCommittedFilters] = useState<ArchiveSearchFilterDraft>(
    DEFAULT_ARCHIVE_SEARCH_FILTERS,
  )
  const [committedSnapshotId, setCommittedSnapshotId] = useState(
    initialDeepLink?.snapshotId ?? '',
  )

  const [searchActive, setSearchActive] = useState(false)
  const [searchByMeaning, setSearchByMeaning] = useState(false)
  // On a narrow screen «Корпусы» shows one column at a time.
  const [corpusPart, setCorpusPart] = useState<'list' | 'main' | 'side'>('list')
  const pageScroll = usePageScroll(activeNav, corpusPart)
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
  const activeSnapshotIdRef = useRef('')
  const selectedMessageIdRef = useRef(initialDeepLink?.messageId ?? '')
  const selectedRevisionIdRef = useRef(initialDeepLink?.revisionId ?? '')
  const searchHitsRef = useRef<ArchiveSearchHit[]>([])
  const searchPageCountRef = useRef(0)

  const updateSelection = useCallback((messageId: string, revisionId = '') => {
    selectedMessageIdRef.current = messageId
    selectedRevisionIdRef.current = revisionId
    setSelectedMessageId(messageId)
    setSelectedRevisionId(revisionId)
  }, [])

  const bootstrapQuery = useQuery({
    queryKey: ['bootstrap', requestedCorpusId],
    queryFn: ({ signal }) => fetchBootstrap(requestedCorpusId || undefined, signal),
    ...LIVE_COORDINATION_QUERY,
  })
  const bootstrapData = bootstrapQuery.data ?? null
  const bootstrapAvailable = bootstrapQuery.isSuccess && bootstrapData !== null
  const bootstrapFallback = bootstrapQuery.isSuccess && bootstrapData === null

  useEffect(() => {
    if (!bootstrapAvailable || !bootstrapData?.corpus?.id || !bootstrapData.read_epochs) return
    void reconcileCorpusReadEpochs(
      queryClient,
      bootstrapData.corpus.id,
      bootstrapData.read_epochs,
    )
  }, [bootstrapAvailable, bootstrapData?.corpus?.id, bootstrapData?.read_epochs, queryClient])

  const corporaQuery = useQuery({
    queryKey: ['corpora'],
    queryFn: ({ signal }) => fetchCorpora(signal),
    enabled: bootstrapFallback,
    ...LIVE_COORDINATION_QUERY,
  })
  const resolvedCorpora = bootstrapAvailable ? bootstrapData.corpora : corporaQuery.data
  const defaultCorpus = selectDefaultCorpus(resolvedCorpora)
  const corpusId =
    bootstrapAvailable && bootstrapData.corpus
      ? bootstrapData.corpus.id
      : requestedCorpusId || defaultCorpus?.id || ''
  activeCorpusRef.current = corpusId

  const workspaceQuery = useQuery({
    queryKey: ['workspace', corpusId],
    queryFn: ({ signal }) => fetchWorkspace(corpusId, signal),
    enabled: bootstrapFallback && Boolean(corpusId),
    ...LIVE_COORDINATION_QUERY,
  })
  const snapshotsQuery = useQuery({
    queryKey: ['corpus-snapshots', corpusId],
    queryFn: ({ signal }) => fetchCorpusSnapshots(corpusId, signal),
    enabled: bootstrapFallback && Boolean(corpusId),
    ...LIVE_COORDINATION_QUERY,
  })
  const corpusSnapshots = bootstrapAvailable
    ? bootstrapData.snapshots
    : (snapshotsQuery.data ?? [])
  const activeOverview = bootstrapAvailable
    ? bootstrapData.overview
    : (workspaceQuery.data?.overview ?? null)
  const activeCorpusData = bootstrapAvailable
    ? bootstrapData.corpus
    : (workspaceQuery.data?.corpus ?? null)
  const activeRun = bootstrapAvailable ? bootstrapData.run : (workspaceQuery.data?.run ?? null)
  const activeDefaultSelectedMessageId = bootstrapAvailable
    ? (bootstrapData.selected_message_id ?? '')
    : (workspaceQuery.data?.selected_message_id ?? '')
  const activeSnapshotId = activeOverview?.snapshot_id ?? ''
  activeSnapshotIdRef.current = activeSnapshotId
  const needsMessagesFetch =
    bootstrapAvailable &&
    bootstrapData.status === 'ready' &&
    Boolean(corpusId && activeSnapshotId) &&
    (activeNav === 'Корпусы' ||
      activeNav === 'Лингвистика' ||
      (activeOverview?.message_count ?? 0) <= 200)
  const messagesQuery = useQuery({
    queryKey: ['corpus-messages', corpusId, activeSnapshotId],
    queryFn: ({ signal }) => fetchCorpusMessages(corpusId, activeSnapshotId, 200, signal),
    enabled: needsMessagesFetch,
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })
  const snapshotsPending = bootstrapAvailable ? false : snapshotsQuery.isPending
  const snapshotsSuccess = bootstrapAvailable ? true : snapshotsQuery.isSuccess
  const scopeSnapshotPendingValidation = Boolean(
    selectedScopeSnapshotId && snapshotsPending,
  )
  const isInvalidScopeSnapshot = Boolean(
    selectedScopeSnapshotId &&
      snapshotsSuccess &&
      corpusSnapshots.length > 0 &&
      !corpusSnapshots.some((s) => s.id === selectedScopeSnapshotId),
  )
  const validatedScopeSnapshotId =
    selectedScopeSnapshotId && !isInvalidScopeSnapshot && !scopeSnapshotPendingValidation
      ? selectedScopeSnapshotId
      : ''
  const effectiveScopeSnapshotId = isInvalidScopeSnapshot
    ? ''
    : validatedScopeSnapshotId || activeSnapshotId
  const searchSnapshotId = searchActive
    ? committedSnapshotId || searchResponse?.snapshot_id || effectiveScopeSnapshotId
    : effectiveScopeSnapshotId
  const isSnapshotSwitchableInvestigationNav =
    activeNav === 'Обзор' ||
    activeNav === 'Участники' ||
    activeNav === 'Отношения' ||
    activeNav === 'Идеи и споры'
  const scopeBarSnapshotId =
    activeNav === 'Корпусы' && activeSourceLink && !searchActive
      ? activeSourceLink.snapshotId
      : activeNav === 'Корпусы' && searchActive
        ? searchSnapshotId || activeSnapshotId
        : isSnapshotSwitchableInvestigationNav
          ? effectiveScopeSnapshotId
          : activeSnapshotId

  const facetsQuery = useQuery({
    queryKey: ['archive-search-facets', corpusId, searchSnapshotId],
    queryFn: ({ signal }) =>
      fetchArchiveSearchFacets(corpusId, searchSnapshotId || undefined, signal),
    enabled: Boolean(corpusId && (filtersOpen || searchActive || composerOpen)),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const corpusBasketSnapshots = Array.from(
    new Set(
      evidenceBasket
        .filter((item) => item.corpus_id === corpusId)
        .map((item) => item.snapshot_id),
    ),
  )
  const threadComposerSnapshotId =
    corpusBasketSnapshots.length === 1 ? corpusBasketSnapshots[0] : activeSnapshotId

  const composerThreadsQuery = useQuery({
    queryKey: ['continuing-threads', corpusId, threadComposerSnapshotId],
    queryFn: ({ signal }) =>
      fetchContinuingThreads(corpusId, threadComposerSnapshotId || undefined, signal),
    enabled: Boolean(corpusId && threadComposerOpen && corpusBasketSnapshots.length <= 1),
  })

  const scopedSourceQuery = useQuery({
    queryKey: [
      'scoped-source',
      activeSourceLink?.corpusId ?? '',
      activeSourceLink?.snapshotId ?? '',
      activeSourceLink?.messageId ?? '',
      activeSourceLink?.revisionId ?? '',
      activeSourceLink?.startCodepoint ?? '',
      activeSourceLink?.endCodepoint ?? '',
      activeSourceLink?.spanHash ?? '',
    ],
    queryFn: ({ signal }) =>
      fetchScopedSource(
        activeSourceLink!.corpusId,
        activeSourceLink!.snapshotId,
        activeSourceLink!.messageId,
        {
          revisionId: activeSourceLink!.revisionId,
          startCodepoint: activeSourceLink!.startCodepoint,
          endCodepoint: activeSourceLink!.endCodepoint,
          spanHash: activeSourceLink!.spanHash,
        },
        signal,
      ),
    enabled: Boolean(activeSourceLink && !activeSourceLink.invalidSpanReason),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const effectiveMessageId = selectedMessageId || activeDefaultSelectedMessageId
  const scopedMicroscopeSnapshotId =
    activeSourceLink?.snapshotId || (selectedRevisionId ? searchSnapshotId : '')
  const isScopedMicroscope = Boolean(
    scopedMicroscopeSnapshotId && (activeSourceLink?.corpusId || corpusId),
  )
  const needsMicroscopeFetch =
    activeNav === 'Корпусы' &&
    Boolean(effectiveMessageId && !activeSourceLink?.invalidSpanReason) &&
    (isScopedMicroscope ||
      effectiveMessageId !== workspaceQuery.data?.selected_message_id ||
      !workspaceQuery.data?.microscope)
  const microscopeQuery = useQuery({
    queryKey: [
      'microscope',
      isScopedMicroscope ? 'scoped' : 'legacy',
      isScopedMicroscope ? activeSourceLink?.corpusId || corpusId : '',
      isScopedMicroscope ? scopedMicroscopeSnapshotId : '',
      effectiveMessageId,
      isScopedMicroscope ? activeSourceLink?.revisionId ?? selectedRevisionId : '',
    ],
    queryFn: ({ signal }) => {
      if (isScopedMicroscope) {
        return fetchScopedMicroscope(
          activeSourceLink?.corpusId || corpusId,
          scopedMicroscopeSnapshotId,
          effectiveMessageId,
          activeSourceLink?.revisionId || selectedRevisionId || undefined,
          signal,
        )
      }
      return fetchMicroscope(effectiveMessageId, signal)
    },
    enabled: needsMicroscopeFetch,
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const invalidateAfterImport = useCallback(
    async (targetCorpusId: string) => {
      await invalidateCorpusAfterImport(queryClient, targetCorpusId)
    },
    [queryClient],
  )

  const sourceKey = activeSourceLink
    ? `${activeSourceLink.snapshotId}:${activeSourceLink.messageId}:${activeSourceLink.revisionId ?? ''}`
    : ''
  const [shownSourceKey, setShownSourceKey] = useState('')
  if (sourceKey !== shownSourceKey) {
    setShownSourceKey(sourceKey)
    if (sourceKey) setCorpusPart('main')
  }

  const analyzeMutation = useMutation({
    mutationFn: (target: { corpusId: string; snapshotId: string }) =>
      runBaseAnalysis(target.corpusId, target.snapshotId),
    onSuccess: async (_res, target) => {
      // Invalidate queries scoped to the analyzed corpus instead of wiping other corpora.
      await Promise.all([
        invalidateAfterImport(target.corpusId),
        queryClient.invalidateQueries({ queryKey: ['recalculation-status', target.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['observatory', target.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['microscope'] }),
      ])
    },
  })

  const importMutation = useMutation({
    mutationFn: ({
      targetCorpusId,
      platform,
      file,
    }: {
      targetCorpusId: string
      platform: ImportPlatform
      file: File
    }) => uploadExport(targetCorpusId, platform, file),
    onSuccess: async (res, vars) => {
      if (res.reactions?.total) setImportReport(res.reactions)
      await invalidateAfterImport(vars.targetCorpusId)
    },
  })

  const mergeImportMutation = useMutation({
    mutationFn: ({
      targetCorpusId,
      files,
      options,
    }: {
      targetCorpusId: string
      files: File[]
      options: { platform: 'auto' | 'telegram' | 'telegram_html'; preserveInputOrder: boolean }
    }) => uploadMergedExports(targetCorpusId, files, options),
    onSuccess: async (_res, vars) => {
      await invalidateAfterImport(vars.targetCorpusId)
    },
  })

  const resetSearchState = useCallback(
    (clearHistory = false) => {
      searchAbortRef.current?.abort()
      searchAbortRef.current = null
      searchRequestSeqRef.current += 1
      searchHitsRef.current = []
      searchPageCountRef.current = 0
      syncQuery('')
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
      setActiveSourceLink(null)
      updateSelection('', '')
      if (clearHistory) {
        pushOpaqueSearchRef(null, true)
        writeSourceDeepLinkToHistory(null, true)
      }
    },
    [syncQuery, updateSelection],
  )

  // Restore opaque local search state AND exact-source deep links on browser Back/Forward.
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
      setOriginScope(null)

      const refId = readSearchRefFromLocation()
      const deepLink = readSourceDeepLinkFromLocation()

      if (!refId && !deepLink) {
        resetSearchState(false)
        const invView = readInvestigationViewFromLocation()
        if (invView.corpus && invView.corpus !== activeCorpusRef.current) {
          setRequestedCorpusId(invView.corpus)
        }
        if (invView.view === 'people') {
          setNavMode('pilot')
          setActiveNav('Участники')
          setSelectedScopeSnapshotId(invView.scopeSnapshot)
          setSelectedPeopleSubjectId(invView.subject)
          setOwnerPlanOpen(invView.plan)
          setSelectedLens(invView.lens)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedInvestigationId('')
        } else if (invView.view === 'relationships') {
          setNavMode('pilot')
          setActiveNav('Отношения')
          setSelectedScopeSnapshotId(invView.scopeSnapshot)
          setSelectedPairKey(invView.pair)
          setSelectedPairTopic(invView.topic)
          setSelectedLens(invView.lens)
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedInvestigationId('')
        } else if (invView.view === 'ideas') {
          setNavMode('pilot')
          setActiveNav('Идеи и споры')
          setSelectedScopeSnapshotId(invView.scopeSnapshot)
          setSelectedIdeaKey(invView.idea)
          setSelectedIdeaVersion(invView.version)
          setSelectedLens(invView.lens)
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedInvestigationId('')
        } else if (invView.view === 'investigations') {
          setActiveNav('Исследования')
          setSelectedScopeSnapshotId('')
          setSelectedInvestigationId(invView.investigation)
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedLens('')
        } else if (invView.view === 'methods') {
          setActiveNav(methodNavOf(invView.method))
        } else if (invView.view === 'corpora') {
          setActiveNav('Корпусы')
          setSelectedScopeSnapshotId(invView.scopeSnapshot)
        } else if (invView.view === 'guide') {
          setActiveNav('Как читать')
          setGuideChapter(invView.chapter)
        } else if (invView.view === 'group') {
          setNavMode('pilot')
          setActiveNav('Обзор')
          setSelectedScopeSnapshotId(invView.scopeSnapshot)
          setSelectedLens(invView.lens)
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedInvestigationId('')
        } else {
          setActiveNav(navModeRef.current === 'legacy' ? 'Корпусы' : 'Обзор')
          setSelectedScopeSnapshotId('')
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedLens('')
          setSelectedInvestigationId('')
        }
        return
      }

      if (refId) {
        const record = loadSearchSessionRecord(refId)
        if (!record) {
          if (deepLink?.corpusId && deepLink.corpusId !== activeCorpusRef.current) {
            setSelectedScopeSnapshotId('')
            setSelectedPeopleSubjectId('')
            setOwnerPlanOpen(false)
            setSelectedPairKey('')
            setSelectedPairTopic('')
            setSelectedIdeaKey('')
            setSelectedIdeaVersion(null)
            setSelectedLens('')
            setSelectedInvestigationId('')
            setRequestedCorpusId(deepLink.corpusId)
          }
          searchHitsRef.current = []
          searchPageCountRef.current = 0
          syncQuery('')
          setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
          setCommittedQuery('')
          setCommittedFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
          setCommittedSnapshotId(deepLink?.snapshotId ?? '')
          setSearchHits([])
          setSearchResponse(null)
          setSearchPageCount(0)
          setActiveSearchRefId(null)
          setSearchActive(true)
          setSearchByMeaning(false)
          setActiveNav('Корпусы')
          setExpiredRefNotice('Сохранённая страница поиска устарела — выполните поиск повторно.')
          setSelectedLens('')
          setActiveSourceLink(deepLink)
          updateSelection(deepLink?.messageId ?? '', deepLink?.revisionId ?? '')
          return
        }
        if (deepLink && record.corpusId && deepLink.corpusId !== record.corpusId) {
          // Cross-corpus history URL conflict: prefer the explicit deep link on a single corpus
          // and drop the incompatible search record so search/workspace/source/microscope agree.
          if (deepLink.corpusId !== activeCorpusRef.current) {
            setSelectedScopeSnapshotId('')
            setSelectedPeopleSubjectId('')
            setOwnerPlanOpen(false)
            setSelectedPairKey('')
            setSelectedPairTopic('')
            setSelectedIdeaKey('')
            setSelectedIdeaVersion(null)
            setSelectedLens('')
            setSelectedInvestigationId('')
            setRequestedCorpusId(deepLink.corpusId)
          }
          searchHitsRef.current = []
          searchPageCountRef.current = 0
          syncQuery('')
          setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
          setCommittedQuery('')
          setCommittedFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
          setSearchHits([])
          setSearchResponse(null)
          setSearchPageCount(0)
          setExpiredRefNotice(null)
          setFiltersOpen(false)
          setSearchActive(false)
          setActiveSearchRefId(null)
          setCommittedSnapshotId(deepLink.snapshotId)
          setSelectedLens('')
          setActiveSourceLink(deepLink)
          setActiveNav('Корпусы')
          updateSelection(deepLink.messageId, deepLink.revisionId ?? '')
          return
        }
        if (record.corpusId && record.corpusId !== activeCorpusRef.current) {
          setSelectedScopeSnapshotId('')
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedLens('')
          setSelectedInvestigationId('')
          setRequestedCorpusId(record.corpusId)
        }
        const restoredSnapshot = record.snapshotId ?? record.response?.snapshot_id ?? ''
        const restoredCorpus = record.corpusId || activeCorpusRef.current
        const matchesActiveLatest =
          restoredCorpus === activeCorpusRef.current &&
          Boolean(activeSnapshotIdRef.current) &&
          restoredSnapshot === activeSnapshotIdRef.current
        searchHitsRef.current = record.hits
        searchPageCountRef.current = record.pageCount
        syncQuery(record.query)
        setFilters(record.filters)
        setCommittedQuery(record.query)
        setCommittedFilters(record.filters)
        setCommittedSnapshotId(restoredSnapshot)
        setSelectedScopeSnapshotId(
          restoredSnapshot && !matchesActiveLatest ? restoredSnapshot : '',
        )
        setSelectedLens('')
        setSearchHits(record.hits)
        setSearchResponse(record.response)
        setSearchPageCount(record.pageCount)
        setExpiredRefNotice(null)
        setActiveSearchRefId(record.refId)
        setSearchActive(true)
        setSearchByMeaning(false)
        setActiveNav('Корпусы')
        setActiveSourceLink(deepLink)
        // Never inherit an unrelated search hit's revision when a deep link omits revisionId.
        if (deepLink) {
          updateSelection(deepLink.messageId, deepLink.revisionId ?? '')
        } else {
          updateSelection(record.selectedMessageId, record.selectedRevisionId)
        }
        return
      }

      if (deepLink) {
        if (deepLink.corpusId !== activeCorpusRef.current) {
          setSelectedScopeSnapshotId('')
          setSelectedPeopleSubjectId('')
          setOwnerPlanOpen(false)
          setSelectedPairKey('')
          setSelectedPairTopic('')
          setSelectedIdeaKey('')
          setSelectedIdeaVersion(null)
          setSelectedLens('')
          setSelectedInvestigationId('')
          setRequestedCorpusId(deepLink.corpusId)
        }
        searchHitsRef.current = []
        searchPageCountRef.current = 0
        syncQuery('')
        setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
        setCommittedQuery('')
        setCommittedFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
        setSearchHits([])
        setSearchResponse(null)
        setSearchPageCount(0)
        setExpiredRefNotice(null)
        setFiltersOpen(false)
        setSearchActive(false)
        setActiveSearchRefId(null)
        setCommittedSnapshotId(deepLink.snapshotId)
        setSelectedLens('')
        setActiveSourceLink(deepLink)
        setActiveNav('Корпусы')
        updateSelection(deepLink.messageId, deepLink.revisionId ?? '')
      }
    }
    window.addEventListener('popstate', restoreFromLocation)
    return () => window.removeEventListener('popstate', restoreFromLocation)
  }, [resetSearchState, syncQuery, updateSelection])

  // Closing a search or a source leaves «Корпусы» itself, so its address must name it.
  useEffect(() => {
    if (activeNav !== 'Корпусы' || !corpusId) return
    if (readSearchRefFromLocation() || readSourceDeepLinkFromLocation()) return
    if (readInvestigationViewFromLocation().view) return
    writeInvestigationViewToHistory({ view: 'corpora', corpus: corpusId }, true)
  }, [activeNav, activeSearchRefId, activeSourceLink, corpusId, searchActive])

  // Abort any outstanding request and cancel pending prefetch timers on unmount.
  useEffect(() => {
    return () => {
      searchAbortRef.current?.abort()
      if (prefetchTimerRef.current !== null) {
        window.clearTimeout(prefetchTimerRef.current)
      }
    }
  }, [])

  const corpusBasketItems = useMemo(
    () => evidenceBasket.filter((item) => item.corpus_id === corpusId),
    [evidenceBasket, corpusId],
  )

  const handleOpenGuide = useCallback((chapter: GuideChapterId = 'signs') => {
    const currentCorpusId = activeCorpusRef.current
    setOriginScope(null)
    setActiveSourceLink(null)
    setSearchActive(false)
    setFiltersOpen(false)
    setGuideChapter(chapter)
    setActiveNav('Как читать')
    writeInvestigationViewToHistory(
      { view: 'guide', corpus: currentCorpusId, chapter },
      false,
    )
  }, [])

  const openGuideContextValue = useCallback(() => handleOpenGuide(), [handleOpenGuide])

  const handlePrefetchNav = useCallback(
    (label: string) => {
      if (prefetchTimerRef.current !== null) {
        window.clearTimeout(prefetchTimerRef.current)
      }
      prefetchTimerRef.current = window.setTimeout(() => {
        preloadNavChunk(label)
        const targetCorpus = activeCorpusRef.current
        if (!targetCorpus) return
        const snap = effectiveScopeSnapshotId || undefined
        if (label === 'Обзор') {
          void queryClient.prefetchQuery({
            queryKey: ['group-portrait', targetCorpus, snap ?? 'latest', '', selectedLens],
            queryFn: ({ signal }) =>
              fetchGroupPortrait(
                targetCorpus,
                {
                  ...(snap ? { snapshotId: snap } : {}),
                  ...(selectedLens ? { lens: selectedLens } : {}),
                },
                signal,
              ),
            staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
          })
        } else if (label === 'Участники') {
          void queryClient.prefetchQuery({
            queryKey: ['corpus-participants', targetCorpus, snap ?? ''],
            queryFn: ({ signal }) => fetchCorpusParticipants(targetCorpus, snap, signal),
            staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
          })
        } else if (label === 'Отношения') {
          void queryClient.prefetchQuery({
            queryKey: ['relationship-pairs', targetCorpus, snap ?? ''],
            queryFn: ({ signal }) => fetchRelationshipPairs(targetCorpus, snap, signal),
            staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
          })
        } else if (label === 'Идеи и споры') {
          void queryClient.prefetchQuery({
            queryKey: ['continuing-threads', targetCorpus, snap ?? ''],
            queryFn: ({ signal }) => fetchContinuingThreads(targetCorpus, snap, signal),
            staleTime: LIVE_COORDINATION_QUERY.staleTime,
          })
        } else if (label === 'Исследования') {
          void queryClient.prefetchQuery({
            queryKey: ['saved-investigations', targetCorpus, 'summary'],
            queryFn: ({ signal }) =>
              fetchSavedInvestigations(targetCorpus, signal, { summary: true }),
            staleTime: LIVE_COORDINATION_QUERY.staleTime,
          })
        } else if (label === 'Корпусы' && bootstrapAvailable && activeSnapshotIdRef.current) {
          const snapId = activeSnapshotIdRef.current
          void queryClient.prefetchQuery({
            queryKey: ['corpus-messages', targetCorpus, snapId],
            queryFn: ({ signal }) => fetchCorpusMessages(targetCorpus, snapId, 200, signal),
            staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
          })
        }
      }, 90)
    },
    [bootstrapAvailable, effectiveScopeSnapshotId, queryClient, selectedLens],
  )

  // Allow derived date-slice creation inside preflight cards to switch to the new slice corpus.
  useEffect(() => {
    const handleSelectCorpus = (event: Event) => {
      const nextId = (event as CustomEvent<{ corpusId?: string }>).detail?.corpusId
      if (!nextId) return
      setSelectedScopeSnapshotId('')
      setSelectedPeopleSubjectId('')
      setOwnerPlanOpen(false)
      setOwnerPlanSuggestedId('')
      setSelectedPairKey('')
      setSelectedPairTopic('')
      setSelectedIdeaKey('')
      setSelectedIdeaVersion(null)
      setSelectedLens('')
      setSelectedInvestigationId('')
      setActiveSourceLink(null)
      const { view, method, chapter } = readInvestigationViewFromLocation()
      if (view) writeInvestigationViewToHistory({ view, corpus: nextId, method, chapter }, true)
      setRequestedCorpusId(nextId)
    }
    window.addEventListener('hetaira:select-corpus', handleSelectCorpus)
    return () => window.removeEventListener('hetaira:select-corpus', handleSelectCorpus)
  }, [])

  // Close modals, clear origin return banner, and drop cross-corpus basket items on corpus switch.
  useEffect(() => {
    setImportOpen(false)
    setComposerOpen(false)
    setComposerMountedForCorpus('')
    setThreadComposerOpen(false)
    setThreadComposerMountedForCorpus('')
    setOriginScope((prev) => (prev && prev.corpusId === corpusId ? prev : null))
    setEvidenceBasket((prev) => prev.filter((item) => item.corpus_id === corpusId))
  }, [corpusId])

  const handlePinEvidence = useCallback((item: EvidenceBasketItem) => {
    setEvidenceBasket((prev) => {
      const sameCorpus = prev.filter((existing) => existing.corpus_id === item.corpus_id)
      const exists = sameCorpus.some(
        (existing) =>
          existing.snapshot_id === item.snapshot_id &&
          existing.message_id === item.message_id &&
          existing.revision_id === item.revision_id,
      )
      if (exists) return sameCorpus
      return [...sameCorpus, item]
    })
  }, [])

  const handleUpdateBasketItem = useCallback(
    (
      snapshotId: string,
      messageId: string,
      revisionId: string,
      patch: Partial<Pick<EvidenceBasketItem, 'role' | 'rationale'>>,
    ) => {
      setEvidenceBasket((prev) =>
        prev.map((item) =>
          item.snapshot_id === snapshotId &&
          item.message_id === messageId &&
          item.revision_id === revisionId
            ? { ...item, ...patch }
            : item,
        ),
      )
    },
    [],
  )

  const handleRemoveBasketItem = useCallback(
    (snapshotId: string, messageId: string, revisionId: string) => {
      setEvidenceBasket((prev) =>
        prev.filter(
          (item) =>
            !(
              item.snapshot_id === snapshotId &&
              item.message_id === messageId &&
              item.revision_id === revisionId
            ),
        ),
      )
    },
    [],
  )

  const handleRemoveBasketItems = useCallback(
    (
      targetCorpusId: string,
      itemsToRemove: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
    ) => {
      if (itemsToRemove.length === 0) return
      const keys = new Set(
        itemsToRemove.map((it) => `${it.snapshotId}\0${it.messageId}\0${it.revisionId}`),
      )
      setEvidenceBasket((prev) =>
        prev.filter(
          (item) =>
            !(
              item.corpus_id === targetCorpusId &&
              keys.has(`${item.snapshot_id}\0${item.message_id}\0${item.revision_id}`)
            ),
        ),
      )
    },
    [],
  )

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

      setOriginScope(null)
      setActiveNav('Корпусы')
      setSearchActive(true)
      setSearchByMeaning(false)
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
        setSelectedScopeSnapshotId(
          nextSnapshotId && nextSnapshotId !== activeSnapshotId ? nextSnapshotId : '',
        )
        if (!isAppend) {
          setActiveSourceLink(null)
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
        if (isAppend) {
          pushOpaqueSearchRef(refId, true)
        } else {
          // Single atomic pushState preserves any prior deep-link or view entry in browser history.
          pushSearchRefClearingDeepLink(refId, false)
          stripInvestigationViewParamsInPlace()
        }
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

  const changeCorpus = (id: string) => {
    resetSearchState(true)
    setOriginScope(null)
    setSelectedScopeSnapshotId('')
    setSelectedPeopleSubjectId('')
    setOwnerPlanOpen(false)
    setSelectedPairKey('')
    setSelectedPairTopic('')
    setSelectedIdeaKey('')
    setSelectedIdeaVersion(null)
    setSelectedLens('')
    setSelectedInvestigationId('')
    if (activeNav === 'Участники') {
      writeInvestigationViewToHistory({ view: 'people', corpus: id }, true)
    } else if (activeNav === 'Отношения') {
      writeInvestigationViewToHistory({ view: 'relationships', corpus: id }, true)
    } else if (activeNav === 'Идеи и споры') {
      writeInvestigationViewToHistory({ view: 'ideas', corpus: id }, true)
    } else if (activeNav === 'Исследования') {
      writeInvestigationViewToHistory({ view: 'investigations', corpus: id }, true)
    } else if (activeNav === 'Обзор') {
      writeInvestigationViewToHistory({ view: 'group', corpus: id }, true)
    } else if (activeNav === 'Корпусы') {
      writeInvestigationViewToHistory({ view: 'corpora', corpus: id }, true)
    } else if (activeNav === 'Как читать') {
      writeInvestigationViewToHistory({ view: 'guide', corpus: id, chapter: guideChapter }, true)
    } else {
      writeInvestigationViewToHistory(
        { view: 'methods', corpus: id, method: methodKeyOf(activeNav) },
        true,
      )
    }
    setRequestedCorpusId(id)
  }

  const bootstrapStatusError =
    bootstrapAvailable && bootstrapData.status === 'corpus_not_found'
      ? new Error('no corpus available')
      : bootstrapAvailable && bootstrapData.status === 'corpus_empty'
        ? new Error('corpus has no messages')
        : null
  const bootError =
    bootstrapQuery.error ?? bootstrapStatusError ?? corporaQuery.error ?? workspaceQuery.error
  const hasEmptyCorpora =
    (bootstrapAvailable && bootstrapData.status === 'empty_corpora') ||
    resolvedCorpora?.length === 0

  if (bootError || hasEmptyCorpora) {
    return (
      <WorkspaceRecovery
        key={corpusId}
        corpora={bootstrapQuery.error || corporaQuery.error ? undefined : resolvedCorpora}
        corpusId={corpusId}
        error={bootError}
        retrying={bootstrapQuery.isFetching || corporaQuery.isFetching || workspaceQuery.isFetching}
        onRetry={() => {
          void bootstrapQuery.refetch()
          if (bootstrapFallback) {
            void corporaQuery.refetch()
            if (corpusId) void workspaceQuery.refetch()
          }
        }}
        onOpenCorpus={changeCorpus}
        onCreateCorpus={async () => {
          const created = await createCorpus('Новый архив')
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
            queryClient.invalidateQueries({ queryKey: ['corpora'] }),
          ])
          changeCorpus(created.id)
        }}
        onImport={async (platform, file) => {
          await importMutation.mutateAsync({ targetCorpusId: corpusId, platform, file })
        }}
        onImportMerge={async (files, options) => {
          const result = await mergeImportMutation.mutateAsync({
            targetCorpusId: corpusId,
            files,
            options,
          })
          if (result.reactions?.total) setImportReport(result.reactions)
          return result
        }}
      />
    )
  }
  const bootLoading =
    bootstrapQuery.isLoading ||
    (bootstrapFallback && (corporaQuery.isLoading || workspaceQuery.isLoading)) ||
    !activeCorpusData ||
    !activeOverview
  if (bootLoading) {
    return (
      <AppSkeleton
        page={
          activeNav === 'Обзор' ? 'portrait' : LIST_NAVS.has(activeNav) ? 'list' : 'page'
        }
      />
    )
  }

  const messages = bootstrapAvailable
    ? (messagesQuery.data ?? [])
    : (workspaceQuery.data?.messages ?? [])
  const messagesLoading = needsMessagesFetch && messagesQuery.isPending
  const messagesError = needsMessagesFetch && messagesQuery.isError ? messagesQuery.error : null
  const wholeSnapshot =
    messages.length > 0 && messages.length === activeOverview.message_count ? messages : undefined
  // Results take the whole page until one of them is opened.
  const searchFills = searchActive && !activeSourceLink && !selectedRevisionId
  const scopedMicroscopeBlocked = Boolean(
    activeSourceLink?.invalidSpanReason ||
      (isScopedMicroscope && (microscopeQuery.isError || scopedSourceQuery.isError)),
  )
  const scopedMicroscopeLoading = Boolean(
    isScopedMicroscope &&
      !scopedMicroscopeBlocked &&
      (microscopeQuery.isLoading ||
        !microscopeQuery.data ||
        (activeSourceLink !== null &&
          !activeSourceLink.invalidSpanReason &&
          (scopedSourceQuery.isLoading || !scopedSourceQuery.data))),
  )
  const microscope: Microscope | null = scopedMicroscopeBlocked || scopedMicroscopeLoading
    ? null
    : microscopeQuery.data?.message
      ? microscopeQuery.data
      : isScopedMicroscope
        ? null
        : (workspaceQuery.data?.microscope ?? null)
  const corpus = activeCorpusData
  const selectedSearchHit = searchHits.find(
    (hit) =>
      hit.message_id === selectedMessageId &&
      (!selectedRevisionId || hit.revision_id === selectedRevisionId),
  )
  const hasHistoricalRevisionMismatch = Boolean(
    selectedRevisionId &&
      selectedSearchHit &&
      microscope &&
      microscope.message.id === selectedSearchHit.message_id &&
      microscope.revision_id !== selectedRevisionId,
  )

  const captureOriginIfChanged = (targetNav: string) => {
    if (activeNav && activeNav !== targetNav) {
      setOriginScope({
        corpusId: corpus.id,
        label: activeNav,
        href: `${window.location.pathname}${window.location.search}${window.location.hash}`,
      })
    }
  }

  const openScopedSourceLink = (link: SourceDeepLink, replace = false) => {
    if (!replace && activeNav !== 'Корпусы') {
      captureOriginIfChanged('Корпусы')
    }
    setActiveSourceLink(link)
    updateSelection(link.messageId, link.revisionId ?? '')
    setActiveNav('Корпусы')
    writeSourceDeepLinkToHistory(link, replace)
    stripInvestigationViewParamsInPlace(true)
  }

  const handleNavigatePlacement = (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => {
    const targetNav =
      viewType === 'participant'
        ? 'Участники'
        : viewType === 'pair'
          ? 'Отношения'
          : viewType === 'idea'
            ? 'Идеи и споры'
            : 'Обзор'
    captureOriginIfChanged(targetNav)
    setActiveSourceLink(null)
    setSearchActive(false)
    setFiltersOpen(false)
    if (navModeRef.current !== 'pilot') {
      setNavMode('pilot')
      writeSavedNavMode('pilot')
    }
    if (viewType === 'participant') {
      const nextSubject = subjectId ?? ''
      setSelectedPeopleSubjectId(nextSubject)
      setSelectedLens(lens)
      setActiveNav('Участники')
      writeInvestigationViewToHistory(
        {
          view: 'people',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          subject: nextSubject,
          lens,
        },
        false,
      )
    } else if (viewType === 'pair') {
      const nextPair = subjectId ?? ''
      setSelectedPairKey(nextPair)
      setSelectedPairTopic('')
      setSelectedLens(lens)
      setActiveNav('Отношения')
      writeInvestigationViewToHistory(
        {
          view: 'relationships',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          pair: nextPair,
          lens,
        },
        false,
      )
    } else if (viewType === 'idea') {
      const nextIdea = subjectId ?? ''
      setSelectedIdeaKey(nextIdea)
      setSelectedIdeaVersion(null)
      setSelectedLens(lens)
      setActiveNav('Идеи и споры')
      writeInvestigationViewToHistory(
        {
          view: 'ideas',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          idea: nextIdea,
          lens,
        },
        false,
      )
    } else {
      setSelectedLens(lens)
      setActiveNav('Обзор')
      writeInvestigationViewToHistory(
        { view: 'group', corpus: corpus.id, scopeSnapshot: validatedScopeSnapshotId, lens },
        false,
      )
    }
  }

  const handleSelectScopeSnapshot = (nextSnapId: string) => {
    const normalized = !nextSnapId || nextSnapId === activeSnapshotId ? '' : nextSnapId
    setSelectedScopeSnapshotId(normalized)
    if (!searchActive) {
      searchHitsRef.current = []
      searchPageCountRef.current = 0
      setCommittedSnapshotId('')
      setSearchResponse(null)
      setSearchHits([])
      setSearchPageCount(0)
      setActiveSearchRefId(null)
    }
    if (activeNav === 'Идеи и споры') {
      setSelectedIdeaKey('')
      setSelectedIdeaVersion(null)
      writeInvestigationViewToHistory(
        { view: 'ideas', corpus: corpus.id, scopeSnapshot: normalized, lens: selectedLens },
        false,
      )
    } else if (activeNav === 'Участники') {
      writeInvestigationViewToHistory(
        {
          view: 'people',
          corpus: corpus.id,
          scopeSnapshot: normalized,
          subject: selectedPeopleSubjectId,
          lens: selectedLens,
          plan: ownerPlanOpen,
        },
        false,
      )
    } else if (activeNav === 'Отношения') {
      writeInvestigationViewToHistory(
        {
          view: 'relationships',
          corpus: corpus.id,
          scopeSnapshot: normalized,
          pair: selectedPairKey,
          topic: selectedPairTopic,
          lens: selectedLens,
        },
        false,
      )
    } else if (activeNav === 'Обзор') {
      writeInvestigationViewToHistory(
        { view: 'group', corpus: corpus.id, scopeSnapshot: normalized, lens: selectedLens },
        false,
      )
    } else if (searchActive) {
      const liveQuery = queryDraftRef.current
      if (liveQuery.trim() || committedQuery.trim()) {
        void executeArchiveSearch({
          queryText: liveQuery || committedQuery,
          filterDraft: filters,
          pinnedSnapshotId: normalized || activeSnapshotId,
        })
      } else {
        setCommittedSnapshotId(normalized || activeSnapshotId)
      }
    } else if (activeNav === 'Корпусы' && !activeSourceLink) {
      writeInvestigationViewToHistory(
        { view: 'corpora', corpus: corpus.id, scopeSnapshot: normalized },
        false,
      )
    }
  }

  const handleReturnToOrigin = () => {
    if (!originScope || originScope.corpusId !== corpus.id) return
    const targetHref = originScope.href
    setOriginScope(null)
    window.history.pushState({ hetairaReturn: true }, '', targetHref)
    window.dispatchEvent(new PopStateEvent('popstate'))
  }

  const handleOpenSavedInvestigation = (investigation: SavedInvestigationRead) => {
    setOriginScope(null)
    setActiveSourceLink(null)
    setSearchActive(false)
    setFiltersOpen(false)
    setSelectedInvestigationId(investigation.id)
    setActiveNav('Исследования')
    writeInvestigationViewToHistory(
      { view: 'investigations', corpus: corpus.id, investigation: investigation.id },
      false,
    )
  }

  const openEvidence = (messageId: string) => {
    setOriginScope(null)
    setCommittedSnapshotId('')
    updateSelection(messageId, '')
    setActiveSourceLink(null)
    setActiveNav('Корпусы')
    writeInvestigationViewToHistory(
      { view: 'corpora', corpus: corpus.id, scopeSnapshot: validatedScopeSnapshotId },
      false,
    )
  }

  const handleSelectSearchHit = (hit: ArchiveSearchHit) => {
    const pinnedSnap = committedSnapshotId || searchResponse?.snapshot_id || activeSnapshotId
    updateSelection(hit.message_id, hit.revision_id)
    if (activeSearchRefId) {
      saveSearchSessionRecord({
        refId: activeSearchRefId,
        corpusId: corpus.id,
        snapshotId: pinnedSnap,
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
    if (pinnedSnap) {
      const firstSpan = hit.match_spans[0]
      openScopedSourceLink(
        {
          corpusId: corpus.id,
          snapshotId: pinnedSnap,
          messageId: hit.message_id,
          revisionId: hit.revision_id,
          ...(firstSpan
            ? {
                startCodepoint: firstSpan.start_codepoint,
                endCodepoint: firstSpan.end_codepoint,
                spanHash: firstSpan.exact_text_hash,
              }
            : {}),
        },
        true,
      )
    }
  }

  const handleSelectSourceTurn = (turn: ScopedSourceTurn) => {
    if (!activeSourceLink) return
    openScopedSourceLink(
      {
        corpusId: activeSourceLink.corpusId,
        snapshotId: activeSourceLink.snapshotId,
        messageId: turn.message_id,
        revisionId: turn.revision_id,
      },
      false,
    )
  }

  const handleToggleNavMode = () => {
    setOriginScope(null)
    const nextMode: NavigationMode = navMode === 'pilot' ? 'legacy' : 'pilot'
    setNavMode(nextMode)
    writeSavedNavMode(nextMode)
    if (nextMode === 'legacy' && PILOT_ONLY_NAVS.has(activeNav)) {
      setActiveNav('Корпусы')
      writeInvestigationViewToHistory(
        { view: 'corpora', corpus: corpus.id, scopeSnapshot: validatedScopeSnapshotId },
        true,
      )
    } else if (
      nextMode === 'pilot' &&
      activeNav === 'Корпусы' &&
      !searchActive &&
      !activeSourceLink
    ) {
      setActiveNav('Обзор')
      writeInvestigationViewToHistory(
        {
          view: 'group',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          lens: selectedLens,
        },
        true,
      )
    }
  }

  const openCorporaAddress = () => {
    writeInvestigationViewToHistory(
      { view: 'corpora', corpus: corpus.id, scopeSnapshot: validatedScopeSnapshotId },
      false,
    )
  }

  const handleNavChange = (nextNav: string) => {
    setOriginScope(null)
    setActiveNav(nextNav)
    if (nextNav === 'Обзор') {
      setOverviewPage('community')
      setHowWeSpeakRequest(0)
    }
    if (nextNav !== 'Корпусы') {
      setSearchActive(false)
      setFiltersOpen(false)
    }
    if (nextNav === 'Участники') {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        {
          view: 'people',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          subject: selectedPeopleSubjectId,
          lens: selectedLens,
          plan: ownerPlanOpen,
        },
        false,
      )
    } else if (nextNav === 'Отношения') {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        {
          view: 'relationships',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          pair: selectedPairKey,
          topic: selectedPairTopic,
          lens: selectedLens,
        },
        false,
      )
    } else if (nextNav === 'Идеи и споры') {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        {
          view: 'ideas',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          idea: selectedIdeaKey,
          version: selectedIdeaVersion,
          lens: selectedLens,
        },
        false,
      )
    } else if (nextNav === 'Исследования') {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        {
          view: 'investigations',
          corpus: corpus.id,
          investigation: selectedInvestigationId,
        },
        false,
      )
    } else if (nextNav === 'Обзор') {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        {
          view: 'group',
          corpus: corpus.id,
          scopeSnapshot: validatedScopeSnapshotId,
          lens: selectedLens,
        },
        false,
      )
    } else if (nextNav === 'Методы и проверка' || methodKeyOf(nextNav)) {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        { view: 'methods', corpus: corpus.id, method: methodKeyOf(nextNav) },
        false,
      )
    } else if (nextNav === 'Как читать') {
      setActiveSourceLink(null)
      writeInvestigationViewToHistory(
        { view: 'guide', corpus: corpus.id, chapter: guideChapter },
        false,
      )
    } else if (activeNav !== 'Корпусы') {
      // Pressed again inside «Корпусы», it keeps the search or the source that is open there.
      openCorporaAddress()
    }
  }

  const openSearchForEvidence = () => {
    setComposerOpen(false)
    setThreadComposerOpen(false)
    setActiveNav('Корпусы')
    if (activeNav !== 'Корпусы') openCorporaAddress()
    setSearchActive(true)
    setSearchByMeaning(false)
    // The closed window first returns focus to the button that opened it.
    requestAnimationFrame(() => document.getElementById('archive-search-input')?.focus())
  }

  const shell = (
    <div className="app-shell">
      <Sidebar
        active={activeNav}
        navMode={navMode}
        theme={theme}
        onToggleTheme={toggleTheme}
        onToggleNavMode={handleToggleNavMode}
        onChange={handleNavChange}
        onPrefetchNav={handlePrefetchNav}
        onCancelPrefetch={cancelPrefetchNav}
        corpusId={corpus.id}
        snapshotId={effectiveScopeSnapshotId}
      />
      <div className="app-main" ref={pageScroll.boxRef} onScroll={pageScroll.onScroll}>
        <Topbar
          onHome={isMobile ? () => handleNavChange(navMode === 'legacy' ? 'Корпусы' : 'Обзор') : undefined}
          corpora={resolvedCorpora ?? [corpus]}
          corpusId={corpus.id}
          query={query}
          querySyncKey={querySyncKey}
          onCorpusChange={changeCorpus}
          onQueryChange={(next) => {
            queryDraftRef.current = next
          }}
          onSearchSubmit={(submitted) => {
            const nextQuery = submitted ?? queryDraftRef.current
            syncQuery(nextQuery)
            void executeArchiveSearch({
              queryText: nextQuery,
              filterDraft: filters,
              pinnedSnapshotId: scopeBarSnapshotId || activeSnapshotId,
            })
          }}
          onSearchClear={() => {
            resetSearchState(true)
          }}
          loadPreview={(text, signal) =>
            searchArchive(
              corpus.id,
              {
                query: text,
                mode: filters.mode,
                limit: PREVIEW_LIMIT,
                participant_id: filters.participantId || null,
                conversation_id: filters.conversationId || null,
                date_from: dateInputToUtcIso(filters.dateFrom),
                date_to_exclusive: dateInputToUtcIso(filters.dateToExclusive),
                snapshot_id: scopeBarSnapshotId || activeSnapshotId || null,
                preview: true,
              },
              signal,
            )
          }
          previewScope={JSON.stringify([
            corpus.id,
            scopeBarSnapshotId || activeSnapshotId,
            filters,
          ])}
          onOpenPreviewHit={(hit, response) =>
            openScopedSourceLink({
              corpusId: corpus.id,
              snapshotId: response.snapshot_id ?? activeSnapshotId,
              messageId: hit.message_id,
              revisionId: hit.revision_id,
            })
          }
          filtersOpen={filtersOpen}
          activeFilterCount={countActiveFilters(filters)}
          onToggleFilters={() => {
            if (!filtersOpen && activeNav !== 'Корпусы') openCorporaAddress()
            setFiltersOpen((open) => {
              const next = !open
              if (next) {
                setActiveNav('Корпусы')
                setSearchActive(true)
                setSearchByMeaning(false)
              }
              return next
            })
          }}
          searching={searchLoading}
          onImport={() => setImportOpen(true)}
          onRenameCorpus={async (id, name) => {
            await renameCorpus(id, name)
            await Promise.all([
              queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
              queryClient.invalidateQueries({ queryKey: ['workspace'] }),
              queryClient.invalidateQueries({ queryKey: ['corpora'] }),
              queryClient.invalidateQueries({ queryKey: ['observatory', id] }),
            ])
          }}
          onDeleteCorpus={async (id, confirm) => {
            await deleteCorpus(id, confirm)
            removeDeletedCorpusQueries(queryClient, id)
            void evictFactsPackForCorpus(id)
            const fallback = (resolvedCorpora ?? []).find((c) => c.id !== id)
            setRequestedCorpusId(fallback?.id ?? '')
            await Promise.all([
              queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
              queryClient.invalidateQueries({ queryKey: ['workspace'] }),
              queryClient.invalidateQueries({ queryKey: ['corpora'] }),
            ])
          }}
          snapshots={corpusSnapshots}
          activeWorkspaceSnapshotId={activeSnapshotId}
          activeWorkspaceManifestHash={activeOverview.snapshot_manifest_hash}
          effectiveSnapshotId={scopeBarSnapshotId}
          snapshotEditable={
            isSnapshotSwitchableInvestigationNav ||
            (activeNav === 'Корпусы' && searchActive)
          }
          invalidSnapshotId={
            isSnapshotSwitchableInvestigationNav && isInvalidScopeSnapshot
              ? selectedScopeSnapshotId
              : null
          }
          onSelectSnapshot={handleSelectScopeSnapshot}
          messages={wholeSnapshot}
        />
        <div className="scope-strip-stack">
          {!corpus.is_validated_language ? (
            <div className="english-warning">
              UNVALIDATED ENGLISH DEMO · результаты исключены из научных выводов и
              продвижения моделей
            </div>
          ) : null}
          {(isSnapshotSwitchableInvestigationNav && isInvalidScopeSnapshot) ||
          (scopeBarSnapshotId &&
            activeSnapshotId &&
            scopeBarSnapshotId !== activeSnapshotId) ||
          (!searchActive &&
            !activeSourceLink &&
            selectedLens &&
            isSnapshotSwitchableInvestigationNav) ||
          (originScope && originScope.corpusId === corpus.id) ? (
            <ScopeBar
              corpusName={corpus.name}
              snapshots={corpusSnapshots}
              activeWorkspaceSnapshotId={activeSnapshotId}
              activeWorkspaceManifestHash={activeOverview.snapshot_manifest_hash}
              effectiveSnapshotId={scopeBarSnapshotId}
              snapshotEditable={
                isSnapshotSwitchableInvestigationNav ||
                (activeNav === 'Корпусы' && searchActive)
              }
              hideSnapshotSelect={true}
              invalidSnapshotId={
                isSnapshotSwitchableInvestigationNav && isInvalidScopeSnapshot
                  ? selectedScopeSnapshotId
                  : null
              }
              onSelectSnapshot={handleSelectScopeSnapshot}
              activeNav={activeNav}
              subjectLabel={
                activeNav === 'Участники' && selectedPeopleSubjectId
                  ? `Участник ${selectedPeopleSubjectId.slice(0, 8)}`
                  : activeNav === 'Отношения' && selectedPairKey
                    ? `Пара ${selectedPairKey.split(':').map((s) => s.slice(0, 6)).join(' ↔ ')}`
                    : activeNav === 'Идеи и споры' && selectedIdeaKey
                      ? `Ветка: ${selectedIdeaKey}`
                      : activeNav === 'Корпусы' && activeSourceLink
                        ? `Точный источник (${activeSourceLink.snapshotId.slice(0, 8)})`
                        : null
              }
              lens={
                !searchActive &&
                !activeSourceLink &&
                (activeNav === 'Обзор' ||
                  activeNav === 'Участники' ||
                  activeNav === 'Отношения' ||
                  activeNav === 'Идеи и споры')
                  ? selectedLens
                  : ''
              }
              onClearLens={
                !searchActive &&
                !activeSourceLink &&
                selectedLens &&
                (activeNav === 'Обзор' ||
                  activeNav === 'Участники' ||
                  activeNav === 'Отношения' ||
                  activeNav === 'Идеи и споры')
                  ? () => {
                      setSelectedLens('')
                      if (activeNav === 'Обзор') {
                        writeInvestigationViewToHistory(
                          { view: 'group', corpus: corpus.id, scopeSnapshot: validatedScopeSnapshotId },
                          true,
                        )
                      } else if (activeNav === 'Участники') {
                        writeInvestigationViewToHistory(
                          {
                            view: 'people',
                            corpus: corpus.id,
                            scopeSnapshot: validatedScopeSnapshotId,
                            subject: selectedPeopleSubjectId,
                          },
                          true,
                        )
                      } else if (activeNav === 'Отношения') {
                        writeInvestigationViewToHistory(
                          {
                            view: 'relationships',
                            corpus: corpus.id,
                            scopeSnapshot: validatedScopeSnapshotId,
                            pair: selectedPairKey,
                            topic: selectedPairTopic,
                          },
                          true,
                        )
                      } else if (activeNav === 'Идеи и споры') {
                        writeInvestigationViewToHistory(
                          {
                            view: 'ideas',
                            corpus: corpus.id,
                            scopeSnapshot: validatedScopeSnapshotId,
                            idea: selectedIdeaKey,
                            version: selectedIdeaVersion,
                          },
                          true,
                        )
                      }
                    }
                  : undefined
              }
              onJumpHome={
                navMode === 'pilot' && activeNav !== 'Обзор'
                  ? () => {
                      setOriginScope(null)
                      setActiveSourceLink(null)
                      setSearchActive(false)
                      setFiltersOpen(false)
                      setActiveNav('Обзор')
                      writeInvestigationViewToHistory(
                        {
                          view: 'group',
                          corpus: corpus.id,
                          scopeSnapshot: validatedScopeSnapshotId,
                          lens: selectedLens,
                        },
                        false,
                      )
                    }
                  : undefined
              }
              originNotice={
                originScope && originScope.corpusId === corpus.id
                  ? { label: originScope.label, onReturn: handleReturnToOrigin }
                  : null
              }
              basketCount={corpusBasketItems.length}
              hideBasketActions={true}
              onOpenComposer={openComposer}
              onOpenThreadComposer={openThreadComposer}
            />
          ) : null}
          <RecalculationBanner corpusId={corpus.id} snapshotId={effectiveScopeSnapshotId} />
        </div>
        {(activeNav === 'Обзор' ||
          activeNav === 'Участники' ||
          activeNav === 'Отношения' ||
          activeNav === 'Идеи и споры') &&
        scopeSnapshotPendingValidation ? (
          <div className="overview-with-findings" role="status">
            <p className="muted-note">Проверяем выбранный снимок корпуса…</p>
          </div>
        ) : (activeNav === 'Обзор' ||
            activeNav === 'Участники' ||
            activeNav === 'Отношения' ||
            activeNav === 'Идеи и споры') &&
          isInvalidScopeSnapshot ? (
          <div className="overview-with-findings">
            <div className="search-banner error" role="alert">
              <p>
                Выбранный снимок <code>{selectedScopeSnapshotId}</code> не найден в корпусе «
                {corpus.name}». Автоматический переход к более новому снимку запрещён, чтобы не
                подменять историческую область анализа.
              </p>
              <button
                type="button"
                className="primary-btn"
                onClick={() => handleSelectScopeSnapshot('')}
              >
                Перейти к текущему снимку
              </button>
            </div>
          </div>
        ) : activeNav === 'Обзор' ? (
          <main className="overview-with-findings">
            <GroupPortraitPanel
              corpusId={corpus.id}
              snapshotId={effectiveScopeSnapshotId || undefined}
              lens={selectedLens}
              onLensChange={(nextLens) => {
                setSelectedLens(nextLens)
                writeInvestigationViewToHistory(
                  {
                    view: 'group',
                    corpus: corpus.id,
                    scopeSnapshot: validatedScopeSnapshotId,
                    lens: nextLens,
                  },
                  true,
                )
              }}
              onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
              onNavigatePlacement={handleNavigatePlacement}
              onPinEvidence={handlePinEvidence}
              onOpenGuide={handleOpenGuide}
              messages={messages}
              messagesSnapshotId={activeOverview.snapshot_id}
              onOpenTimeline={() => handleNavChange('Корпусы')}
              onOpenMessage={openEvidence}
              renderFindings={(layout, prefetchedClaims, waitForPortrait) => (
                <GroupLiveFindingsStrip
                  corpusId={corpus.id}
                  lens={selectedLens}
                  layout={layout}
                  prefetchedClaims={prefetchedClaims}
                  preferPrefetched={Boolean(waitForPortrait)}
                  onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
                  onNavigatePlacement={handleNavigatePlacement}
                  onOpenSavedInvestigation={handleOpenSavedInvestigation}
                  basketItems={evidenceBasket}
                  onRemoveBasketItems={handleRemoveBasketItems}
                />
              )}
            />
            <ObservatoryOverview
              corpusId={corpus.id}
              snapshotId={effectiveScopeSnapshotId || undefined}
              onOpenEvidence={openEvidence}
              onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
              onOpenGuide={handleOpenGuide}
              page={overviewPage}
              onPageChange={(next) => {
                setOverviewPage(next)
                if (next !== 'how-we-speak') setHowWeSpeakRequest(0)
              }}
              howWeSpeakRequest={howWeSpeakRequest}
            />
          </main>
        ) : activeNav === 'Участники' ? (
          <PeopleInvestigationsView
            corpusId={corpus.id}
            snapshotId={effectiveScopeSnapshotId || undefined}
            selectedSubjectId={selectedPeopleSubjectId}
            lens={selectedLens}
            corpora={resolvedCorpora ?? [corpus]}
            planOpen={ownerPlanOpen}
            suggestedOwnerId={ownerPlanSuggestedId || undefined}
            onPlanOpenChange={(open, suggestedId) => {
              setOwnerPlanOpen(open)
              setOwnerPlanSuggestedId(suggestedId ?? '')
              writeInvestigationViewToHistory(
                {
                  view: 'people',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  subject: selectedPeopleSubjectId,
                  lens: selectedLens,
                  plan: open,
                },
                true,
              )
            }}
            onSelectSubject={(subjectId) => {
              setSelectedPeopleSubjectId(subjectId)
              setOwnerPlanOpen(false)
              writeInvestigationViewToHistory(
                {
                  view: 'people',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  subject: subjectId,
                  lens: selectedLens,
                },
                true,
              )
            }}
            onLensChange={(nextLens) => {
              setSelectedLens(nextLens)
              writeInvestigationViewToHistory(
                {
                  view: 'people',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  subject: selectedPeopleSubjectId,
                  lens: selectedLens,
                  plan: ownerPlanOpen,
                },
                true,
              )
            }}
            onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
            onNavigatePlacement={handleNavigatePlacement}
            onOpenSavedInvestigation={handleOpenSavedInvestigation}
            onPinEvidence={handlePinEvidence}
            basketItems={evidenceBasket}
            onRemoveBasketItems={handleRemoveBasketItems}
            messages={messages}
          />
        ) : activeNav === 'Отношения' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`} list>
          <LazyRelationshipAtlasView
            corpusId={corpus.id}
            snapshotId={effectiveScopeSnapshotId || undefined}
            selectedPairKey={selectedPairKey}
            topicThreadKey={selectedPairTopic}
            lens={selectedLens}
            hasWorkspaceMessages={activeOverview.message_count > 0}
            onSelectPair={(pairKey) => {
              setSelectedPairKey(pairKey)
              setSelectedPairTopic('')
              writeInvestigationViewToHistory(
                {
                  view: 'relationships',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  pair: pairKey,
                  lens: selectedLens,
                },
                false,
              )
            }}
            onTopicChange={(nextTopic, activePair) => {
              const pairForUrl = activePair || selectedPairKey
              if (activePair && activePair !== selectedPairKey) setSelectedPairKey(activePair)
              setSelectedPairTopic(nextTopic)
              writeInvestigationViewToHistory(
                {
                  view: 'relationships',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  pair: pairForUrl,
                  topic: nextTopic,
                  lens: selectedLens,
                },
                true,
              )
            }}
            onLensChange={(nextLens, activePair) => {
              const pairForUrl = activePair || selectedPairKey
              if (activePair && activePair !== selectedPairKey) setSelectedPairKey(activePair)
              setSelectedLens(nextLens)
              writeInvestigationViewToHistory(
                {
                  view: 'relationships',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  pair: pairForUrl,
                  topic: selectedPairTopic,
                  lens: nextLens,
                },
                true,
              )
            }}
            onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
            onNavigatePlacement={handleNavigatePlacement}
            onOpenSavedInvestigation={handleOpenSavedInvestigation}
            onPinEvidence={handlePinEvidence}
            basketItems={evidenceBasket}
            onRemoveBasketItems={handleRemoveBasketItems}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Идеи и споры' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`} list>
          <LazyIdeaHistoryView
            corpusId={corpus.id}
            snapshotId={effectiveScopeSnapshotId || undefined}
            activeWorkspaceSnapshotId={activeSnapshotId || undefined}
            onResetToActiveSnapshot={() => handleSelectScopeSnapshot('')}
            hideLocalHistoricalBanner={true}
            selectedIdeaKey={selectedIdeaKey}
            selectedVersion={selectedIdeaVersion}
            lens={selectedLens}
            onSelectIdea={(threadKey, nextVersion = null) => {
              setSelectedIdeaKey(threadKey)
              setSelectedIdeaVersion(nextVersion ?? null)
              writeInvestigationViewToHistory(
                {
                  view: 'ideas',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  idea: threadKey,
                  version: nextVersion ?? null,
                  lens: selectedLens,
                },
                false,
              )
            }}
            onLensChange={(nextLens, activeIdea) => {
              const ideaForUrl = activeIdea || selectedIdeaKey
              if (activeIdea && activeIdea !== selectedIdeaKey) setSelectedIdeaKey(activeIdea)
              setSelectedLens(nextLens)
              writeInvestigationViewToHistory(
                {
                  view: 'ideas',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  idea: ideaForUrl,
                  version: selectedIdeaVersion,
                  lens: nextLens,
                },
                true,
              )
            }}
            onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
            onNavigatePlacement={handleNavigatePlacement}
            onOpenSavedInvestigation={handleOpenSavedInvestigation}
            basketCount={corpusBasketItems.length}
            onOpenThreadComposer={openThreadComposer}
            basketItems={evidenceBasket}
            onRemoveBasketItems={handleRemoveBasketItems}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Исследования' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`} list>
          <LazySavedInvestigationsView
            corpusId={corpus.id}
            selectedInvestigationId={selectedInvestigationId}
            onSelectInvestigation={(invId) => {
              setSelectedInvestigationId(invId)
              writeInvestigationViewToHistory(
                { view: 'investigations', corpus: corpus.id, investigation: invId },
                true,
              )
            }}
            onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
            onNavigatePlacement={handleNavigatePlacement}
            basketCount={corpusBasketItems.length}
            onOpenComposer={openComposer}
            messages={wholeSnapshot}
            messagesSnapshotId={activeOverview.snapshot_id}
            onOpenGuide={handleOpenGuide}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Методы и проверка' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyMethodsHubView
            corpusId={corpus.id}
            snapshotId={effectiveScopeSnapshotId || undefined}
            onOpenMethod={handleNavChange}
            onOpenGuide={() => handleOpenGuide('signs')}
            onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Как читать' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyHowToReadView
            chapter={guideChapter}
            onSelectChapter={(nextChapter) => {
              setGuideChapter(nextChapter)
              writeInvestigationViewToHistory(
                { view: 'guide', corpus: corpus.id, chapter: nextChapter },
                true,
              )
            }}
            onNavigate={handleNavChange}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Разметка' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyAnnotationWorkbench
            corpusId={corpus.id}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Граф диалога' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyConversationGraphWorkbench
            corpusId={corpus.id}
            onOpenEvidence={openEvidence}
            onOpenSourceAnchor={(link) => openScopedSourceLink(link, false)}
          />
          </LazyViewBoundary>
        ) : activeNav === 'Лингвистика' ? (
          messagesError ? (
            <main className="overview-with-findings">
              <div className="search-banner error" role="alert">
                Не удалось загрузить сообщения для лингвистического разбора:{' '}
                {messagesError instanceof Error ? messagesError.message : String(messagesError)}{' '}
                <button
                  type="button"
                  className="ov-link"
                  onClick={() => void messagesQuery.refetch()}
                >
                  Повторить
                </button>
              </div>
            </main>
          ) : messagesLoading ? (
            <SkeletonPage label="Загружаем сообщения для лингвистического разбора…" />
          ) : (
            <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
            <LazyLinguisticWorkbench
              corpusId={corpus.id}
              messages={messages}
              initialMessageId={effectiveMessageId}
              onOpenEvidence={openEvidence}
            />
            </LazyViewBoundary>
          )
        ) : activeNav === 'Аргументы' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyReasoningGraphWorkbench corpusId={corpus.id} />
          </LazyViewBoundary>
        ) : activeNav === 'Идентичность' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazySemanticIdentityWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
          </LazyViewBoundary>
        ) : activeNav === 'Позиции' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyStanceTrajectoryWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
          </LazyViewBoundary>
        ) : activeNav === 'Исходы' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyOutcomeWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
          </LazyViewBoundary>
        ) : activeNav === 'Потоки знаний' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyKnowledgeFlowWorkbench corpusId={corpus.id} onOpenEvidence={openEvidence} />
          </LazyViewBoundary>
        ) : activeNav === 'Динамика' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyInteractionDynamicsWorkbench corpusId={corpus.id} />
          </LazyViewBoundary>
        ) : activeNav === 'Состояния' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazySemanticStateWorkbench corpusId={corpus.id} />
          </LazyViewBoundary>
        ) : activeNav === 'Сети' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyNetworkSequenceWorkbench corpusId={corpus.id} />
          </LazyViewBoundary>
        ) : activeNav === 'Статистика' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyStatisticalSynthesisWorkbench corpusId={corpus.id} />
          </LazyViewBoundary>
        ) : activeNav === 'Надёжность' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyRecoveryLabWorkbench corpusId={corpus.id} />
          </LazyViewBoundary>
        ) : activeNav === 'Возможности' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyCapabilitiesWorkbench />
          </LazyViewBoundary>
        ) : activeNav === 'Эксперименты' ? (
          <LazyViewBoundary resetKey={`${corpus.id}:${activeNav}`}>
          <LazyExperimentalDynamicsWorkbench
            corpusId={corpus.id}
            onOpenHowWeSpeak={() => {
              setOverviewPage('how-we-speak')
              setHowWeSpeakRequest((count) => count + 1)
              setOriginScope(null)
              setActiveNav('Обзор')
              setActiveSourceLink(null)
              writeInvestigationViewToHistory(
                {
                  view: 'group',
                  corpus: corpus.id,
                  scopeSnapshot: validatedScopeSnapshotId,
                  lens: selectedLens,
                },
                false,
              )
            }}
          />
          </LazyViewBoundary>
        ) : (
          <main className="cs-page" data-part={corpusPart}>
            {searchFills ? null : (
              <ExcludedPeoplePanel
                corpora={resolvedCorpora ?? []}
                onDeletedCorpus={(id) => {
                  removeDeletedCorpusQueries(queryClient, id)
                  void evictFactsPackForCorpus(id)
                }}
              />
            )}
            {searchFills ? null : (
              <div className="cs-parts" role="group" aria-label="Части экрана">
                {(
                  [
                    ['list', searchActive ? 'Результаты' : 'Лента'],
                    [
                      'main',
                      activeSourceLink
                        ? 'Источник'
                        : `Разбор${microscope ? ` № ${microscope.message.external_id}` : ''}`,
                    ],
                    ['side', activeSourceLink ? 'Разбор' : 'Цепочка'],
                  ] as const
                ).map(([part, label]) => (
                  <button
                    key={part}
                    type="button"
                    aria-pressed={corpusPart === part}
                    onClick={() => setCorpusPart(part)}
                  >
                    {label}
                  </button>
                ))}
              </div>
            )}
            <div className={searchFills ? 'cs-cols fills' : 'cs-cols'}>
              {searchActive ? (
                <ArchiveSearchPanel
                  key={corpus.id}
                  corpusId={corpus.id}
                  snapshotId={searchSnapshotId}
                  activeWorkspaceSnapshotId={activeSnapshotId}
                  facets={facetsQuery.data}
                  facetsLoading={facetsQuery.isLoading}
                  messages={wholeSnapshot}
                  committedQuery={committedQuery}
                  filtersOpen={filtersOpen}
                  filters={filters}
                  onFiltersChange={setFilters}
                  onModeChange={(mode) => {
                    setFilters({ ...filters, mode })
                    if (committedQuery.trim() && searchResponse) {
                      // Repeat the shown search; text and filters not applied yet stay drafts.
                      void executeArchiveSearch({
                        queryText: committedQuery,
                        filterDraft: { ...committedFilters, mode },
                        pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                      })
                    }
                  }}
                  onClearQuery={() => {
                    syncQuery('')
                    void executeArchiveSearch({
                      queryText: '',
                      filterDraft: committedFilters,
                      pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                    })
                    document.getElementById('archive-search-input')?.focus()
                  }}
                  startByMeaning={searchByMeaning}
                  onShowAllResults={
                    searchFills
                      ? undefined
                      : () => {
                          setActiveSourceLink(null)
                          writeSourceDeepLinkToHistory(null, true)
                          updateSelection('', '')
                        }
                  }
                  onApplyFilters={() => {
                    // Stay pinned to the resolved search snapshot matching the displayed facets.
                    void executeArchiveSearch({
                      queryText: queryDraftRef.current,
                      filterDraft: filters,
                      pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                    })
                  }}
                  onResetFilters={() => {
                    setFilters(DEFAULT_ARCHIVE_SEARCH_FILTERS)
                    if (queryDraftRef.current.trim()) {
                      void executeArchiveSearch({
                        queryText: queryDraftRef.current,
                        filterDraft: DEFAULT_ARCHIVE_SEARCH_FILTERS,
                        pinnedSnapshotId: searchSnapshotId || activeSnapshotId,
                      })
                    }
                  }}
                  onSwitchToLatestSnapshot={() => {
                    // Only update committedSnapshotId after executeArchiveSearch succeeds & is available.
                    void executeArchiveSearch({
                      queryText: queryDraftRef.current || committedQuery,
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
                      queryText: queryDraftRef.current || committedQuery,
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
                  onPinEvidence={handlePinEvidence}
                  onCloseSearch={() => {
                    searchAbortRef.current?.abort()
                    searchAbortRef.current = null
                    searchRequestSeqRef.current += 1
                    searchHitsRef.current = []
                    searchPageCountRef.current = 0
                    setSearchLoading(false)
                    setSearchLoadingMore(false)
                    setSearchActive(false)
                    setSearchByMeaning(false)
                    setCorpusPart('list')
                    setFiltersOpen(false)
                    setCommittedSnapshotId('')
                    setSearchResponse(null)
                    setSearchHits([])
                    setSearchPageCount(0)
                    setActiveSearchRefId(null)
                  }}
                />
              ) : (
                <MessageTimeline
                  messages={messages}
                  selectedId={effectiveMessageId}
                  totalMessageCount={activeOverview.message_count}
                  loading={messagesLoading}
                  error={messagesError}
                  onRetry={() => void messagesQuery.refetch()}
                  onSearchByMeaning={() => {
                    setActiveSourceLink(null)
                    writeSourceDeepLinkToHistory(null, true)
                    updateSelection('', '')
                    setSearchByMeaning(true)
                    setSearchActive(true)
                  }}
                  onSelect={(id) => {
                    setCorpusPart('main')
                    setActiveSourceLink(null)
                    setCommittedSnapshotId('')
                    setSelectedScopeSnapshotId('')
                    writeSourceDeepLinkToHistory(null, true)
                    updateSelection(id, '')
                  }}
                />
              )}
              {searchFills ? null : (
                <div className="cs-rest">
                  {activeSourceLink ? (
                    <SourceContextReader
                      source={
                        scopedSourceQuery.data && 'anchor' in scopedSourceQuery.data
                          ? scopedSourceQuery.data
                          : undefined
                      }
                      loading={scopedSourceQuery.isLoading}
                      error={scopedSourceQuery.error instanceof Error ? scopedSourceQuery.error : null}
                      activeLink={activeSourceLink}
                      onSelectTurn={handleSelectSourceTurn}
                      onPinEvidence={handlePinEvidence}
                      onClose={() => {
                        const sourceValid =
                          !scopedSourceQuery.isError && !activeSourceLink.invalidSpanReason
                        const backedByLoadedSearchHit = Boolean(
                          searchActive &&
                            searchResponse &&
                            sourceValid &&
                            activeSourceLink.revisionId &&
                            selectedRevisionId &&
                            activeSourceLink.snapshotId === searchResponse.snapshot_id &&
                            searchHits.some(
                              (hit) =>
                                hit.message_id === activeSourceLink.messageId &&
                                hit.revision_id === activeSourceLink.revisionId,
                            ),
                        )
                        const backedByTimelineMessage = Boolean(
                          !searchActive &&
                            sourceValid &&
                            activeSnapshotId &&
                            activeSourceLink.snapshotId === activeSnapshotId &&
                            messages.some((msg) => msg.id === activeSourceLink.messageId),
                        )
                        setActiveSourceLink(null)
                        setCorpusPart('list')
                        writeSourceDeepLinkToHistory(null, false)
                        if (backedByLoadedSearchHit) {
                          return
                        }
                        if (backedByTimelineMessage) {
                          setCommittedSnapshotId('')
                          updateSelection(activeSourceLink.messageId, '')
                          return
                        }
                        // Clear selection and abandoned deep-link snapshot so closing failed,
                        // invalid-span, or historical/unbacked links never sticks errors or
                        // silently falls forward to latest S2 microscope.
                        setCommittedSnapshotId(searchResponse?.snapshot_id ?? '')
                        updateSelection('', '')
                      }}
                      returnLabel={searchActive ? 'Свернуть контекст' : 'Закрыть контекст'}
                    />
                  ) : null}
                  <div className="cs-group">
                    {microscopeQuery.error instanceof Error ? (
                      <div className="search-banner error" role="alert">
                        {microscopeQuery.error.message}
                      </div>
                    ) : null}
                    {hasHistoricalRevisionMismatch && selectedSearchHit && microscope ? (
                      <div className="search-banner partial" role="alert">
                        <strong>Историческая ревизия отличается от последнего разбора:</strong>{' '}
                        выбранный результат закреплён за ревизией{' '}
                        <code>{selectedRevisionId.slice(0, 8)}</code> («{selectedSearchHit.text}»), а
                        разбор показывает более новую ревизию{' '}
                        <code>{microscope.revision_id.slice(0, 8)}</code>.
                      </div>
                    ) : null}
                    {scopedMicroscopeLoading ? (
                      <div className="search-banner info" role="status">
                        Загружаем разбор закреплённого снимка…
                      </div>
                    ) : microscope ? (
                      <AnalysisMicroscope
                        microscope={microscope}
                        onShowContext={
                          activeSourceLink
                            ? undefined
                            : () => {
                                if (!effectiveMessageId || !activeSnapshotId) return
                                openScopedSourceLink(
                                  {
                                    corpusId: corpus.id,
                                    snapshotId: scopedMicroscopeSnapshotId || activeSnapshotId,
                                    messageId: effectiveMessageId,
                                    revisionId:
                                      selectedRevisionId ||
                                      (microscope.message.id === effectiveMessageId
                                        ? microscope.revision_id
                                        : undefined),
                                  },
                                  false,
                                )
                              }
                        }
                        onAnalyze={
                          !isScopedMicroscope && activeSnapshotId
                            ? () =>
                                analyzeMutation.mutate({
                                  corpusId: corpus.id,
                                  snapshotId: activeSnapshotId,
                                })
                            : undefined
                        }
                        analyzing={analyzeMutation.isPending}
                        analyzeError={analyzeMutation.error}
                      />
                    ) : messagesLoading || microscopeQuery.isLoading ? (
                      <div className="cs-wait">
                        <SkeletonDetail />
                      </div>
                    ) : null}
                  </div>
                  {microscope ? (
                    <EvidenceChain
                      microscope={microscope}
                      onOpenGuide={() => handleOpenGuide('chain')}
                    />
                  ) : null}
                </div>
              )}
            </div>
          </main>
        )}
        <EvidenceBasketTray
          items={corpusBasketItems}
          onOpenComposer={openComposer}
          onOpenThreadComposer={openThreadComposer}
        />
        <RunStrip
          run={activeRun}
          messageCount={activeOverview.message_count}
          manifestHash={activeOverview.snapshot_manifest_hash}
        />
      </div>
      {isMobile ? (
        <MobileNavigation
          active={activeNav}
          navMode={navMode}
          theme={theme}
          onNavigate={handleNavChange}
          onToggleTheme={toggleTheme}
          onToggleNavMode={handleToggleNavMode}
        />
      ) : null}
      {importReport ? (
        <ImportReportDialog reactions={importReport} onClose={() => setImportReport(null)} />
      ) : null}
      <ImportDialog
        key={`import-${corpus.id}`}
        open={importOpen}
        corpusId={corpus.id}
        onClose={() => {
          if (activeCorpusRef.current !== corpus.id) return
          setImportOpen(false)
        }}
        onSubmit={async (platform, file) => {
          await importMutation.mutateAsync({ targetCorpusId: corpus.id, platform, file })
        }}
        onSubmitMerge={async (files, options) =>
          mergeImportMutation.mutateAsync({ targetCorpusId: corpus.id, files, options })
        }
      />
      {composerOpen || composerMountedForCorpus === corpus.id ? (
        <InvestigationComposerModal
          key={`investigation-${corpus.id}`}
          open={composerOpen}
          corpusId={corpus.id}
          activeSnapshotId={activeSnapshotId}
          participants={
            (facetsQuery.data?.participants ?? []).map((p) => ({
              id: p.id,
              display_name: p.display_name,
            }))
          }
          items={evidenceBasket}
          onUpdateItem={handleUpdateBasketItem}
          onRemoveItem={handleRemoveBasketItem}
          onClearBasket={() => {
            if (activeCorpusRef.current !== corpus.id) return
            setEvidenceBasket([])
          }}
          onClose={() => {
            if (activeCorpusRef.current !== corpus.id) return
            setComposerOpen(false)
          }}
          messages={wholeSnapshot}
          onFindEvidence={openSearchForEvidence}
          onCreatedInvestigation={(saved, targetView, subjectId, createdLens) => {
            if (activeCorpusRef.current !== corpus.id) return
            if (saved) {
              handleOpenSavedInvestigation(saved)
            } else {
              handleNavigatePlacement(targetView, subjectId, createdLens)
            }
          }}
        />
      ) : null}
      {threadComposerOpen || threadComposerMountedForCorpus === corpus.id ? (
        <ThreadComposerModal
          key={`thread-${corpus.id}`}
          open={threadComposerOpen}
          corpusId={corpus.id}
          activeSnapshotId={activeSnapshotId}
          items={evidenceBasket}
          existingThreads={composerThreadsQuery.data ?? []}
          onRemoveItem={handleRemoveBasketItem}
          onClearBasket={() => {
            if (activeCorpusRef.current !== corpus.id) return
            setEvidenceBasket([])
          }}
          onClose={() => {
            if (activeCorpusRef.current !== corpus.id) return
            setThreadComposerOpen(false)
          }}
          messages={wholeSnapshot}
          onFindEvidence={openSearchForEvidence}
          onCreatedThread={(created) => {
            if (activeCorpusRef.current !== corpus.id) return
            setOriginScope(null)
            setSearchActive(false)
            setFiltersOpen(false)
            const nextScopeSnap =
              created.snapshot_id && created.snapshot_id !== activeSnapshotId
                ? created.snapshot_id
                : ''
            if (navModeRef.current !== 'pilot') {
              setNavMode('pilot')
              writeSavedNavMode('pilot')
            }
            setActiveSourceLink(null)
            setSelectedScopeSnapshotId(nextScopeSnap)
            setSelectedIdeaKey(created.thread_key)
            setSelectedIdeaVersion(created.version)
            setActiveNav('Идеи и споры')
            writeInvestigationViewToHistory(
              {
                view: 'ideas',
                corpus: corpus.id,
                scopeSnapshot: nextScopeSnap,
                idea: created.thread_key,
                version: created.version,
                lens: selectedLens,
              },
              false,
            )
          }}
        />
      ) : null}
    </div>
  )
  return <OpenGuideContext value={openGuideContextValue}>{shell}</OpenGuideContext>
}
