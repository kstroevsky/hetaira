import type {
  AnnotationSet,
  AnnotationSetStatistics,
  AnnotationUnit,
  AnnotationUnitContext,
  AnalysisPreflight,
  CorpusDateSliceCreated,
  CorpusDateSlicePreview,
  ArchiveSearchFacets,
  ArchiveSearchRequest,
  ArchiveSearchResponse,
  ArchiveSearchTraceSummary,
  BlindReferenceQueueItem,
  BootstrapResponse,
  CapabilityInventory,
  ChronologicalEvaluationManifestItem,
  ComparisonArtifactRead,
  ComparisonCreatePayload,
  ContinuingThreadCreatePayload,
  ContinuingThreadDetail,
  ContinuingThreadSummary,
  Corpus,
  CorpusParticipantsRosterResponse,
  CorpusSnapshotSummary,
  ConversationGraph,
  ConversationGraphRun,
  ConversationGraphEvaluation,
  DomainAnalysisRunSummary,
  EmbeddingIndexJob,
  EmbeddingStatusResponse,
  EvidenceSetRead,
  ExcludedPerson,
  ExcludedPersonAddResult,
  ExcludedPersonPlaces,
  GroupPortraitResponse,
  ImportPlatform,
  ImportResult,
  LinguisticAnalysis,
  LinguisticCorpusSummary,
  LocalSemanticSearchResponse,
  MergeImportResult,
  MessageItem,
  OwnerCopyRead,
  OwnerGoalKind,
  OwnerGoalRead,
  OwnerPersonRead,
  OwnerProfileLookup,
  OwnerProfileRead,
  OwnerProfileWrite,
  OwnerReportRead,
  OwnerStepRead,
  OwnerStepUpdate,
  ParticipantAccountLinkCreatePayload,
  ParticipantAccountLinkItem,
  ParticipantAccountLinkRevokePayload,
  ParticipantAccountLinksResponse,
  ParticipantIdentityCorrectionResult,
  RecalculationStatus,
  UnresolvedSenderLinkPayload,
  UnresolvedSenderLinkResult,
  UnresolvedSendersResponse,
  ReasoningGraph,
  SemanticIdentityArtifact,
  SemanticIdentityRelationType,
  SemanticClusterSplitPayload,
  StanceTrajectoryArtifact,
  ThreadSuggestionsResponse,
  SemanticStateBuildRequest,
  SemanticStateArtifact,
  NetworkSequenceArtifact,
  OutcomeArtifact,
  OutcomeObjectCreatePayload,
  StatisticalSynthesisArtifact,
  ExperimentalDynamicsArtifact,
  InteractionDynamicsArtifact,
  InterpretationChallengeRead,
  InterpretationLens,
  InterpretationRevisionRead,
  KnowledgeFlowArtifact,
  LiveClaimsResponse,
  Microscope,
  ObservatoryOverview,
  EpisodeMicroscope,
  ParticipantIdentityProfile,
  ParticipantPortraitResponse,
  ParticipantScore,
  ParticipantSliceCompareResponse,
  ParticipantSliceDimension,
  RecoveryLabTemplate,
  RecoveryReport,
  RecoveryThresholdSpec,
  ReferenceAcquisitionManifest,
  ReferenceDriftProtocolItem,
  RelationshipPairAtlas,
  RelationshipPairsResponse,
  Run,
  SavedInvestigationDiff,
  SavedInvestigationRead,
  SavedInvestigationRefreshResponse,
  SavedInvestigationSummary,
  ScopedSource,
  ScopedSourceTurn,
  SpecificationFamily,
  SplitUnitPolicy,
  Workspace,
} from './types'

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (typeof init?.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(url, init ? { ...init, headers } : undefined)
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  return response.json() as Promise<T>
}

export function fetchCorpora(signal?: AbortSignal): Promise<Corpus[]> {
  return request('/api/corpora', signal ? { signal } : undefined)
}

export function createCorpus(name: string): Promise<Corpus> {
  return request('/api/corpora', { method: 'POST', body: JSON.stringify({ name }) })
}

export function renameCorpus(corpusId: string, name: string): Promise<Corpus> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
}

export function deleteCorpus(
  corpusId: string,
  confirm = false,
): Promise<{ deleted_corpus_id: string; deleted_name: string; is_date_slice: boolean }> {
  const suffix = confirm ? '?confirm=true' : ''
  return request(`/api/corpora/${encodeURIComponent(corpusId)}${suffix}`, {
    method: 'DELETE',
  })
}

export async function fetchCorpusSnapshots(
  corpusId: string,
  signal?: AbortSignal,
): Promise<CorpusSnapshotSummary[]> {
  const response = await fetch(`/api/corpora/${encodeURIComponent(corpusId)}/snapshots`, {
    signal,
  })
  if (!response.ok) {
    if (response.status === 404) return []
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (!Array.isArray(parsed)) return []
  return parsed.filter(
    (row): row is CorpusSnapshotSummary =>
      Boolean(row) && typeof row === 'object' && 'manifest_hash' in row && 'id' in row,
  )
}

export function fetchWorkspace(corpusId?: string, signal?: AbortSignal): Promise<Workspace> {
  const suffix = corpusId ? `?corpus_id=${encodeURIComponent(corpusId)}` : ''
  return request(`/api/workspace${suffix}`, signal ? { signal } : undefined)
}

export async function fetchBootstrap(
  corpusId?: string,
  signal?: AbortSignal,
): Promise<BootstrapResponse | null> {
  const suffix = corpusId ? `?corpus_id=${encodeURIComponent(corpusId)}` : ''
  const response = await fetch(`/api/bootstrap${suffix}`, signal ? { signal } : undefined)
  if (response.status === 404) return null
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    !('status' in parsed) ||
    !('corpora' in parsed) ||
    !Array.isArray((parsed as BootstrapResponse).corpora)
  ) {
    return null
  }
  return parsed as BootstrapResponse
}

export async function fetchCorpusMessages(
  corpusId: string,
  snapshotId?: string,
  limit = 200,
  signal?: AbortSignal,
): Promise<MessageItem[]> {
  const qs = new URLSearchParams()
  if (snapshotId) qs.set('snapshot_id', snapshotId)
  if (limit !== 200) qs.set('limit', String(limit))
  const suffix = qs.size ? `?${qs}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/messages${suffix}`,
    signal ? { signal } : undefined,
  )
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  return Array.isArray(parsed) ? (parsed as MessageItem[]) : []
}

export async function fetchCorpusParticipants(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<CorpusParticipantsRosterResponse | null> {
  const suffix = snapshotId ? `?snapshot_id=${encodeURIComponent(snapshotId)}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/participants${suffix}`,
    signal ? { signal } : undefined,
  )
  if (response.status === 404) return null
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    !('participants' in parsed) ||
    !Array.isArray((parsed as CorpusParticipantsRosterResponse).participants)
  ) {
    return null
  }
  return parsed as CorpusParticipantsRosterResponse
}

export function fetchAnalysisPreflight(
  corpusId: string,
  runType: string,
  includeEncoder?: boolean,
  selectedMessages?: number,
  signal?: AbortSignal,
): Promise<AnalysisPreflight> {
  const query = new URLSearchParams()
  if (includeEncoder !== undefined) query.set('include_encoder', String(includeEncoder))
  if (selectedMessages !== undefined) query.set('selected_messages', String(selectedMessages))
  const suffix = query.size ? `?${query}` : ''
  return request(
    `/api/corpora/${corpusId}/analysis-preflight/${runType}${suffix}`,
    signal ? { signal } : undefined,
  )
}

