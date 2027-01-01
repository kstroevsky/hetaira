/** Typed HTTP client for participant-profile, psych, CPIE, multiplex, and culture routes.
 *
 * Paths and payloads match `api_profiles.py` / `api_psych.py`. Default reads never
 * send ranking query keys and never put chat text into URLs.
 */

import { requestJson } from './httpClient'

const RANKING_QUERY_KEYS = new Set([
  'sort',
  'order',
  'rank',
  'ranking',
  'sort_by',
  'order_by',
  'rank_by',
])

export const FACT_DOMAINS = [
  'identity',
  'work',
  'interest',
  'health',
  'substance',
  'relation',
  'faith',
  'politics',
  'lore',
] as const

export type FactDomain = (typeof FACT_DOMAINS)[number]
export type FactProvenance = 'self_disclosed' | 'peer_attributed'
export type CpieResolveKind = 'member' | 'nil' | 'ambiguous' | 'reject'
export type FactReviewAction = 'confirm' | 'reject' | 'expire' | 'supersede' | 'note'
export type PsychInstrument = 'bfi2_ru' | 'hexaco_ru' | 'pvq_ru' | 'pvqrr_ru' | 'ipip50_ru'
export type MultiplexLayer = 'reply' | 'copresence' | 'reaction' | 'talk_about' | 'stance'

export type EvidenceSpan = {
  message_id: string
  revision_id?: string | null
  span_start?: number
  span_end?: number
}

export type ProfileRunCreate = {
  snapshot_id: string
  owner_participant_id?: string | null
}

export type ProfileRunRead = {
  id: string
  corpus_id: string
  snapshot_id: string
  rules_version?: string | null
  config_hash?: string | null
  status: string
  summary?: Record<string, unknown> | null
  error_code?: string | null
}

export type ProfileRunsList = {
  corpus_id: string
  snapshot_id: string | null
  latest: ProfileRunRead | null
  runs: ProfileRunRead[]
}

export type ProfileSettings = {
  corpus_id: string
  participant_id: string
  profile_off: boolean
  local_portrait_llm: boolean
}

export type ProfileSettingsUpdate = {
  profile_off?: boolean
  local_portrait_llm?: boolean
}

export type PersonMeasure = {
  participant_id: string
  measure: string
  period: string
  value: number | null
  low: number | null
  high: number | null
  cases: number | null
  days: number | null
  reliability: number | null
  state: string
  word: string | null
  group_median: number | null
  group_q1: number | null
  group_q3: number | null
  group_people: number | null
  differs: boolean | null
  evidence: unknown
  counter: unknown
}

export type PersonFinding = {
  id: string
  participant_id: string
  kind: string
  subject_key: string
  payload: Record<string, unknown> | null
  state: string
  evidence: unknown
  counter: unknown
}

export type PersonProfileRead = {
  corpus_id: string
  snapshot_id: string
  participant_id: string
  run_id?: string
  profile_off: boolean
  reason?: string | null
  state?: string | null
  measures: PersonMeasure[]
  findings: PersonFinding[]
  facts?: number
  compare_with?: string
  compare_profile_off?: boolean
  compare_reserved?: boolean
}

export type ProfileCorrectionCreate = {
  kind: string
  subject_key: string
  action: string
  made_by: string
  note?: string | null
}

export type ProfileCorrectionRead = {
  id: string
  corpus_id: string
  participant_id: string
  kind: string
  subject_key: string
  action: string
  note: string | null
  made_by: string
}

export type ProfileF2Create = {
  generate_trials?: boolean
  with_topics?: boolean
}

export type RecognitionCandidate = {
  candidate_id: string
  lines: string[]
}

export type RecognitionTrial = {
  id: string
  corpus_id: string
  snapshot_id: string
  run_id: string
  state: string
  with_topics: boolean
  candidates: { with_topics: boolean; options: RecognitionCandidate[] } | null
  participant_id?: string
  chosen_id?: string
  correct?: boolean
}

export type RecognitionTrialsList = {
  corpus_id: string
  snapshot_id: string
  trials: RecognitionTrial[]
}

export type RecognitionSubmit = {
  snapshot_id: string
  chosen_id: string
}

export type RecognitionInterval = {
  low: number | null
  high: number | null
}

export type RecognitionAccuracyRead = {
  n_correct: number | null
  n_total: number | null
  accuracy: number | null
  point_estimate: number | null
  meets_threshold: boolean | null
  rounds_finished: boolean
  wilson_95: RecognitionInterval | null
  clopper_pearson_95: RecognitionInterval | null
  threshold?: { correct: number; total: number } | null
}

export type RecognitionAccuracyEnvelope = {
  corpus_id: string
  snapshot_id: string
  run_id: string
  trials: RecognitionTrial[]
  recognition_accuracy?: RecognitionAccuracyRead
}

export type FactClaim = {
  id: string
  provenance: FactProvenance | string
  speaker_id: string
  target_id: string
  message_id: string
  revision_id: string
  span_start: number
  span_end: number
  domain: string
  slot: string
  thing_norm: string
  modality: string
  polarity: string
  speech_act: string | null
  state: string
  rule: string
  review_action?: string
  review_note?: string | null
  resolution_method?: string
}

export type FactTrack = {
  heading: string
  participant_id: string
  provenance?: string
  profile_off?: boolean
  reason: string | null
  public_safe_view?: boolean
  hours_visible?: boolean
  items: FactClaim[]
}

export type ReconciliationItem = {
  id: string
  domain: string
  slot: string
  thing_norm: string
  state: string
  self_claim_ids: string[]
  peer_claim_ids: string[]
  independent_peer_sources: number
}

export type FactsRead = {
  corpus_id: string
  snapshot_id: string
  participant_id: string
  track_a: FactTrack
  track_b: FactTrack
  reconciliation: {
    heading: string
    participant_id: string
    reason: string | null
    items: ReconciliationItem[]
  }
  items?: FactClaim[]
  provenance?: string
}

export type FactReviewQueueItem = {
  claim_table: 'self' | 'peer'
  claim_id: string
  provenance: string
  target_id: string
  speaker_id: string
  domain: string
  slot: string
  thing_norm: string
  state: string
  message_id: string
  revision_id: string
  span_start: number
  span_end: number
}

export type FactReviewCreate = {
  snapshot_id: string
  claim_table: 'self' | 'peer'
  claim_id: string
  action: FactReviewAction
  note?: string | null
}

export type VisibilityPolicy = {
  corpus_id: string
  domains_visible: Record<string, boolean>
  public_safe_view: boolean
  hours_visible: boolean
  local_schema_extract: boolean
  updated_at?: string | null
}

export type VisibilityPolicyUpdate = {
  domains_visible?: Record<string, boolean>
  public_safe_view?: boolean
  hours_visible?: boolean
  local_schema_extract?: boolean
}

export type CommunityAttribute = {
  id: string
  measure: string
  period: string
  value: number | null
  low: number | null
  high: number | null
  cases: number | null
  days: number | null
  state: string
  payload: Record<string, unknown> | null
  evidence: unknown
  counter: unknown
}

export type CommunityAttributesRead = {
  corpus_id: string
  snapshot_id: string
  participant_id: string
  profile_off?: boolean
  reason?: string | null
  items: CommunityAttribute[]
}

export type StoryItem = {
  kind: string
  dates: string[]
  links: string[]
  evidence: EvidenceSpan[]
  state: string
}

export type StoriesRead = {
  participant_id: string
  canonical_id?: string
  reason: string | null
  pairs?: unknown[]
  path?: Record<string, unknown>
  contributions?: unknown[]
  stories: StoryItem[]
  findings?: unknown[]
  own_days?: number
  unresolved_excluded?: boolean
  profile_off?: boolean
}

export type NarrativeSentence = {
  template_id?: string
  text: string
  finding_id?: string
  evidence: EvidenceSpan[]
  section?: string
}

export type NarrativePortraitRead = {
  participant_id: string
  mode: string
  reason?: string | null
  state?: string
  local_portrait_llm?: boolean
  template_count?: number
  sentences: NarrativeSentence[]
  lab_in_narrative_portraits?: boolean
  suppressed_barnum_count?: number | null
}

export type PinFindingCreate = {
  snapshot_id: string
  source_kind: 'tone_claim' | 'profile_finding' | 'challenge_packet'
  source_id: string
  title: string
  summary?: string | null
  existing_investigation_id?: string | null
}

export type PinFindingRead = {
  investigation?: Record<string, unknown>
  interpretation?: Record<string, unknown>
  evidence_set?: Record<string, unknown>
  source_kind?: string
  source_id?: string
  original_investigation_id?: string
}

export type CpieRunCreate = { snapshot_id: string }

export type DisambiguationQueueItem = {
  id: string
  surface_nfc: string
  speaker_id: string
  mention_count: number
  entropy: number
  leverage: number
  status: string
  decided_kind: string | null
  decided_target_id: string | null
}