export function previewCorpusDateSlice(
  corpusId: string,
  params: { dateFrom?: string; dateToExclusive?: string; snapshotId?: string },
): Promise<CorpusDateSlicePreview> {
  const query = new URLSearchParams()
  if (params.snapshotId) query.set('snapshot_id', params.snapshotId)
  if (params.dateFrom) query.set('date_from', params.dateFrom)
  if (params.dateToExclusive) query.set('date_to_exclusive', params.dateToExclusive)
  const suffix = query.size ? `?${query}` : ''
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/date-slice/preview${suffix}`)
}

export function createCorpusDateSlice(
  corpusId: string,
  payload: {
    snapshot_id?: string | null
    date_from?: string | null
    date_to_exclusive?: string | null
    name?: string | null
  },
): Promise<CorpusDateSliceCreated> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/date-slice`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchUnresolvedSenders(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<UnresolvedSendersResponse> {
  const query = new URLSearchParams()
  if (snapshotId) query.set('snapshot_id', snapshotId)
  const suffix = query.size ? `?${query}` : ''
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/unresolved-senders${suffix}`, {
    signal,
  })
}

export function linkUnresolvedSender(
  corpusId: string,
  payload: UnresolvedSenderLinkPayload,
): Promise<UnresolvedSenderLinkResult> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/unresolved-senders/link`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function fetchParticipantAccountLinks(
  corpusId: string,
  participantId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<ParticipantAccountLinksResponse | null> {
  const query = new URLSearchParams()
  if (snapshotId) query.set('snapshot_id', snapshotId)
  const suffix = query.size ? `?${query}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/participants/${encodeURIComponent(participantId)}/account-links${suffix}`,
    { signal },
  )
  if (!response.ok) {
    if (response.status === 404) return null
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    !('cluster_accounts' in parsed) ||
    !Array.isArray((parsed as ParticipantAccountLinksResponse).links)
  ) {
    return null
  }
  return parsed as ParticipantAccountLinksResponse
}

export function createParticipantAccountLink(
  corpusId: string,
  payload: ParticipantAccountLinkCreatePayload,
): Promise<ParticipantAccountLinkItem> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/account-links`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function revokeParticipantAccountLink(
  corpusId: string,
  linkId: string,
  payload: ParticipantAccountLinkRevokePayload,
): Promise<ParticipantAccountLinkItem> {
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/account-links/${encodeURIComponent(linkId)}/revoke`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
}

export async function fetchRecalculationStatus(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<RecalculationStatus | null> {
  const query = new URLSearchParams()
  if (snapshotId) query.set('snapshot_id', snapshotId)
  const suffix = query.size ? `?${query}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/recalculation-status${suffix}`,
    { signal },
  )
  if (!response.ok) {
    if (response.status === 404) return null
    return null
  }
  const parsed = (await response.json()) as unknown
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    !('calculated_run_types' in parsed) ||
    !Array.isArray((parsed as RecalculationStatus).calculated_run_types)
  ) {
    return null
  }
  return parsed as RecalculationStatus
}

export function triggerCorpusRecalculation(
  corpusId: string,
  payload: { snapshot_id?: string | null; sync?: boolean; reason?: string } = {},
): Promise<RecalculationStatus> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/recalculate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function runLocalSemanticSearch(
  corpusId: string,
  payload: {
    query: string
    snapshot_id?: string | null
    participant_id?: string | null
    limit?: number
    engine_mode?: 'auto' | 'dense' | 'tfidf_lsa'
  },
): Promise<LocalSemanticSearchResponse> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/semantic-search`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchEmbeddingStatus(
  corpusId: string,
  snapshotId?: string | null,
  signal?: AbortSignal,
): Promise<EmbeddingStatusResponse> {
  const query = new URLSearchParams()
  if (snapshotId) query.set('snapshot_id', snapshotId)
  const qs = query.toString()
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/embeddings/status${qs ? `?${qs}` : ''}`,
    { signal },
  )
}

export function triggerEmbeddingIndex(
  corpusId: string,
  payload: { snapshot_id?: string | null; batch_size?: number; sync?: boolean } = {},
): Promise<EmbeddingIndexJob> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/embeddings/index`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchThreadSuggestions(
  corpusId: string,
  snapshotId?: string,
  maxSuggestions = 8,
  signal?: AbortSignal,
): Promise<ThreadSuggestionsResponse> {
  const query = new URLSearchParams()
  if (snapshotId) query.set('snapshot_id', snapshotId)
  query.set('max_suggestions', String(maxSuggestions))
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/thread-suggestions?${query.toString()}`,
    { signal },
  )
}

export function fetchRecoveryLabTemplates(signal?: AbortSignal): Promise<RecoveryLabTemplate[]> {
  return request('/api/recovery-lab/templates', signal ? { signal } : undefined)
}

export function fetchRecoveryLabPreflights(
  corpusId: string,
  signal?: AbortSignal,
): Promise<Record<string, AnalysisPreflight>> {
  return request(`/api/corpora/${corpusId}/recovery-lab/preflights`, signal ? { signal } : undefined)
}

export function fetchRecoveryReports(
  corpusId: string,
  signal?: AbortSignal,
): Promise<RecoveryReport[]> {
  return request(`/api/corpora/${corpusId}/recovery-lab/reports`, signal ? { signal } : undefined)
}

export function fetchSpecificationFamilies(
  corpusId: string,
  signal?: AbortSignal,
): Promise<SpecificationFamily[]> {
  return request(
    `/api/corpora/${corpusId}/specification-families`,
    signal ? { signal } : undefined,
  )
}

export function runRecoveryLabTemplate(
  corpusId: string,
  payload: {
    template_id: string
    manifest_role?: 'DEVELOPMENT'
  },
): Promise<RecoveryReport> {
  return request(`/api/corpora/${corpusId}/recovery-lab/runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function freezeRecoveryContract(
  corpusId: string,
  payload: {
    development_report_ids: string[]
    recovery_tolerances: Record<string, RecoveryThresholdSpec>
    sample_eligibility_rules: Record<string, RecoveryThresholdSpec>
    production_parameters?: Record<string, unknown>
  },
): Promise<RecoveryReport> {
  return request(`/api/corpora/${corpusId}/recovery-lab/contracts`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function evaluateRecoveryHeldOutManifest(
  corpusId: string,
  recoveryContractReportId: string,
): Promise<RecoveryReport> {
  return request(`/api/corpora/${corpusId}/recovery-lab/held-out-manifests`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ recovery_contract_report_id: recoveryContractReportId }),
  })
}

export class ArchiveSearchRestartError extends Error {
  readonly code = 'search_restart_required'
  readonly status = 409

  constructor(message: string) {
    super(message)
    this.name = 'ArchiveSearchRestartError'
  }
}

export async function searchArchive(
  corpusId: string,
  payload: ArchiveSearchRequest,
  signal?: AbortSignal,
): Promise<ArchiveSearchResponse> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/archive-search`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    },
  )
  if (response.status === 409) {
    let message = 'Контекст поиска изменился; начните поиск заново.'
    try {
      const parsed = (await response.json()) as {
        detail?: { code?: string; message?: string } | string
      }
      if (typeof parsed.detail === 'object' && parsed.detail?.message) {
        message = parsed.detail.message
      } else if (typeof parsed.detail === 'string') {
        message = parsed.detail
      }
    } catch {
      // Keep fallback message when body is non-JSON.
    }
    throw new ArchiveSearchRestartError(message)
  }
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  return response.json() as Promise<ArchiveSearchResponse>
}

export function fetchArchiveSearchFacets(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<ArchiveSearchFacets> {
  const suffix = snapshotId ? `?snapshot_id=${encodeURIComponent(snapshotId)}` : ''
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/archive-search/facets${suffix}`,
    { signal },
  )
}

export function fetchArchiveSearchTrace(
  corpusId: string,
  traceId: string,
  signal?: AbortSignal,
): Promise<ArchiveSearchTraceSummary> {
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/archive-search/traces/${encodeURIComponent(traceId)}`,
    { signal },
  )
}