export type CpieResolveCreate = {
  snapshot_id: string
  kind: CpieResolveKind
  target_id?: string | null
  actor?: string
  reason?: string | null
}

export type AliasDiscovery = {
  id: string
  surface_nfc: string
  proposed_participant_id: string
  miner: string
  day_count: number
  status: string
}

export type MergeCandidate = {
  id: string
  participant_a_id: string
  participant_b_id: string
  score: number
  status: string
}

export type CpieAliasMergeAction = 'confirm' | 'reject'

export type CpieAliasResolved = {
  corpus_id: string
  id: string
  status: string
  surface_nfc?: string
  kind: 'alias'
}

export type CpieMergeResolved = {
  corpus_id: string
  id: string
  status: string
  kind: 'merge'
}

export type NilCluster = {
  id: string
  nil_kind: string
  label_nfc: string
  speaker_id: string | null
}

export type MultiplexRunCreate = { snapshot_id: string }

export type MultiplexEdge = {
  id: string
  src_id: string
  dst_id: string
  layer: MultiplexLayer | string
  weight: number
  n_events: number
  n_days: number
  unresolved_mass: number | null
  sign: number | null
  sign_basis: string | null
  state: string
}

export type MultiplexRoleSignature = {
  id: string
  participant_id: string
  signature_key: string
  value: number | null
  low: number | null
  high: number | null
  days: number | null
  state: string
  evidence: Record<string, unknown> | null
  counter: Record<string, unknown> | null
}

export type CultureRunCreate = {
  snapshot_id: string
  declared_events?: Record<string, unknown>[] | null
}

export type CultureNormEventCreate = {
  snapshot_id: string
  talk_id: string
  behaviour_key?: string
  t0_day?: number | null
  pattern_hits?: number | null
}

export type PhraseLineage = {
  id: string
  phrase_key: string
  variant_keys: string[]
  origin_message_id: string | null
  origin_revision_id: string | null
  origin_span_start: number | null
  origin_span_end: number | null
  origin_participant_id: string | null
  state_lifecycle: string
  peak_day: number | null
  evidence: Record<string, unknown>
}

export type LoreMoment = {
  id: string
  message_id: string
  revision_id: string
  talk_id: string | null
  lore_score: number
  backref_count: number
  state: string
  evidence: Record<string, unknown>
}

export type NormItsCard = {
  id: string
  talk_id: string
  t0_day: number
  pattern_hits: number
  speaker_count: number
  behaviour_key: string
  state: string
  visible_speakers: string[]
  causal_claim: boolean
  wording: string
  competing_explanations: string[]
  its?: {
    beta_pre_slope: number | null
    beta_level: number | null
    beta_slope: number | null
    se_pre_slope: number | null
    se_level: number | null
    se_slope: number | null
    low: number | null
    high: number | null
    low_slope: number | null
    high_slope: number | null
    placebo_p: number | null
    kitagawa_within: number | null
    kitagawa_mix: number | null
    manski_low: number | null
    manski_high: number | null
    matched_cohort_delta: number | null
    missingness: unknown
    state: string
  }
}

export type PsychSettings = {
  corpus_id: string
  tier2_on: boolean
  llm_act_coding_on: boolean
  moral_discourse_others_on: boolean
}

export type PsychSettingsUpdate = {
  tier2_on?: boolean | null
  llm_act_coding_on?: boolean | null
  moral_discourse_others_on?: boolean | null
}

export type PsychRunCreate = { snapshot_id: string }

export type PsychRunRead = {
  id: string
  corpus_id: string
  snapshot_id: string
  profile_run_id?: string | null
  rules_version?: string | null
  lexicon_version?: string | null
  status: string
  summary?: Record<string, unknown> | null
  config_hash?: string | null
}

export type PsychDensityRow = {
  family_id: string
  tier?: number | null
  mu_raw?: number | null
  mu_eb?: number | null
  mu_mean?: number | null
  sigma?: number | null
  iqr?: number | null
  skew?: number | null
  peak_hi?: number | null
  peak_lo?: number | null
  low?: number | null
  high?: number | null
  days?: number | null
  cases?: number | null
  reliability?: number | null
  shrink_weight?: number | null
  state?: string | null
  evidence?: unknown[]
  counter?: unknown[]
}

export type PsychCapsRow = {
  act_id: string
  situation_kind?: string | null
  situation_key?: string | null
  p1?: number | null
  p0?: number | null
  e?: number | null
  T?: number | null
  p_value?: number | null
  days_in?: number | null
  days_out?: number | null
  half_agree?: boolean | null
  state?: string | null
}

export type PsychIpcPerson = {
  agency?: number | null
  communion?: number | null
  agency_low?: number | null
  agency_high?: number | null
  communion_low?: number | null
  communion_high?: number | null
  theta?: number | null
  theta_low?: number | null
  theta_high?: number | null
  octant?: string | null
  wedge_octants?: string[] | null
  days?: number | null
  partners?: number | null
  state?: string | null
}

export type PsychDiscourseCount = {
  scheme: string
  label: string
  messages?: number | null
  days?: number | null
  low?: number | null
  high?: number | null
  state?: string | null
}

export type PsychDiscourseHit = {
  message_id: string
  revision_id: string
  span_start: number
  span_end: number
  scheme: string
  label: string
  source?: string | null
  day?: number | null
}

export type PsychTier1Read = {
  corpus_id: string
  snapshot_id: string
  participant_id: string
  run_id?: string | null
  profile_off?: boolean | null
  reason?: string | null
  state?: string | null
  density: PsychDensityRow[]
  caps: PsychCapsRow[]
  ipc: PsychIpcPerson | null
  ipc_pairs: Record<string, unknown>[]
  discourse: PsychDiscourseCount[]
  discourse_hits: PsychDiscourseHit[]
  pairs: Record<string, unknown>[]
  lexicon_manifests: Record<string, unknown>[]
  day_observables?: number | null
  settings?: PsychSettings | null
}

export type PsychTier2Lens = {
  lens: string
  payload: Record<string, unknown>
  entropy?: number | null
  entropy_norm?: number | null
  state?: string | null
  badge?: string | null
}

export type PsychTier2Read = {
  corpus_id: string
  snapshot_id: string
  participant_id: string
  run_id?: string | null
  tier2_on: boolean
  state: string
  reason?: string | null
  lenses: PsychTier2Lens[]
  caveat?: string | null
}

export type PsychLoreTag = {
  message_id: string
  revision_id: string
  span_start: number
  span_end: number
  system: string
  tag: string
  attribution: string
  said_at?: string | null
  state?: string | null
}

export type PsychConsentCreate = {
  purpose?: string
  text_version?: string
  given_via?: string
}

export type PsychConsentRead = {
  id: string
  corpus_id: string
  participant_id: string
  purpose: string
  text_version: string
  given_via: string
  withdrawn_at: string | null
}

export type PsychConsentListItem = {
  id: string
  instrument: string
  granted_at: string | null
  withdrawn_at: string | null
  active: boolean
}

export type PsychConsentsList = {
  corpus_id: string
  participant_id: string
  items: PsychConsentListItem[]
  active_consent_id: string | null
}

export type PsychQuestionnaireCreate = {
  consent_id: string
  instrument: PsychInstrument
  answers: number[] | Record<string, number>
}

export type PsychQuestionnaireRead = {
  id: string
  consent_id?: string | null
  participant_id?: string | null
  instrument: string
  scores: Record<string, number>
  bands: Record<string, unknown>
  alpha_used?: number | null
}

export type PsychFrontierRunCreate = {
  snapshot_id: string
  n_boot?: number
  enforce_floors?: boolean
}

export type PsychIdiographicRead = {
  participant_id?: string | null
  run_id?: string | null
  reason?: string | null
  day_states: Array<{
    node_id: string
    day: number
    value: number | null
    n: number | null
    missing: boolean
  }>
  edges: Array<{
    network_kind: string
    from_node: string
    to_node: string
    weight: number | null
    boot_inclusion: number | null
    state: string | null
  }>
  loops: Array<{
    loop_hash: string
    node_cycle: string[] | string | null
    strength: number | null
    state: string | null
  }>
  items: unknown[]
  floor?: string | null
  missing_zero_imputed?: boolean | null
  caveat?: string | null
  causal?: boolean | null
  diagnosis?: boolean | null
}

export type PsychNarrativeRead = {
  participant_id: string
  reason?: string | null
  items: Array<{
    message_id: string
    revision_id: string
    span_start: number
    span_end: number
    redemption?: boolean | null
    contamination?: boolean | null
    agency?: boolean | null
    communion?: boolean | null
    exploratory?: boolean | null
    defensive_closure?: boolean | null
    state?: string | null
  }>
  trait_label?: null
}