export class SourceRevisionMismatchError extends Error {
  readonly code = 'revision_snapshot_mismatch'
  readonly status = 409

  constructor(message: string) {
    super(message)
    this.name = 'SourceRevisionMismatchError'
  }
}

export async function fetchScopedSource(
  corpusId: string,
  snapshotId: string,
  messageId: string,
  options?: {
    revisionId?: string
    conversationId?: string
    startCodepoint?: number
    endCodepoint?: number
    spanHash?: string
    contextBefore?: number
    contextAfter?: number
  },
  signal?: AbortSignal,
): Promise<ScopedSource> {
  const params = new URLSearchParams()
  if (options?.revisionId) params.set('revision_id', options.revisionId)
  if (options?.conversationId) params.set('conversation_id', options.conversationId)
  if (options?.startCodepoint !== undefined) {
    params.set('start_codepoint', String(options.startCodepoint))
  }
  if (options?.endCodepoint !== undefined) {
    params.set('end_codepoint', String(options.endCodepoint))
  }
  if (options?.spanHash) params.set('span_hash', options.spanHash)
  if (options?.contextBefore !== undefined) {
    params.set('context_before', String(options.contextBefore))
  }
  if (options?.contextAfter !== undefined) {
    params.set('context_after', String(options.contextAfter))
  }
  const suffix = params.size ? `?${params}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/snapshots/${encodeURIComponent(snapshotId)}/messages/${encodeURIComponent(messageId)}/source${suffix}`,
    { signal },
  )
  if (response.status === 409) {
    let message = 'Запрошенная ревизия не совпадает со снимком.'
    try {
      const parsed = (await response.json()) as {
        detail?: { code?: string; message?: string } | string
      }
      if (typeof parsed.detail === 'object' && parsed.detail?.message) {
        message = parsed.detail.message
      } else if (typeof parsed.detail === 'string') {
        message = parsed.detail
      }
    } catch {
      // Retain default message.
    }
    throw new SourceRevisionMismatchError(message)
  }
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  return response.json() as Promise<ScopedSource>
}

export async function fetchScopedMicroscope(
  corpusId: string,
  snapshotId: string,
  messageId: string,
  revisionId?: string,
  signal?: AbortSignal,
): Promise<Microscope> {
  const suffix = revisionId ? `?revision_id=${encodeURIComponent(revisionId)}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/snapshots/${encodeURIComponent(snapshotId)}/messages/${encodeURIComponent(messageId)}/microscope${suffix}`,
    { signal },
  )
  if (response.status === 409) {
    let message = 'Запрошенная ревизия не совпадает со снимком.'
    try {
      const parsed = (await response.json()) as {
        detail?: { code?: string; message?: string } | string
      }
      if (typeof parsed.detail === 'object' && parsed.detail?.message) {
        message = parsed.detail.message
      } else if (typeof parsed.detail === 'string') {
        message = parsed.detail
      }
    } catch {
      // Retain default message.
    }
    throw new SourceRevisionMismatchError(message)
  }
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  return response.json() as Promise<Microscope>
}

/** The rule-based reading of every message: acts, propositions, stances, participation. */
export function runBaseAnalysis(corpusId: string, snapshotId: string): Promise<Run> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/analyze`, {
    method: 'POST',
    body: JSON.stringify({ snapshot_id: snapshotId || null }),
  })
}

export function fetchMicroscope(messageId: string, signal?: AbortSignal): Promise<Microscope> {
  return request(`/api/messages/${messageId}/microscope`, signal ? { signal } : undefined)
}

export async function uploadExport(
  corpusId: string,
  platform: ImportPlatform,
  file: File,
): Promise<ImportResult> {
  const data = new FormData()
  data.append('file', file)
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/imports/${platform}`,
    {
      method: 'POST',
      body: data,
    },
  )
  return parseJsonOrConflict(response)
}

export async function uploadMergedExports(
  corpusId: string,
  files: File[],
  options?: {
    platform?: 'auto' | 'telegram' | 'telegram_html'
    preserveInputOrder?: boolean
  },
): Promise<MergeImportResult> {
  const data = new FormData()
  for (const file of files) {
    data.append('files', file)
  }
  const qs = new URLSearchParams()
  if (options?.platform && options.platform !== 'auto') {
    qs.set('platform', options.platform)
  }
  if (options?.preserveInputOrder) {
    qs.set('preserve_input_order', 'true')
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/imports/merge${suffix}`,
    {
      method: 'POST',
      body: data,
    },
  )
  return parseJsonOrConflict(response)
}

export function fetchAnnotationSets(
  corpusId: string,
  signal?: AbortSignal,
): Promise<AnnotationSet[]> {
  return request(`/api/corpora/${corpusId}/annotation-sets`, signal ? { signal } : undefined)
}

export function createReferencePilot(corpusId: string): Promise<AnnotationSet> {
  return request(`/api/corpora/${corpusId}/reference-pilot`, { method: 'POST' })
}

export function fetchAnnotationSetStatistics(
  annotationSetId: string,
  signal?: AbortSignal,
): Promise<AnnotationSetStatistics> {
  return request(
    `/api/annotation-sets/${annotationSetId}/statistics`,
    signal ? { signal } : undefined,
  )
}

export function fetchAnnotationUnitContext(
  unitId: string,
  slot: 'A' | 'B' | 'FINAL',
): Promise<AnnotationUnitContext> {
  return request(`/api/annotation-units/${unitId}/context?slot=${slot}`)
}

export function submitTaskJudgment(
  unitId: string,
  task: string,
  slot: 'A' | 'B' | 'FINAL',
  payload: {
    status: 'PRESENT' | 'ABSENT' | 'ABSTAIN'
    annotator: string
    annotations: Array<{
      kind: string
      value: Record<string, unknown>
      spans: Array<{ start_codepoint: number; end_codepoint: number }>
    }>
  },
): Promise<{ id: string; task: string; slot: string; stage: string; status: string }> {
  return request(`/api/annotation-units/${unitId}/judgments/${task}/${slot}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function fetchAnnotationUnits(
  annotationSetId: string,
  signal?: AbortSignal,
): Promise<AnnotationUnit[]> {
  const result = await request<{ items: AnnotationUnit[] }>(
    `/api/annotation-sets/${annotationSetId}/units?limit=200`,
    signal ? { signal } : undefined,
  )
  return result.items
}

export function createManualAnnotation(
  unitId: string,
  payload: {
    kind: string
    value: Record<string, unknown>
    spans: Array<{ start_codepoint: number; end_codepoint: number }>
    annotator: string
    supersedes_annotation_id?: string
  },
): Promise<{ id: string; status: string }> {
  return request(`/api/annotation-units/${unitId}/annotations`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function reviewManualAnnotation(
  annotationId: string,
  decision: 'confirmed' | 'disputed' | 'rejected',
  reviewer: string,
): Promise<{ id: string; decision: string }> {
  return request(`/api/annotations/${annotationId}/reviews`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ decision, reviewer }),
  })
}

export function freezeAnnotationSet(annotationSetId: string): Promise<AnnotationSet> {
  return request(`/api/annotation-sets/${annotationSetId}/freeze`, { method: 'POST' })
}

export function fetchObservatory(
  corpusId: string,
  signal?: AbortSignal,
): Promise<ObservatoryOverview> {
  return request(`/api/corpora/${corpusId}/observatory`, signal ? { signal } : undefined)
}

export function buildObservatory(corpusId: string): Promise<ObservatoryOverview> {
  return request(`/api/corpora/${corpusId}/observatory`, { method: 'POST' })
}

export function fetchParticipantIdentity(
  participantId: string,
  signal?: AbortSignal,
): Promise<ParticipantIdentityProfile> {
  return request(`/api/participants/${participantId}/identity`, signal ? { signal } : undefined)
}

export function fetchEpisodeMicroscope(
  corpusId: string,
  messageId: string,
): Promise<EpisodeMicroscope> {
  const query = new URLSearchParams({ message_id: messageId })
  return request(`/api/corpora/${corpusId}/episode-microscope?${query}`)
}

export function createConversationGraphRun(
  corpusId: string,
  includeEncoder = true,
  execute = true,
  options?: {
    snapshotId?: string
    mode?: 'full' | 'explicit_streaming'
    force?: boolean
  },
): Promise<ConversationGraphRun> {
  return request(`/api/corpora/${corpusId}/conversation-graph-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      snapshot_id: options?.snapshotId ?? null,
      include_encoder: includeEncoder,
      execute,
      candidate_limit: 40,
      result_limit: 5,
      mode: options?.mode ?? 'full',
      force: options?.force ?? false,
    }),
  })
}

export function fetchConversationGraphRun(runId: string): Promise<ConversationGraphRun> {
  return request(`/api/conversation-graph-runs/${runId}`)
}

export function fetchConversationGraph(
  corpusId: string,
  messageId?: string,
  signal?: AbortSignal,
): Promise<ConversationGraph> {
  const query = new URLSearchParams({ limit: '250' })
  if (messageId) query.set('message_id', messageId)
  return request(`/api/corpora/${corpusId}/conversation-graph?${query}`, signal ? { signal } : undefined)
}

export function cancelConversationGraphRun(runId: string): Promise<ConversationGraphRun> {
  return request(`/api/conversation-graph-runs/${runId}/cancel`, { method: 'POST' })
}

export function resumeConversationGraphRun(runId: string): Promise<ConversationGraphRun> {
  return request(`/api/conversation-graph-runs/${runId}/resume`, { method: 'POST' })
}

export function createConversationGraphReference(corpusId: string): Promise<AnnotationSet> {
  return request(`/api/corpora/${corpusId}/conversation-graph-reference`, { method: 'POST' })
}

export function fetchConversationGraphEvaluation(
  annotationSetId: string,
  runId: string,
  split: 'train' | 'development' | 'test' = 'development',
): Promise<ConversationGraphEvaluation> {
  const query = new URLSearchParams({ run_id: runId, split })
  return request(`/api/annotation-sets/${annotationSetId}/conversation-graph-evaluation?${query}`)
}

/** Revisions of one snapshot by id; one that is not part of the snapshot is left out. */
export function fetchSnapshotRevisions(
  corpusId: string,
  snapshotId: string,
  revisionIds: string[],
  signal?: AbortSignal,
): Promise<{ snapshot_id: string; items: ScopedSourceTurn[] }> {
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/snapshots/${encodeURIComponent(snapshotId)}/revisions/lookup`,
    { method: 'POST', body: JSON.stringify({ revision_ids: revisionIds }), signal },
  )
}

export function fetchConversationMessages(
  corpusId: string,
  conversationId: string,
  query = '',
  beforeMessageId?: string,
): Promise<{ items: Array<{
  message_id: string
  revision_id: string
  external_id: string
  sender_id: string | null
  sender_name: string
  sent_at: string
  text: string
  text_hash: string
}> }> {
  const params = new URLSearchParams({ q: query, limit: '500' })
  if (beforeMessageId) params.set('before_message_id', beforeMessageId)
  return request(
    `/api/corpora/${corpusId}/conversations/${conversationId}/messages?${params}`,
  )
}

export function createLinguisticRun(
  corpusId: string,
  execute = true,
): Promise<ConversationGraphRun> {
  return request(`/api/corpora/${corpusId}/linguistic-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ include_local_parser: true, execute }),
  })
}

export function fetchLinguisticRun(runId: string): Promise<ConversationGraphRun> {
  return request(`/api/linguistic-runs/${runId}`)
}

export function cancelLinguisticRun(runId: string): Promise<ConversationGraphRun> {
  return request(`/api/linguistic-runs/${runId}/cancel`, { method: 'POST' })
}

export function resumeLinguisticRun(runId: string): Promise<ConversationGraphRun> {
  return request(`/api/linguistic-runs/${runId}/resume`, { method: 'POST' })
}

export function fetchMessageLinguistics(
  corpusId: string,
  messageId: string,
): Promise<LinguisticAnalysis> {
  return request(`/api/corpora/${corpusId}/messages/${messageId}/linguistics`)
}

export function fetchCorpusLinguisticsSummary(
  corpusId: string,
): Promise<LinguisticCorpusSummary> {
  return request(`/api/corpora/${corpusId}/linguistics/summary`)
}

export function createReasoningRun(corpusId: string): Promise<ConversationGraphRun> {
  return request(`/api/corpora/${corpusId}/reasoning-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ include_nli: true }),
  })
}

export function fetchReasoningGraph(corpusId: string): Promise<ReasoningGraph> {
  return request(`/api/corpora/${corpusId}/reasoning-graph`)
}

export function createSemanticIdentityRun(
  corpusId: string,
  payload: {
    snapshot_id?: string
    foundation_run_id?: string
    linguistic_run_id?: string
    feature_set_id?: string
    feature_run_id?: string
    producer?: string
    model_revision?: string
    producer_hash?: string
    configuration_hash?: string
  } = {},
): Promise<SemanticIdentityArtifact> {
  return request(`/api/corpora/${corpusId}/semantic-identity-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

async function requestRunSummaries(
  url: string,
  signal?: AbortSignal,
): Promise<DomainAnalysisRunSummary[]> {
  const response = await fetch(url, { signal })
  if (!response.ok) {
    if (response.status === 404) return []
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (!Array.isArray(parsed)) return []
  return parsed.filter(
    (row): row is DomainAnalysisRunSummary =>
      Boolean(row) && typeof row === 'object' && 'id' in row && 'snapshot_id' in row,
  )
}

export function fetchSemanticIdentityRuns(
  corpusId: string,
  signal?: AbortSignal,
): Promise<DomainAnalysisRunSummary[]> {
  return requestRunSummaries(
    `/api/corpora/${encodeURIComponent(corpusId)}/semantic-identity/runs`,
    signal,
  )
}

export function fetchSemanticIdentity(
  corpusId: string,
  runId?: string,
): Promise<SemanticIdentityArtifact> {
  const query = runId ? `?run_id=${encodeURIComponent(runId)}` : ''
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/semantic-identity${query}`)
}

export function splitPropositionCluster(
  corpusId: string,
  clusterId: string,
  payload: SemanticClusterSplitPayload,
): Promise<SemanticIdentityArtifact> {
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/semantic-identity/proposition-clusters/${encodeURIComponent(clusterId)}/split`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
}

export function splitConceptCluster(
  corpusId: string,
  clusterId: string,
  payload: SemanticClusterSplitPayload,
): Promise<SemanticIdentityArtifact> {
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/semantic-identity/concept-clusters/${encodeURIComponent(clusterId)}/split`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
}