export type PsychCopingRead = {
  participant_id: string
  reason?: string | null
  coding_source?: string | null
  competing: string[]
  items: Array<{
    message_id: string
    revision_id: string
    span_start: number
    span_end: number
    trigger_kind?: string | null
    family?: string | null
    window_id?: string | null
    state?: string | null
    competing: string[]
  }>
}

export type PsychFramingRead = {
  participant_id: string
  reason?: string | null
  items: Array<{
    message_id: string
    revision_id: string
    span_start: number
    span_end: number
    act_id?: string | null
    family?: string | null
    state?: string | null
  }>
}

export type PsychJohariRead = {
  participant_id: string
  reason?: string | null
  caveat?: string | null
  instrument?: boolean | null
  items: Array<{
    construct_key: string
    stream_a?: string | null
    stream_b?: string | null
    stream_c?: string | null
    quadrant?: string | null
    competing?: unknown[] | null
    evidence?: Record<string, unknown> | unknown[] | null
    state?: string | null
  }>
}

export type PsychIpcTurnsRead = {
  participant_id: string
  partner_id?: string | null
  reason?: string | null
  items: Array<{
    message_id: string
    revision_id?: string | null
    next_message_id: string
    next_revision_id?: string | null
    agency?: number | null
    communion?: number | null
    next_agency?: number | null
    next_communion?: number | null
    comp?: number | null
    anti_agency?: boolean | null
    damp?: boolean | null
    state?: string | null
  }>
  summary?: Record<string, unknown> | null
  matrix?: Record<string, unknown> | null
}

function encode(value: string): string {
  return encodeURIComponent(value)
}

function query(params: Record<string, string | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (RANKING_QUERY_KEYS.has(key.toLowerCase())) {
      throw new Error('sort_forbidden')
    }
    if (value !== undefined && value !== '') search.set(key, value)
  }
  const encoded = search.toString()
  return encoded ? `?${encoded}` : ''
}

const PROFILE_ERROR_RU: Record<string, string> = {
  profile_run_not_found: 'Профиль ещё не рассчитан.',
  psych_run_not_found: 'Наблюдаемый психопрофиль ещё не рассчитан.',
  run_not_found: 'Расчёт ещё не выполнен.',
  profile_off: 'Профиль участника скрыт.',
  excluded: 'Участник исключён из персональных наблюдений.',
  consent_required: 'Нужно согласие участника.',
  consent_not_found: 'Согласие не найдено.',
  participant_not_found: 'Участник не найден.',
  invalid_request: 'Запрос составлен неверно.',
  lab_disabled: 'Экспериментальная лаборатория выключена.',
  lab_submodule_disabled: 'Этот подмодуль лаборатории выключен.',
}

export function mapProfileErrorRu(error: unknown): string {
  const raw = error instanceof Error ? error.message : 'запрос не выполнен'
  if (PROFILE_ERROR_RU[raw]) return PROFILE_ERROR_RU[raw]
  if (raw.includes('Finding has no snapshot-pinned evidence spans')) {
    return 'У этого вывода нет привязанных к снимку фрагментов первоисточника.'
  }
  if (raw.includes('is suppressed in corpus')) {
    return 'Вывод скрыт настройками приватности или исключения участника.'
  }
  if (raw.includes('not found in corpus')) {
    return 'Вывод или объект не найден в этом корпусе.'
  }
  if (!raw || raw === 'запрос не выполнен' || /^HTTP \d+/.test(raw) || /^[a-z0-9_]+$/.test(raw)) {
    return 'Не удалось выполнить запрос.'
  }
  return raw
}

export function mapProfilePinErrorRu(error: unknown): string {
  const mapped = mapProfileErrorRu(error)
  if (/[A-Za-z]/.test(mapped) && !/[А-Яа-яЁё]/.test(mapped)) {
    return 'Не удалось закрепить вывод в исследовании.'
  }
  return mapped
}

export function isMissingRunError(error: unknown, code: string): boolean {
  return error instanceof Error && error.message === code
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const parsed = new URL(url, 'http://local.invalid')
  for (const key of parsed.searchParams.keys()) {
    if (RANKING_QUERY_KEYS.has(key.toLowerCase())) {
      throw new Error('sort_forbidden')
    }
  }
  return requestJson<T>(url, init, { trimStrings: false })
}

export const QUESTIONNAIRE_SPECS: Record<
  PsychInstrument,
  { itemCount: number; min: number; max: number; altItemCount?: number }