export function reviewSemanticIdentityCandidate(
  candidateId: string,
  payload: {
    reviewer: string
    decision: 'CONFIRMED' | 'REJECTED' | 'DISPUTED' | 'ABSTAIN'
    relation_type?: SemanticIdentityRelationType
    evidence?: Array<Record<string, unknown>>
  },
): Promise<Record<string, unknown>> {
  return request(`/api/semantic-identity/candidates/${candidateId}/reviews`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function createStanceTrajectoryRun(
  corpusId: string,
  payload: {
    snapshot_id?: string
    foundation_run_id?: string
    semantic_identity_run_id?: string
    time_support_seconds?: number
    carry_forward_policy?: 'NONE'
  } = {},
): Promise<StanceTrajectoryArtifact> {
  return request(`/api/corpora/${corpusId}/stance-trajectory-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchStanceTrajectories(corpusId: string): Promise<StanceTrajectoryArtifact> {
  return request(`/api/corpora/${corpusId}/stance-trajectories`)
}

export function createOutcomeRun(
  corpusId: string,
  payload: {
    snapshot_id?: string
    segmentation_run_id?: string
    foundation_run_id?: string
    semantic_identity_run_id?: string
  } = {},
): Promise<OutcomeArtifact> {
  return request(`/api/corpora/${corpusId}/outcome-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchOutcomeRuns(
  corpusId: string,
  signal?: AbortSignal,
): Promise<DomainAnalysisRunSummary[]> {
  return requestRunSummaries(
    `/api/corpora/${encodeURIComponent(corpusId)}/outcomes/runs`,
    signal,
  )
}

export function fetchOutcomes(corpusId: string, runId?: string): Promise<OutcomeArtifact> {
  const query = runId ? `?run_id=${encodeURIComponent(runId)}` : ''
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/outcomes${query}`)
}

export function createOutcomeObject(
  corpusId: string,
  payload: OutcomeObjectCreatePayload,
): Promise<OutcomeArtifact> {
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/outcomes/objects`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function createKnowledgeFlowRun(
  corpusId: string,
  payload: {
    snapshot_id?: string
    segmentation_run_id?: string
    semantic_identity_run_id?: string
    outcome_run_id?: string
  } = {},
): Promise<KnowledgeFlowArtifact> {
  return request(`/api/corpora/${corpusId}/knowledge-flow-runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchKnowledgeFlowRuns(
  corpusId: string,
  signal?: AbortSignal,
): Promise<DomainAnalysisRunSummary[]> {
  return requestRunSummaries(
    `/api/corpora/${encodeURIComponent(corpusId)}/knowledge-flow/runs`,
    signal,
  )
}

export function fetchKnowledgeFlow(
  corpusId: string,
  runId?: string,
): Promise<KnowledgeFlowArtifact> {
  const query = runId ? `?run_id=${encodeURIComponent(runId)}` : ''
  return request(`/api/corpora/${encodeURIComponent(corpusId)}/knowledge-flow${query}`)
}

export function createKnowledgeEvent(
  corpusId: string,
  payload: {
    run_id: string
    event_type:
      | 'INTRODUCED'
      | 'EXPOSED'
      | 'ACKNOWLEDGED'
      | 'REUSED'
      | 'ENDORSED'
      | 'TRANSMITTED'
      | 'INCORPORATED_INTO_DECISION'
    subject_scope: 'CONCEPT_MENTION' | 'PROPOSITION_MENTION'
    subject_id: string
    reviewer: string
    review_state?: 'CONFIRMED' | 'DISPUTED' | 'REJECTED' | 'ABSTAIN'
    actor_id?: string
    source_participant_id?: string
    recipient_id?: string
    source_revision_id?: string
    source_start_codepoint?: number
    source_end_codepoint?: number
    decision_outcome_object_id?: string
    event_at?: string
    exposure_level?: 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
    exposure_basis?: Record<string, unknown>
    evidence?: Array<Record<string, unknown>>
    uncertainty?: Record<string, unknown>
    alternatives?: Array<Record<string, unknown>>
  },
): Promise<KnowledgeFlowArtifact> {
  return request(`/api/corpora/${corpusId}/knowledge-events`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function appendOutcomeEvent(
  outcomeObjectId: string,
  payload: {
    status: string
    reviewer: string
    review_state?: 'CONFIRMED' | 'DISPUTED' | 'REJECTED' | 'ABSTAIN'
    occurred_at?: string
    source_revision_id?: string
    proposition_id?: string
    actor_id?: string
    evidence?: Array<Record<string, unknown>>
    alternatives?: Array<Record<string, unknown>>
  },
): Promise<Record<string, unknown>> {
  return request(`/api/outcomes/${outcomeObjectId}/events`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function appendEpisodeGoal(
  episodeId: string,
  payload: {
    goal: string
    action: 'ADD' | 'END'
    basis: 'HUMAN_DECLARED' | 'PROVISIONALLY_INFERRED'
    reviewer?: string
    occurred_at?: string
    producer?: string
    evidence?: Array<Record<string, unknown>>
    alternatives?: Array<Record<string, unknown>>
  },
): Promise<Record<string, unknown>> {
  return request(`/api/episodes/${episodeId}/goals`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchSemanticState(corpusId: string): Promise<SemanticStateArtifact> {
  return request(`/api/corpora/${corpusId}/semantic-state`)
}

export function buildSemanticState(
  corpusId: string,
  payload: SemanticStateBuildRequest = { representation: 'tfidf' },
): Promise<SemanticStateArtifact> {
  return request(`/api/corpora/${corpusId}/semantic-state`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchNetworkSequence(corpusId: string): Promise<NetworkSequenceArtifact> {
  return request(`/api/corpora/${corpusId}/network-sequence`)
}

export function buildNetworkSequence(
  corpusId: string,
  payload?: {
    snapshot_id?: string
    segmentation_run_id?: string
    community_lineage_recovery_report_id?: string
  },
): Promise<NetworkSequenceArtifact> {
  return request(`/api/corpora/${corpusId}/network-sequence`, {
    method: 'POST',
    ...(payload
      ? {
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }
      : {}),
  })
}

export function fetchStatisticalSynthesis(corpusId: string): Promise<StatisticalSynthesisArtifact> {
  return request(`/api/corpora/${corpusId}/statistical-synthesis`)
}

export function buildStatisticalSynthesis(corpusId: string): Promise<StatisticalSynthesisArtifact> {
  return request(`/api/corpora/${corpusId}/statistical-synthesis`, { method: 'POST' })
}

export function fetchExperimentalDynamics(corpusId: string): Promise<ExperimentalDynamicsArtifact> {
  return request(`/api/corpora/${corpusId}/experimental-dynamics`)
}

export function buildExperimentalDynamics(corpusId: string): Promise<ExperimentalDynamicsArtifact> {
  return request(`/api/corpora/${corpusId}/experimental-dynamics`, { method: 'POST' })
}

export function fetchInteractionDynamics(corpusId: string): Promise<InteractionDynamicsArtifact> {
  return request(`/api/corpora/${corpusId}/interaction-dynamics`)
}

export function buildInteractionDynamics(corpusId: string): Promise<InteractionDynamicsArtifact> {
  return request(`/api/corpora/${corpusId}/interaction-dynamics`, { method: 'POST' })
}

export async function fetchLiveClaims(
  corpusId: string,
  params?: {
    view_type?: 'group' | 'participant' | 'pair' | 'idea'
    subject_id?: string
    lens?: InterpretationLens
  },
  signal?: AbortSignal,
): Promise<LiveClaimsResponse> {
  const qs = new URLSearchParams()
  if (params?.view_type) qs.set('view_type', params.view_type)
  if (params?.subject_id) qs.set('subject_id', params.subject_id)
  if (params?.lens) qs.set('lens', params.lens)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/live-claims${suffix}`,
    { signal },
  )
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    Array.isArray(parsed) ||
    !Array.isArray((parsed as LiveClaimsResponse).items)
  ) {
    return {
      corpus_id: corpusId,
      view_type: params?.view_type ?? null,
      subject_id: params?.subject_id ?? null,
      lens: params?.lens ?? null,
      available_lenses: [],
      all_lenses: [
        'intellectual',
        'social',
        'relational',
        'cultural',
        'personal',
        'historical',
      ],
      participants: [],
      items: [],
    }
  }
  return parsed as LiveClaimsResponse
}

async function parseJsonOrConflict<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `HTTP ${response.status}`
    try {
      const parsed = (await response.json()) as {
        detail?:
          | { code?: string; message?: string }
          | string
          | Array<{ loc?: Array<string | number>; msg?: string }>
      }
      if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
        const formatted = parsed.detail
          .map((item) => {
            const loc = Array.isArray(item.loc) ? item.loc.join('.') : ''
            const msg = typeof item.msg === 'string' ? item.msg : ''
            return loc && msg ? `${loc}: ${msg}` : msg || loc
          })
          .filter(Boolean)
          .join('; ')
        if (formatted) message = formatted
      } else if (
        parsed.detail &&
        typeof parsed.detail === 'object' &&
        'message' in parsed.detail &&
        parsed.detail.message
      ) {
        message = parsed.detail.message
      } else if (typeof parsed.detail === 'string') {
        message = parsed.detail
      }
    } catch {
      const text = await response.text().catch(() => '')
      if (text) message = text
    }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export async function supersedeInterpretation(
  corpusId: string,
  interpretationKey: string,
  payload: {
    predecessor_revision_id: string
    claim: string
    scope_statement: string
    alternative_explanation?: string
    next_question?: string
    status?:
      | 'accepted'
      | 'pending_review'
      | 'narrowed'
      | 'superseded'
      | 'rejected'
      | 'insufficient_evidence'
    reviewer?: string
    acknowledged_invalidation_ids?: string[]
    idempotency_key?: string
  },
): Promise<Record<string, unknown>> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/interpretations/${encodeURIComponent(interpretationKey)}/supersede`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function createInterpretationChallenge(
  corpusId: string,
  revisionId: string,
  payload: {
    outcome: 'support' | 'narrower_wording' | 'changed_interpretation' | 'insufficient_evidence'
    rationale: string
    next_question?: string
    contrary_evidence_set_id?: string | null
    reviewer?: string
    create_superseding_revision?: boolean
    updated_claim?: string
    updated_scope_statement?: string
    updated_alternative_explanation?: string
    updated_status?:
      | 'accepted'
      | 'pending_review'
      | 'narrowed'
      | 'superseded'
      | 'rejected'
      | 'insufficient_evidence'
    acknowledged_invalidation_ids?: string[]
    idempotency_key?: string
  },
): Promise<InterpretationChallengeRead> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/interpretations/${encodeURIComponent(revisionId)}/challenges`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function createComparison(
  corpusId: string,
  payload: ComparisonCreatePayload,
): Promise<ComparisonArtifactRead> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/comparisons`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function correctParticipantIdentity(
  corpusId: string,
  participantId: string,
  payload: {
    display_name: string
    reason: string
    actor?: string
    idempotency_key?: string
  },
): Promise<ParticipantIdentityCorrectionResult> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/participants/${encodeURIComponent(participantId)}/identity-correction`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function createSavedInvestigation(
  corpusId: string,
  payload: {
    title: string
    question: string
    pinned_snapshot_id: string
    pinned_interpretation_revision_ids: string[]
    pinned_evidence_set_ids?: string[]
    pinned_comparison_ids?: string[]
    scope?: Record<string, unknown>
    notes?: string
    idempotency_key?: string
  },
): Promise<SavedInvestigationRead> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/saved-investigations`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function fetchSavedInvestigations(
  corpusId: string,
  signal?: AbortSignal,
  options?: { summary?: boolean },
): Promise<SavedInvestigationSummary[]> {
  const suffix = options?.summary ? '?summary=true' : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/saved-investigations${suffix}`,
    { signal },
  )
  if (!response.ok) {
    const detail = await response.text()
    throw new Error(detail || `HTTP ${response.status}`)
  }
  const parsed = (await response.json()) as unknown
  if (!Array.isArray(parsed)) return []
  return parsed.filter(
    (row): row is SavedInvestigationSummary =>
      Boolean(row) && typeof row === 'object' && 'pinned_snapshot_id' in row,
  )
}

export async function fetchSavedInvestigation(
  corpusId: string,
  investigationId: string,
  signal?: AbortSignal,
): Promise<SavedInvestigationRead> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/saved-investigations/${encodeURIComponent(investigationId)}`,
    { signal },
  )
  return parseJsonOrConflict(response)
}

export async function fetchSavedInvestigationDiff(
  corpusId: string,
  investigationId: string,
  targetSnapshotId?: string,
  signal?: AbortSignal,
): Promise<SavedInvestigationDiff> {
  const qs = new URLSearchParams()
  if (targetSnapshotId) qs.set('target_snapshot_id', targetSnapshotId)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/saved-investigations/${encodeURIComponent(investigationId)}/diff${suffix}`,
    { signal },
  )
  return parseJsonOrConflict(response)
}

export async function refreshSavedInvestigation(
  corpusId: string,
  investigationId: string,
  payload: {
    target_snapshot_id?: string
    replacement_revision_ids?: string[]
    title?: string
    notes?: string
    idempotency_key?: string
  } = {},
): Promise<SavedInvestigationRefreshResponse> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/saved-investigations/${encodeURIComponent(investigationId)}/refresh`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function fetchContinuingThreads(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<ContinuingThreadSummary[]> {
  const qs = new URLSearchParams()
  if (snapshotId) qs.set('snapshot_id', snapshotId)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/threads${suffix}`,
    { signal },
  )
  const parsed = await parseJsonOrConflict<unknown>(response)
  return Array.isArray(parsed) ? (parsed as ContinuingThreadSummary[]) : []
}

export async function createContinuingThread(
  corpusId: string,
  payload: ContinuingThreadCreatePayload,
): Promise<ContinuingThreadDetail> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/threads`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function fetchIdeaHistory(
  corpusId: string,
  threadKey: string,
  options?: { version?: number; lens?: string },
  signal?: AbortSignal,
): Promise<ContinuingThreadDetail> {
  const qs = new URLSearchParams()
  if (options?.version) qs.set('version', String(options.version))
  if (options?.lens) qs.set('lens', options.lens)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/ideas/${encodeURIComponent(threadKey)}${suffix}`,
    { signal },
  )
  return parseJsonOrConflict(response)
}

export async function reviewContinuingThreadLink(
  corpusId: string,
  threadId: string,
  linkId: string,
  payload: {
    decision: 'accepted' | 'rejected'
    reviewer?: string
    reason?: string
    expected_version?: number
    idempotency_key?: string
  },
): Promise<ContinuingThreadDetail> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/threads/${encodeURIComponent(threadId)}/links/${encodeURIComponent(linkId)}/review`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function fetchRelationshipPairs(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<RelationshipPairsResponse> {
  const qs = new URLSearchParams()
  if (snapshotId) qs.set('snapshot_id', snapshotId)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/relationships${suffix}`,
    { signal },
  )
  return parseJsonOrConflict(response)
}

export async function fetchRelationshipPairAtlas(
  corpusId: string,
  participantAId: string,
  participantBId: string,
  options?: { snapshotId?: string; topicThreadKey?: string; lens?: string },
  signal?: AbortSignal,
): Promise<RelationshipPairAtlas> {
  const qs = new URLSearchParams()
  if (options?.snapshotId) qs.set('snapshot_id', options.snapshotId)
  if (options?.topicThreadKey) qs.set('topic_thread_key', options.topicThreadKey)
  if (options?.lens) qs.set('lens', options.lens)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/relationships/${encodeURIComponent(participantAId)}/${encodeURIComponent(participantBId)}${suffix}`,
    { signal },
  )
  return parseJsonOrConflict(response)
}

export async function fetchGroupPortrait(
  corpusId: string,
  options?: { snapshotId?: string; splitAt?: string; lens?: string; censorWindowHours?: number },
  signal?: AbortSignal,
): Promise<GroupPortraitResponse | null> {
  const qs = new URLSearchParams()
  if (options?.snapshotId) qs.set('snapshot_id', options.snapshotId)
  if (options?.splitAt) qs.set('split_at', options.splitAt)
  if (options?.lens) qs.set('lens', options.lens)
  if (options?.censorWindowHours !== undefined) {
    qs.set('censor_window_hours', String(options.censorWindowHours))
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/group-portrait${suffix}`,
    { signal },
  )
  if (response.status === 404) {
    return null
  }
  const parsed = await parseJsonOrConflict<unknown>(response)
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    Array.isArray(parsed) ||
    !('coverage' in parsed) ||
    !('period_comparison' in parsed)
  ) {
    return null
  }
  return parsed as GroupPortraitResponse
}