> = {
  bfi2_ru: { itemCount: 60, min: 1, max: 5 },
  hexaco_ru: { itemCount: 60, min: 1, max: 5, altItemCount: 100 },
  pvq_ru: { itemCount: 40, min: 1, max: 6 },
  pvqrr_ru: { itemCount: 57, min: 1, max: 6 },
  ipip50_ru: { itemCount: 50, min: 1, max: 5 },
}

export function createProfileRun(
  corpusId: string,
  payload: ProfileRunCreate,
): Promise<ProfileRunRead> {
  return request(`/api/corpora/${encode(corpusId)}/profile-runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function listProfileRuns(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<ProfileRunsList> {
  return request(
    `/api/corpora/${encode(corpusId)}/profile-runs${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPersonProfile(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  compareWith?: string,
  signal?: AbortSignal,
): Promise<PersonProfileRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/profile${query({
      snapshot_id: snapshotId,
      compare_with: compareWith,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchProfileSettings(
  corpusId: string,
  participantId: string,
  signal?: AbortSignal,
): Promise<ProfileSettings> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/profile-settings`,
    signal ? { signal } : undefined,
  )
}

export function putScopedProfileSettings(
  corpusId: string,
  participantId: string,
  payload: ProfileSettingsUpdate,
): Promise<ProfileSettings> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/profile-settings`,
    { method: 'PUT', body: JSON.stringify(payload) },
  )
}

export function createProfileCorrection(
  corpusId: string,
  participantId: string,
  payload: ProfileCorrectionCreate,
): Promise<ProfileCorrectionRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/profile-corrections`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function runProfileF2(
  corpusId: string,
  runId: string,
  payload?: ProfileF2Create,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/profile-runs/${encode(runId)}/f2`, {
    method: 'POST',
    body: JSON.stringify(payload ?? {}),
  })
}

export function listRecognitionTrials(
  corpusId: string,
  snapshotId: string,
  runId?: string,
  signal?: AbortSignal,
): Promise<RecognitionTrialsList> {
  return request(
    `/api/corpora/${encode(corpusId)}/recognition-trials${query({
      snapshot_id: snapshotId,
      run_id: runId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function submitRecognitionTrial(
  corpusId: string,
  trialId: string,
  payload: RecognitionSubmit,
): Promise<RecognitionTrial> {
  return request(
    `/api/corpora/${encode(corpusId)}/recognition-trials/${encode(trialId)}/submit`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

const EMPTY_RECOGNITION_ACCURACY: RecognitionAccuracyRead = {
  n_correct: null,
  n_total: null,
  accuracy: null,
  point_estimate: null,
  meets_threshold: null,
  rounds_finished: false,
  wilson_95: { low: null, high: null },
  clopper_pearson_95: { low: null, high: null },
}

function asRecognitionAccuracy(value: unknown): RecognitionAccuracyRead | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const row = value as Record<string, unknown>
  return {
    n_correct: typeof row.n_correct === 'number' ? row.n_correct : null,
    n_total: typeof row.n_total === 'number' ? row.n_total : null,
    accuracy: typeof row.accuracy === 'number' ? row.accuracy : null,
    point_estimate: typeof row.point_estimate === 'number' ? row.point_estimate : null,
    meets_threshold: typeof row.meets_threshold === 'boolean' ? row.meets_threshold : null,
    rounds_finished: row.rounds_finished === true,
    wilson_95:
      row.wilson_95 && typeof row.wilson_95 === 'object' && !Array.isArray(row.wilson_95)
        ? {
            low:
              typeof (row.wilson_95 as RecognitionInterval).low === 'number'
                ? (row.wilson_95 as RecognitionInterval).low
                : null,
            high:
              typeof (row.wilson_95 as RecognitionInterval).high === 'number'
                ? (row.wilson_95 as RecognitionInterval).high
                : null,
          }
        : { low: null, high: null },
    clopper_pearson_95:
      row.clopper_pearson_95 &&
      typeof row.clopper_pearson_95 === 'object' &&
      !Array.isArray(row.clopper_pearson_95)
        ? {
            low:
              typeof (row.clopper_pearson_95 as RecognitionInterval).low === 'number'
                ? (row.clopper_pearson_95 as RecognitionInterval).low
                : null,
            high:
              typeof (row.clopper_pearson_95 as RecognitionInterval).high === 'number'
                ? (row.clopper_pearson_95 as RecognitionInterval).high
                : null,
          }
        : { low: null, high: null },
    threshold:
      row.threshold && typeof row.threshold === 'object' && !Array.isArray(row.threshold)
        ? {
            correct:
              typeof (row.threshold as { correct?: unknown }).correct === 'number'
                ? (row.threshold as { correct: number }).correct
                : 0,
            total:
              typeof (row.threshold as { total?: unknown }).total === 'number'
                ? (row.threshold as { total: number }).total
                : 0,
          }
        : null,
  }
}

/** Live GET `/recognition` requires snapshot_id and run_id; accuracy is nested and blinded until both rounds finish. */
export async function fetchRecognitionAccuracy(
  corpusId: string,
  snapshotId?: string,
  runId?: string,
  signal?: AbortSignal,
): Promise<RecognitionAccuracyRead> {
  const body = await request<RecognitionAccuracyEnvelope>(
    `/api/corpora/${encode(corpusId)}/recognition${query({
      snapshot_id: snapshotId,
      run_id: runId,
    })}`,
    signal ? { signal } : undefined,
  )
  return asRecognitionAccuracy(body.recognition_accuracy) ?? EMPTY_RECOGNITION_ACCURACY
}

export function pinProfileFinding(
  corpusId: string,
  payload: Omit<PinFindingCreate, 'source_kind'> & { source_kind?: 'profile_finding' },
): Promise<PinFindingRead> {
  return request(`/api/corpora/${encode(corpusId)}/investigations/pin-finding`, {
    method: 'POST',
    body: JSON.stringify({
      ...payload,
      source_kind: 'profile_finding',
    }),
  })
}

export function createProfileFactRun(
  corpusId: string,
  snapshotId: string,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/profile-fact-runs`, {
    method: 'POST',
    body: JSON.stringify({ snapshot_id: snapshotId }),
  })
}

export function fetchPersonFacts(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  provenance?: FactProvenance,
  signal?: AbortSignal,
): Promise<FactsRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/facts${query({
      snapshot_id: snapshotId,
      provenance,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchFactReviewQueue(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: FactReviewQueueItem[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/profile-facts/review-queue${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function createFactReview(
  corpusId: string,
  payload: FactReviewCreate,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/profile-facts/reviews`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchVisibilityPolicy(
  corpusId: string,
  signal?: AbortSignal,
): Promise<VisibilityPolicy> {
  return request(
    `/api/corpora/${encode(corpusId)}/visibility-policy`,
    signal ? { signal } : undefined,
  )
}

export function putVisibilityPolicy(
  corpusId: string,
  payload: VisibilityPolicyUpdate,
): Promise<VisibilityPolicy> {
  return request(`/api/corpora/${encode(corpusId)}/visibility-policy`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function fetchCommunityAttributes(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<CommunityAttributesRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/community-attributes${query(
      { snapshot_id: snapshotId },
    )}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPersonStories(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<StoriesRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/stories${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchNarrativePortrait(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<NarrativePortraitRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/narrative-portrait${query(
      { snapshot_id: snapshotId },
    )}`,
    signal ? { signal } : undefined,
  )
}

export function createCpieRun(
  corpusId: string,
  snapshotId: string,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/cpie/runs`, {
    method: 'POST',
    body: JSON.stringify({ snapshot_id: snapshotId }),
  })
}

export function fetchDisambiguationQueue(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: DisambiguationQueueItem[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/cpie/disambiguation-queue${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function resolveDisambiguationItem(
  corpusId: string,
  itemId: string,
  payload: CpieResolveCreate,
): Promise<Record<string, unknown>> {
  return request(
    `/api/corpora/${encode(corpusId)}/cpie/disambiguation-queue/${encode(itemId)}/resolve`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function fetchAliasDiscoveries(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: AliasDiscovery[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/cpie/alias-discoveries${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchMergeCandidates(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: MergeCandidate[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/cpie/merge-candidates${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchNilClusters(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: NilCluster[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/cpie/nil-clusters${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function resolveCpieAlias(
  corpusId: string,
  discoveryId: string,
  action: CpieAliasMergeAction,
): Promise<CpieAliasResolved> {
  return request(`/api/corpora/${encode(corpusId)}/cpie/aliases/${encode(discoveryId)}/resolve`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
}

export function resolveCpieMerge(
  corpusId: string,
  proposalId: string,
  action: CpieAliasMergeAction,
): Promise<CpieMergeResolved> {
  return request(`/api/corpora/${encode(corpusId)}/cpie/merges/${encode(proposalId)}/resolve`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
}

export function createMultiplexRun(
  corpusId: string,
  snapshotId: string,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/multiplex/runs`, {
    method: 'POST',
    body: JSON.stringify({ snapshot_id: snapshotId }),
  })
}

export function fetchMultiplexEdges(
  corpusId: string,
  snapshotId: string,
  participantId?: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: MultiplexEdge[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/multiplex/edges${query({
      snapshot_id: snapshotId,
      participant_id: participantId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchMultiplexRoleSignatures(
  corpusId: string,
  snapshotId: string,
  participantId?: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: MultiplexRoleSignature[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/multiplex/role-signatures${query({
      snapshot_id: snapshotId,
      participant_id: participantId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function createCultureRun(
  corpusId: string,
  payload: CultureRunCreate,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/culture/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchCultureLineages(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: PhraseLineage[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/culture/lineages${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchCultureLore(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: LoreMoment[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/culture/lore${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function createCultureNormEvent(
  corpusId: string,
  payload: CultureNormEventCreate,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/culture/norm-events`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchCultureNormIts(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; items: NormItsCard[] }> {
  return request(
    `/api/corpora/${encode(corpusId)}/culture/norm-its${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychSettings(
  corpusId: string,
  signal?: AbortSignal,
): Promise<PsychSettings> {
  return request(
    `/api/corpora/${encode(corpusId)}/psych/settings`,
    signal ? { signal } : undefined,
  )
}

export function putPsychSettings(
  corpusId: string,
  payload: PsychSettingsUpdate,
): Promise<PsychSettings> {
  return request(`/api/corpora/${encode(corpusId)}/psych/settings`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function createPsychRun(corpusId: string, snapshotId: string): Promise<PsychRunRead> {
  return request(`/api/corpora/${encode(corpusId)}/psych-runs`, {
    method: 'POST',
    body: JSON.stringify({ snapshot_id: snapshotId }),
  })
}

export function fetchPsychRun(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychRunRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/psych-runs${query({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychTier1(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychTier1Read> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychTier2(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychTier2Read> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/tier2${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychLore(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{
  corpus_id: string
  snapshot_id: string
  participant_id: string
  run_id?: string | null
  reason?: string | null
  items: PsychLoreTag[]
}> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/lore${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function listPsychConsents(
  corpusId: string,
  participantId: string,
  signal?: AbortSignal,
): Promise<PsychConsentsList> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/consents`,
    signal ? { signal } : undefined,
  )
}

export function createPsychConsent(
  corpusId: string,
  participantId: string,
  payload?: PsychConsentCreate,
): Promise<PsychConsentRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/consents`,
    { method: 'POST', body: JSON.stringify(payload ?? {}) },
  )
}

export function withdrawPsychConsent(
  corpusId: string,
  consentId: string,
): Promise<{ id: string; withdrawn_at: string | null; suppressed: boolean }> {
  return request(`/api/corpora/${encode(corpusId)}/consents/${encode(consentId)}/withdraw`, {
    method: 'POST',
  })
}

export function createPsychQuestionnaire(
  corpusId: string,
  participantId: string,
  payload: PsychQuestionnaireCreate,
): Promise<PsychQuestionnaireRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/questionnaires`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function fetchPsychQuestionnaires(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<{
  corpus_id: string
  participant_id: string
  reason?: string | null
  items: PsychQuestionnaireRead[]
}> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/questionnaires${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function createPsychFrontierRun(
  corpusId: string,
  payload: PsychFrontierRunCreate,
): Promise<Record<string, unknown>> {
  return request(`/api/corpora/${encode(corpusId)}/psych/frontier/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchPsychIdiographic(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychIdiographicRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/idiographic${query(
      { snapshot_id: snapshotId },
    )}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychNarrative(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychNarrativeRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/narrative${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychCoping(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychCopingRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/coping${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychFraming(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychFramingRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/framing${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychJohari(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<PsychJohariRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/johari${query({
      snapshot_id: snapshotId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function fetchPsychIpcTurns(
  corpusId: string,
  participantId: string,
  snapshotId: string,
  partnerId: string,
  signal?: AbortSignal,
): Promise<PsychIpcTurnsRead> {
  return request(
    `/api/corpora/${encode(corpusId)}/participants/${encode(participantId)}/psych/ipc-turns${query({
      snapshot_id: snapshotId,
      partner_id: partnerId,
    })}`,
    signal ? { signal } : undefined,
  )
}