export async function fetchParticipantPortrait(
  corpusId: string,
  participantId: string,
  options?: {
    snapshotId?: string
    lens?: string
    censorWindowHours?: number
    includeLinkedAccounts?: boolean
  },
  signal?: AbortSignal,
): Promise<ParticipantPortraitResponse | null> {
  const qs = new URLSearchParams()
  if (options?.snapshotId) qs.set('snapshot_id', options.snapshotId)
  if (options?.lens) qs.set('lens', options.lens)
  if (options?.censorWindowHours !== undefined) {
    qs.set('censor_window_hours', String(options.censorWindowHours))
  }
  if (options?.includeLinkedAccounts) {
    qs.set('include_linked_accounts', 'true')
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/participants/${encodeURIComponent(participantId)}/portrait${suffix}`,
    { signal },
  )
  if (response.status === 404) {
    return null
  }
  const parsed = await parseJsonOrConflict<unknown>(response)
  if (
    !parsed ||
    typeof parsed !== 'object' ||
    Array.isArray(parsed) ||
    !('outgoing_contributions' in parsed) ||
    !('incoming_reception' in parsed)
  ) {
    return null
  }
  return parsed as ParticipantPortraitResponse
}

export async function fetchParticipantScore(
  corpusId: string,
  participantId: string,
  options: { snapshotId: string; page: number; includeLinkedAccounts?: boolean },
  signal?: AbortSignal,
): Promise<ParticipantScore> {
  const qs = new URLSearchParams({
    snapshot_id: options.snapshotId,
    page: String(options.page),
  })
  if (options.includeLinkedAccounts) {
    qs.set('include_linked_accounts', 'true')
  }
  return request(
    `/api/corpora/${encodeURIComponent(corpusId)}/participants/${encodeURIComponent(participantId)}/score?${qs.toString()}`,
    signal ? { signal } : undefined,
  )
}

export async function fetchParticipantSliceCompare(
  corpusId: string,
  participantId: string,
  options: {
    dimension: ParticipantSliceDimension
    snapshotId?: string
    sliceA?: string
    sliceB?: string
    censorWindowHours?: number
    includeLinkedAccounts?: boolean
  },
  signal?: AbortSignal,
): Promise<ParticipantSliceCompareResponse> {
  const qs = new URLSearchParams()
  qs.set('dimension', options.dimension)
  if (options.snapshotId) qs.set('snapshot_id', options.snapshotId)
  if (options.sliceA) qs.set('slice_a', options.sliceA)
  if (options.sliceB) qs.set('slice_b', options.sliceB)
  if (options.censorWindowHours !== undefined) {
    qs.set('censor_window_hours', String(options.censorWindowHours))
  }
  if (options.includeLinkedAccounts) {
    qs.set('include_linked_accounts', 'true')
  }
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/participants/${encodeURIComponent(participantId)}/compare?${qs.toString()}`,
    { signal },
  )
  return parseJsonOrConflict(response)
}

export async function createEvidenceSet(
  corpusId: string,
  payload: {
    snapshot_id: string
    title: string
    items: Array<{
      message_id: string
      revision_id: string
      role: 'support' | 'exception' | 'context'
      note?: string
    }>
    selection_provenance?: Record<string, unknown>
  },
): Promise<EvidenceSetRead> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/evidence-sets`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export async function createInterpretation(
  corpusId: string,
  payload: {
    interpretation_key: string
    snapshot_id: string
    evidence_set_id: string
    comparison_id?: string | null
    lens: InterpretationLens
    subject_type: 'group' | 'participant' | 'pair' | 'idea'
    subject_id?: string | null
    claim: string
    scope_statement: string
    alternative_explanation?: string
    next_question?: string
    reviewer?: string
    placements?: Array<{
      view_type: 'group' | 'participant' | 'pair' | 'idea'
      subject_id: string | null
      lens: InterpretationLens
    }>
    idempotency_key?: string
  },
): Promise<{ revision: InterpretationRevisionRead }> {
  const response = await fetch(
    `/api/corpora/${encodeURIComponent(corpusId)}/interpretations`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrConflict(response)
}

export function fetchCapabilities(signal?: AbortSignal): Promise<CapabilityInventory> {
  return request('/api/capabilities', signal ? { signal } : undefined)
}

export function fetchSnapshotRuns(snapshotId: string, signal?: AbortSignal): Promise<Run[]> {
  return request(
    `/api/runs?snapshot_id=${encodeURIComponent(snapshotId)}`,
    signal ? { signal } : undefined,
  )
}

export function fetchSplitUnitPolicies(annotationSetId: string): Promise<SplitUnitPolicy[]> {
  return request(`/api/annotation-sets/${encodeURIComponent(annotationSetId)}/split-unit-policies`)
}

export function snapshotInheritedSplitUnitPolicies(
  annotationSetId: string,
): Promise<SplitUnitPolicy[]> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/split-unit-policies/inherited-snapshot`,
    { method: 'POST' },
  )
}

export function fetchReferenceAcquisitionManifests(
  annotationSetId: string,
): Promise<ReferenceAcquisitionManifest[]> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/acquisition-manifests`,
  )
}

export function createFrozenTestManifest(
  annotationSetId: string,
): Promise<ReferenceAcquisitionManifest> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/frozen-test-manifest`,
    { method: 'POST' },
  )
}

export function fetchNextAcquisitionBlindItem(
  manifestId: string,
  annotator: string,
): Promise<BlindReferenceQueueItem | null> {
  return request(
    `/api/reference-acquisition-manifests/${encodeURIComponent(manifestId)}/blind-queue/next?annotator=${encodeURIComponent(annotator)}`,
  )
}

export function fetchReferenceDriftProtocols(
  annotationSetId: string,
): Promise<ReferenceDriftProtocolItem[]> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/reference-drift-protocols`,
  )
}

export function createReferenceDriftProtocol(
  annotationSetId: string,
  payload: {
    original_slot: 'A' | 'B' | 'FINAL'
    sample_size: number
    seed: string
    washout_period_seconds: number
    cadence_seconds: number
    first_repeat_after: string
    repeated_codebook_key?: string | null
    repeated_codebook_version?: string | null
  },
): Promise<ReferenceDriftProtocolItem> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/reference-drift-protocols`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
}

export function advanceReferenceDriftProtocol(
  protocolId: string,
): Promise<Record<string, unknown>> {
  return request(
    `/api/reference-drift-protocols/${encodeURIComponent(protocolId)}/advance`,
    { method: 'POST' },
  )
}

export function recordMissedReferenceDriftChecks(
  protocolId: string,
): Promise<{ created: number; check_ids: string[]; eligibility_status: string | null }> {
  return request(
    `/api/reference-drift-protocols/${encodeURIComponent(protocolId)}/missed-checks`,
    { method: 'POST' },
  )
}

export function fetchNextBlindReferenceItem(
  annotationSetId: string,
  annotator: string,
): Promise<BlindReferenceQueueItem | null> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/blind-queue/next?annotator=${encodeURIComponent(annotator)}`,
  )
}

export function fetchChronologicalManifests(
  annotationSetId: string,
): Promise<ChronologicalEvaluationManifestItem[]> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/chronological-manifests`,
  )
}

export function createChronologicalManifest(
  annotationSetId: string,
  analysisRunId: string,
  payload: {
    split_policy_ids: string[]
    slices: Array<{ key: string; start_at: string; end_at: string }>
    minimum_support: Record<string, unknown>
    evaluation_splits: Array<'train' | 'development' | 'test'>
    uncertainty_procedure: Record<string, unknown>
    operating_policy?: Record<string, unknown>
  },
): Promise<ChronologicalEvaluationManifestItem> {
  return request(
    `/api/annotation-sets/${encodeURIComponent(annotationSetId)}/evaluations/${encodeURIComponent(analysisRunId)}/chronological-manifests`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
}

export function evaluateChronologicalManifest(
  manifestId: string,
): Promise<Record<string, unknown>> {
  return request(
    `/api/chronological-evaluation-manifests/${encodeURIComponent(manifestId)}/evaluate`,
    { method: 'POST' },
  )
}

export function fetchExcludedPeople(signal?: AbortSignal): Promise<ExcludedPerson[]> {
  return request('/api/excluded-people', signal ? { signal } : undefined)
}

export async function addExcludedPerson(payload: {
  participant_id?: string
  external_id?: string
}): Promise<ExcludedPersonAddResult> {
  const response = await fetch('/api/excluded-people', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrConflict(response)
}

export async function deleteExcludedPerson(personId: string): Promise<void> {
  const response = await fetch(`/api/excluded-people/${encodeURIComponent(personId)}`, {
    method: 'DELETE',
  })
  if (response.status === 204) return
  await parseJsonOrConflict(response)
}

export function fetchExcludedPersonPlaces(
  personId: string,
  signal?: AbortSignal,
): Promise<ExcludedPersonPlaces> {
  return request(
    `/api/excluded-people/${encodeURIComponent(personId)}/places`,
    signal ? { signal } : undefined,
  )
}

export function markExcludedPersonChecked(
  personId: string,
  corpusId: string,
): Promise<ExcludedPersonPlaces> {
  return request(`/api/excluded-people/${encodeURIComponent(personId)}/checked`, {
    method: 'POST',
    body: JSON.stringify({ corpus_id: corpusId }),
  })
}

export class AssistantRequestError extends Error {
  code: string
  status: number
  suggestedIgnored: OwnerPersonRead[]

  constructor(message: string, status: number, code = '', suggestedIgnored: OwnerPersonRead[] = []) {
    super(message)
    this.name = 'AssistantRequestError'
    this.code = code
    this.status = status
    this.suggestedIgnored = suggestedIgnored
  }
}

function assistantBase(corpusId: string): string {
  return `/api/corpora/${encodeURIComponent(corpusId)}/assistant`
}

function readSuggestedIgnored(detail: unknown): OwnerPersonRead[] {
  if (!detail || typeof detail !== 'object' || !('suggested_ignored' in detail)) return []
  const rows = (detail as { suggested_ignored?: unknown }).suggested_ignored
  if (!Array.isArray(rows)) return []
  return rows.filter(
    (row): row is OwnerPersonRead =>
      Boolean(row) &&
      typeof row === 'object' &&
      typeof (row as OwnerPersonRead).participant_id === 'string' &&
      typeof (row as OwnerPersonRead).display_name === 'string',
  )
}

async function assistantRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (typeof init?.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(url, init ? { ...init, headers } : undefined)
  if (response.status === 204) return undefined as T
  if (!response.ok) {
    let message = `HTTP ${response.status}`
    let code = ''
    let suggestedIgnored: OwnerPersonRead[] = []
    try {
      const parsed = (await response.json()) as {
        detail?:
          | { code?: string; message?: string; suggested_ignored?: unknown }
          | string
          | Array<{ loc?: Array<string | number>; msg?: string }>
      }
      if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
        const formatted = parsed.detail
          .map((item) => {
            const loc = Array.isArray(item.loc) ? item.loc.join('.') : ''
            const msg = typeof item.msg === 'string' ? item.msg : ''
            return loc && msg ? `${loc}: ${msg}` : msg || loc
          })
          .filter(Boolean)
          .join('; ')
        if (formatted) message = formatted
      } else if (parsed.detail && typeof parsed.detail === 'object' && !Array.isArray(parsed.detail)) {
        if (typeof parsed.detail.message === 'string' && parsed.detail.message) {
          message = parsed.detail.message
        }
        if (typeof parsed.detail.code === 'string') code = parsed.detail.code
        suggestedIgnored = readSuggestedIgnored(parsed.detail)
      } else if (typeof parsed.detail === 'string') {
        message = parsed.detail
      }
    } catch {
      const text = await response.text().catch(() => '')
      if (text) message = text
    }
    throw new AssistantRequestError(message, response.status, code, suggestedIgnored)
  }
  return response.json() as Promise<T>
}

export async function fetchOwnerProfile(
  corpusId: string,
  signal?: AbortSignal,
): Promise<OwnerProfileLookup> {
  try {
    const profile = await assistantRequest<OwnerProfileRead>(
      `${assistantBase(corpusId)}/profile`,
      signal ? { signal } : undefined,
    )
    return { kind: 'ready', profile }
  } catch (error) {
    if (error instanceof AssistantRequestError && error.code === 'assistant_profile_missing') {
      return { kind: 'missing', suggested_ignored: error.suggestedIgnored }
    }
    throw error
  }
}

export function saveOwnerProfile(
  corpusId: string,
  payload: OwnerProfileWrite,
): Promise<OwnerProfileRead> {
  return assistantRequest(`${assistantBase(corpusId)}/profile`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function deleteOwnerProfile(corpusId: string): Promise<void> {
  return assistantRequest(`${assistantBase(corpusId)}/profile`, { method: 'DELETE' })
}

export function copyOwnerAssistant(corpusId: string, oldCorpusId: string): Promise<OwnerCopyRead> {
  return assistantRequest(`${assistantBase(corpusId)}/copy-from`, {
    method: 'POST',
    body: JSON.stringify({ old_corpus_id: oldCorpusId }),
  })
}

export function fetchOwnerReport(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<OwnerReportRead> {
  const suffix = snapshotId ? `?snapshot_id=${encodeURIComponent(snapshotId)}` : ''
  return assistantRequest(`${assistantBase(corpusId)}/report${suffix}`, signal ? { signal } : undefined)
}

export function fetchOwnerGoals(corpusId: string, signal?: AbortSignal): Promise<OwnerGoalRead[]> {
  return assistantRequest(`${assistantBase(corpusId)}/goals`, signal ? { signal } : undefined)
}

export function createOwnerGoal(
  corpusId: string,
  payload: { kind: OwnerGoalKind; text?: string | null },
): Promise<OwnerGoalRead> {
  return assistantRequest(`${assistantBase(corpusId)}/goals`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function closeOwnerGoal(corpusId: string, goalId: string): Promise<OwnerGoalRead> {
  return assistantRequest(`${assistantBase(corpusId)}/goals/${encodeURIComponent(goalId)}`, {
    method: 'PATCH',
    body: JSON.stringify({ status: 'closed' }),
  })
}

export function planOwnerSteps(
  corpusId: string,
  payload: { goal_id: string; snapshot_id?: string | null; shared_work_text?: string | null },
): Promise<OwnerStepRead[]> {
  return assistantRequest(`${assistantBase(corpusId)}/steps/plan`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchOwnerSteps(
  corpusId: string,
  limit = 30,
  signal?: AbortSignal,
): Promise<OwnerStepRead[]> {
  return assistantRequest(
    `${assistantBase(corpusId)}/steps?limit=${encodeURIComponent(String(limit))}`,
    signal ? { signal } : undefined,
  )
}

export function updateOwnerStep(
  corpusId: string,
  stepId: string,
  payload: OwnerStepUpdate,
): Promise<OwnerStepRead> {
  return assistantRequest(`${assistantBase(corpusId)}/steps/${encodeURIComponent(stepId)}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}
