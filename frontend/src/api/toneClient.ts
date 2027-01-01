/** Typed Chat-Tone and Anti-Barnum HTTP client. snapshot_id is always explicit. */

import { readErrorMessage, requestJson } from './httpClient'

export type ToneCodepointSpan = {
  message_id: string
  revision_id: string
  start_codepoint: number
  end_codepoint: number
}

export type ToneEnvelope = {
  corpus_id: string
  snapshot_id: string
  message_badges: unknown[]
  form01?: {
    badge: null
    allowed: false
    reason?: string
    form?: string
  }
}

export type ToneCensusShare = {
  primary_median: number | null
  primary_p05: number | null
  primary_p95: number | null
  primary_low?: number | null
  primary_high?: number | null
  secondary_median?: number | null
  manski_lower: number | null
  manski_upper: number | null
  unresolved_share?: number | null
  material_unresolved?: boolean
  unresolved_material: boolean
  published?: boolean
  state?: string
  method?: string
  classify_and_count_used?: boolean
  part_share_allowed?: boolean
  source?: string
  primary_range?: number | null
  val02_verified?: boolean
  census_stage?: string
  display_cap_notice?: string | null
  capped_until_val02?: boolean
}

export type ToneDayCueCount = {
  activity_day: number
  messages: number
  cue_counts: Record<string, number>
}

export type ToneCueCounts = {
  days: ToneDayCueCount[]
  unit: string
  tone_share: null
  form: string
}

export type ToneVal02Fields = {
  val02_status?: string | null
  val02_positive_agreement?: number | null
  val02_n_repeats?: number | null
  val02_ready_at?: string | null
  val02_verified?: boolean
  census_stage?: string
  display_cap_notice?: string | null
  publish_state?: string
}

export type ToneOverview = ToneEnvelope &
  ToneVal02Fields & {
    census: ToneCensusShare
    cue_counts: ToneCueCounts
    coverage: { named: number; total: number }
    reading_count: number
  }

export type ToneCensusOverview = ToneEnvelope &
  ToneVal02Fields & {
    annotation_set_id: string | null
    cells: Record<string, { N: number; n: number; a: number; u: number }> | null
    share: ToneCensusShare | null
    reading_count: number
  }

export type ToneFactsBuildResult = ToneEnvelope & {
  status: string
  written?: number
  reused?: number
  hardware_tier?: string
  watermark_id?: string
}

export type ToneCensusShares = ToneEnvelope &
  ToneVal02Fields & {
    annotation_set_id: string
    cells: Record<string, { N: number; n: number; a: number; u: number }>
    share: ToneCensusShare
  }

export type ToneVal02ScheduleRequest = {
  snapshot_id: string
  source_set_id?: string | null
  sample_size?: number
  min_delay_days?: number
  seed?: string
}

export type ToneVal02ScheduleResult = {
  corpus_id: string
  snapshot_id: string
  annotation_set_id: string
  source_set_id: string
  protocol?: string
  sample_size?: number
  eligible_after?: string | null
  min_delay_days?: number
  already_scheduled?: boolean
  val02_status?: string | null
  val02_ready_at?: string | null
}

export type ToneCensusSetCreated = {
  corpus_id: string
  snapshot_id: string
  annotation_set_id: string
  name: string
  target_size: number
  status: string
  strategy?: string
}

export type ToneCensusSetItem = {
  id: string
  snapshot_id: string
  status: string
  reading_count: number
  created_at: string | null
}

export type ToneCensusSetsResponse = {
  corpus_id: string
  snapshot_id: string | null
  items: ToneCensusSetItem[]
  latest_set_id: string | null
}

export type ToneSignItem = {
  sign_key: string
  sign_kind: string
  uses: number
}

export type ToneSigns = ToneEnvelope & {
  items: ToneSignItem[]
}

export type ToneGloss = {
  id: string
  sign_key: string
  gloss: string
  participant_id: string | null
  evidence?: unknown
  supersedes_id: string | null
  status: string
  ironic_flag?: boolean
}

export type ToneDictionary = {
  corpus_id: string
  snapshot_id: string
  items: ToneGloss[]
}

export type ToneDictionaryWrite = {
  snapshot_id: string
  sign_key: string
  gloss: string
  evidence?: ToneCodepointSpan[]
  participant_id?: string | null
}

export type ToneDictionaryWritten = {
  id: string
  corpus_id: string
  snapshot_id: string
  sign_key: string
  gloss: string
  participant_id: string | null
  supersedes_id: string | null
  status: string
}

export type TonePhrases = ToneEnvelope & {
  catchphrases: unknown
  rituals: unknown
  stories: unknown
  lexical_lifecycle: unknown
}

export type ToneArcs = ToneEnvelope & {
  arcs: Array<Record<string, unknown>>
  before_after_transitions: Array<{ before_class: string; after_class: string; count: number }>
  message_count: number
  talk_count: number
  tone_share_per_day: null
  form: string
}

export type ToneFollowUps = ToneEnvelope & {
  form: string
  wording: string
  causal: boolean
  act_count: number
  estimand_1_descriptive: {
    after_class_counts: Record<string, number>
    answered_within_60: number
    никто_не_ответил: number
    unanswered_or_late: number
    reply_rate: number | null
    matched_controls: number
    control_answered_within_60: number
    note: string
  }
  estimand_2_uptake: {
    warmth_or_laughter_marked: number
    unmarked: number
    unresolved: number
    manski: {
      manski_lower: number
      manski_upper: number
      unresolved: number
      unresolved_share: number
      imputed_as_zero: boolean
      silence_is_consensus: boolean
    }
    talk_again: Record<string, unknown>
    silence_is_consensus: boolean
    imputed_missing_as_zero: boolean
  }
  items: unknown[]
}

export type ToneChangeQuery = {
  snapshot_id: string
  cue_name: string
  before_start: string
  before_end: string
  after_start: string
  after_end: string
  stratum?: 'person' | 'topic'
  event_at?: string | null
  label?: string
  task?: string
}

export type ToneChange = ToneEnvelope & {
  status?: string
  reason?: string | null
  cue?: string
  form?: string
  stratum?: string
  unresolved_for_cues?: unknown
  null_senders_dropped?: unknown
  within_stratum?: number | string | null
  compositional?: number | string | null
  total_diff?: number | string | null
  common_support_share?: { before: number | null; after: number | null }
  manski_bounds?: unknown
  strata_count?: number
  form11_placebo?: unknown
  nine_rulers?: unknown
  form12b_label_bounds?: unknown
}

export type ToneLsm = ToneEnvelope & {
  status: string
  reason?: string | null
  form: string
  shown: boolean
  pair_count?: number
  day_count?: number
  mean_lsm?: number
  shuffle_mean_lsm?: number
  accommodation?: number
  p?: number
  person_ranking: null
  emotional_contagion?: boolean
}

export type ToneReactionCard = {
  reaction_key: string
  level: number
  posterior: Record<string, number>
  named_counts: Record<string, number>
  named: number
  total: number
  unnamed: number
  manski?: unknown
  time_slice?: string
  note?: string | null
  coverage: string
}

export type ToneReactions = ToneEnvelope & {
  level: number
  cards: ToneReactionCard[]
  named: number
  total: number
  coverage: string
  kind_missing: number
}

export type ToneReactionGlossWrite = {
  snapshot_id: string
  sign_key: string
  gloss: string
  evidence: ToneCodepointSpan[]
  participant_id?: string | null
  ironic_flag?: boolean
}

export type ToneVoices = ToneEnvelope & {
  counts: Record<string, number>
  shares: Record<string, number>
  form: string
  measurement_basis?: string
  published_as_census_share?: boolean | null
}

export type ToneIronyPairs = ToneEnvelope & {
  items: Array<Record<string, unknown>>
  candidate_count: number
  owner_confirmed_count: number
  owner_confirmed_rate: number | null
  owner_read_count?: number
  unread_candidate_count?: number
  form: string
}

export type ToneFrames = ToneEnvelope & {
  topics: Record<string, Record<string, number>>
  form: string
  measurement_basis?: string
  published_as_census_share?: boolean | null
}

export type ToneChills = ToneEnvelope & {
  items: Array<Record<string, unknown>>
  candidate_count: number
  form: string
  calibration_status?: string
  threshold_calibrated?: boolean
  published_as_rate?: boolean
}

export type ToneShapes = ToneEnvelope & {
  items: Array<Record<string, unknown>>
  form: string
}

export type ToneShifts = ToneEnvelope & {
  items: Array<Record<string, unknown>>
  form: string
}

export type ToneStickers = ToneEnvelope & {
  items: Array<{
    reaction_key: string
    uses: number
    gloss: string | null
    caption: null
    polarity: null
  }>
  other: number
  state: string
  form: string
}

export type ToneCascades = ToneEnvelope & {
  counts: Record<string, number>
  form: string
}

export type ToneStance = ToneEnvelope & {
  state: string
  reason?: string
  hard_pos?: number
  hard_neg?: number
  weak_pos?: number
  weak_neg?: number
  unresolved?: number
}

export type ToneComputeStatus = {
  corpus_id: string
  snapshot_id: string
  facts_ready: boolean
  watermark: {
    id: string
    lane: string
    status: string
    rules_version: string
    hardware_tier: string | null
  } | null
  llm_queue: { total: number; by_status: Record<string, number> }
  model_lane: unknown
}

export type ChallengeSpan = {
  message_id?: string | null
  revision_id?: string | null
  span_start?: number | null
  span_end?: number | null
  start_codepoint?: number | null
  end_codepoint?: number | null
  start?: number | null
  end?: number | null
  text?: string | null
}

export type PinFindingSourceKind = 'tone_claim' | 'challenge_packet'

export type PinFindingRequest = {
  snapshot_id: string
  source_kind: PinFindingSourceKind
  source_id: string
  title: string
  summary?: string | null
  existing_investigation_id?: string | null
}

export type PinFindingResult = {
  investigation_id?: string
  saved_investigation_id?: string
  corpus_id?: string
  snapshot_id?: string
  source_kind?: string
  source_id?: string
  [key: string]: unknown
}

export type ChallengeContradict =
  | ChallengeSpan[]
  | {
      status?: string
      search_coverage?: number
      spans?: ChallengeSpan[]
      reason?: string
    }

export type ChallengePacket = {
  corpus_id: string
  snapshot_id: string
  packet_id: string
  claim_id: string
  claim_table?: string
  support: ChallengeSpan[]
  contradict: ChallengeContradict
  competing: Array<{ key?: string; text?: string } | string>
  barnum_specificity:
    | number
    | {
        score?: number | null
        is_barnum_generic?: boolean
        threshold?: number
      }
    | null
  split_half: unknown
  base_rate: unknown
  state: string
  forcing_required?: boolean
}

export type ChallengeReviewAction =
  | 'accept'
  | 'keep'
  | 'downgrade'
  | 'narrow'
  | 'reject'
  | 'needs_more_evidence'
  | 'needs_more_reading'
  | 'defer'

export type ChallengeReviewWrite = {
  snapshot_id: string
  action: ChallengeReviewAction
  contradictions_viewed: boolean
  competing_considered: boolean
  rationale?: string | null
  actor?: string | null
}

export type ChallengeReviewWritten = {
  id: string
  corpus_id: string
  snapshot_id: string
  packet_id: string
  action: string
  actor: string | null
}

/** Backend spans are Unicode codepoints; the DOM slices UTF-16 code units. */
export function utf16OffsetFromCodepoint(text: string, codepointIndex: number): number {
  return Array.from(text).slice(0, Math.max(0, codepointIndex)).join('').length
}

export function sliceByCodepointsAsUtf16(text: string, start: number, end: number): string {
  return text.slice(utf16OffsetFromCodepoint(text, start), utf16OffsetFromCodepoint(text, end))
}

const TONE_ERROR_RU: Record<string, string> = {
  run_not_found: 'Расчёт тона ещё не выполнен.',
  profile_off: 'Профиль участника скрыт.',
  excluded: 'Участник исключён из персональных наблюдений.',
  consent_required: 'Нужно согласие перед этим действием.',
  invalid_request: 'Запрос составлен неверно.',
  packet_suppressed: 'Пакет оспаривания скрыт для этого снимка.',
  'snapshot not found': 'Снимок не найден.',
  'snapshot not found in corpus': 'Снимок не найден в этом корпусе.',
  'corpus snapshot not found': 'Снимок корпуса не найден.',
  'annotation set not found': 'Набор разметки не найден.',
  'resource not found': 'Ресурс не найден.',
  'tone facts required': 'Сначала нужны признаки тона для этого снимка.',
  'invalid tone request': 'Запрос тона составлен неверно.',
  'corpus not found': 'Корпус не найден.',
  'participant not found': 'Участник не найден.',
  'not found': 'Не найдено.',
  'message not found': 'Сообщение не найдено.',
  'evidence span not found': 'Фрагмент доказательства не найден.',
  'tone prerequisite missing': 'Не хватает предварительных условий для расчёта тона.',
  'invalid epistemic request': 'Эпистемический запрос составлен неверно.',
  'invalid codepoint span': 'Некорректный диапазон кодовых точек.',
  'invalid sign key': 'Некорректный ключ знака.',
  'invalid reaction key': 'Некорректный ключ реакции.',
  'stance requires both src and dst': 'Для позиции пары нужны оба участника.',
  'model lane is off': 'Локальная модель выключена.',
  'invalid model lane request': 'Запрос локальной модели составлен неверно.',
  'model lane unavailable': 'Локальная модель недоступна.',
  'sort=person is refused': 'Сортировка по людям недоступна.',
  'message_ids must be non-empty': 'Нужен хотя бы один идентификатор сообщения.',
  'census set not found': 'Набор переписи не найден.',
  'val02 requires previously read census units':
    'Для слепой перепроверки нужны уже прочитанные единицы переписи.',
  'val02 sample_size must be between 1 and 150':
    'Размер слепой перепроверки должен быть от 1 до 150.',
  'Finding title must not be empty.': 'Название закрепляемого вывода не должно быть пустым.',
  'Unsupported source_kind.': 'Этот вид вывода нельзя закрепить.',
  'Finding has no snapshot-pinned evidence spans.':
    'У вывода нет фрагментов, закреплённых за этим снимком.',
  'carry_confirmation_required': 'Нужно подтверждение переноса чтений.',
  archive_mismatch: 'Архивы не совпадают, перенос чтений недоступен.',
}

function looksLikeRawEnglishOrHttp(raw: string): boolean {
  if (/^HTTP \d+/i.test(raw)) return true
  return !/[А-Яа-яЁё]/.test(raw) && /[A-Za-z]/.test(raw)
}

function mapInterpolatedPinErrorRu(raw: string): string | null {
  if (raw.includes('has no snapshot-pinned evidence')) {
    return 'У вывода нет фрагментов, закреплённых за этим снимком.'
  }
  if (raw.includes('is suppressed')) {
    return 'Этот вывод скрыт для текущего снимка.'
  }
  if (raw.includes('not found in corpus')) {
    if (raw.includes('Snapshot')) return 'Снимок не найден в этом корпусе.'
    if (raw.includes('SavedInvestigation')) return 'Исследование не найдено в этом корпусе.'
    if (raw.includes('ChallengePacket')) return 'Пакет оспаривания не найден в этом корпусе.'
    if (raw.includes('Tone claim')) return 'Утверждение тона не найдено в этом корпусе.'
    if (raw.includes('PersonFinding')) return 'Вывод по участнику не найден в этом корпусе.'
    if (raw.includes('Finding')) return 'Вывод не найден в этом корпусе.'
    return 'Ресурс не найден в этом корпусе.'
  }
  return null
}

export function mapToneErrorRu(error: unknown): string {
  const raw =
    error instanceof Error ? error.message : typeof error === 'string' ? error : 'запрос не выполнен'
  if (TONE_ERROR_RU[raw]) return TONE_ERROR_RU[raw]
  const interpolated = mapInterpolatedPinErrorRu(raw)
  if (interpolated) return interpolated
  if (
    !raw ||
    raw === 'запрос не выполнен' ||
    looksLikeRawEnglishOrHttp(raw) ||
    /^[a-z0-9_]+$/.test(raw)
  ) {
    return 'Не удалось выполнить запрос.'
  }
  return raw
}

export async function readToneErrorMessage(response: Response): Promise<string> {
  return readErrorMessage(response, { trimStrings: true })
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  return requestJson<T>(url, init, { trimStrings: true })
}

function tonePath(corpusId: string, suffix: string): string {
  return `/api/corpora/${encodeURIComponent(corpusId)}/tone/${suffix}`
}

function epistemicPath(corpusId: string, suffix: string): string {
  return `/api/corpora/${encodeURIComponent(corpusId)}/epistemic/${suffix}`
}

function withSnapshot(path: string, snapshotId: string, extra?: Record<string, string>): string {
  const params = new URLSearchParams()
  params.set('snapshot_id', snapshotId)
  if (extra) {
    for (const [key, value] of Object.entries(extra)) {
      params.set(key, value)
    }
  }
  return `${path}?${params.toString()}`
}

function getJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  return request<T>(url, signal ? { signal } : undefined)
}

function postJson<T>(url: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return request<T>(url, {
    method: 'POST',
    body: JSON.stringify(body),
    ...(signal ? { signal } : {}),
  })
}

export function fetchToneOverview(
  corpusId: string,
  snapshotId: string,
  annotationSetId?: string,
  signal?: AbortSignal,
): Promise<ToneOverview> {
  const extra = annotationSetId ? { annotation_set_id: annotationSetId } : undefined
  return getJson(withSnapshot(tonePath(corpusId, 'overview'), snapshotId, extra), signal)
}

export function buildToneFacts(
  corpusId: string,
  snapshotId: string,
  hardwareTier?: string | null,
  signal?: AbortSignal,
): Promise<ToneFactsBuildResult> {
  return postJson(
    tonePath(corpusId, 'facts/build'),
    { snapshot_id: snapshotId, hardware_tier: hardwareTier ?? null },
    signal,
  )
}

export function fetchToneCensus(
  corpusId: string,
  snapshotId: string,
  annotationSetId?: string,
  signal?: AbortSignal,
): Promise<ToneCensusOverview> {
  const extra = annotationSetId ? { annotation_set_id: annotationSetId } : undefined
  return getJson(withSnapshot(tonePath(corpusId, 'census'), snapshotId, extra), signal)
}

export function scheduleVal02Reread(
  corpusId: string,
  payload: ToneVal02ScheduleRequest,
  signal?: AbortSignal,
): Promise<ToneVal02ScheduleResult> {
  return postJson(
    tonePath(corpusId, 'census/val02/schedule'),
    {
      snapshot_id: payload.snapshot_id,
      source_set_id: payload.source_set_id ?? null,
      sample_size: payload.sample_size ?? 150,
      min_delay_days: payload.min_delay_days ?? 14,
      seed: payload.seed ?? 'val02',
    },
    signal,
  )
}

export function fetchToneCensusShares(
  corpusId: string,
  snapshotId: string,
  annotationSetId: string,
  task = 'tone_key',
  label = 'шутка',
  signal?: AbortSignal,
): Promise<ToneCensusShares> {
  return getJson(
    withSnapshot(tonePath(corpusId, 'census/shares'), snapshotId, {
      annotation_set_id: annotationSetId,
      task,
      label,
    }),
    signal,
  )
}

export function createToneCensusSet(
  corpusId: string,
  payload: {
    snapshot_id: string
    name: string
    target_size: number
    seed?: string
    required_tasks?: string[]
  },
  signal?: AbortSignal,
): Promise<ToneCensusSetCreated> {
  return postJson(tonePath(corpusId, 'census/sets'), payload, signal)
}

/** Stage 1 defaults to 100 readings; stage 2 expands the same lottery to 400. */
export function createCensusSet(
  corpusId: string,
  payload: {
    snapshot_id: string
    name?: string
    target_size?: number
    targetSize?: number
    seed?: string
    required_tasks?: string[]
  },
  signal?: AbortSignal,
): Promise<ToneCensusSetCreated> {
  return createToneCensusSet(
    corpusId,
    {
      snapshot_id: payload.snapshot_id,
      name: payload.name ?? 'Перепись тона',
      target_size: payload.target_size ?? payload.targetSize ?? 100,
      seed: payload.seed,
      required_tasks: payload.required_tasks,
    },
    signal,
  )
}

export function listToneCensusSets(
  corpusId: string,
  snapshotId?: string,
  signal?: AbortSignal,
): Promise<ToneCensusSetsResponse> {
  const path = tonePath(corpusId, 'census/sets')
  const url = snapshotId ? withSnapshot(path, snapshotId) : path
  return getJson(url, signal)
}

export function fetchToneSigns(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneSigns> {
  return getJson(withSnapshot(tonePath(corpusId, 'signs'), snapshotId), signal)
}

export function fetchToneSign(
  corpusId: string,
  snapshotId: string,
  signKey: string,
  signal?: AbortSignal,
): Promise<ToneEnvelope & { card: Record<string, unknown>; person: unknown }> {
  return getJson(
    withSnapshot(tonePath(corpusId, `signs/${encodeURIComponent(signKey)}`), snapshotId),
    signal,
  )
}

export function fetchToneDictionary(
  corpusId: string,
  snapshotId: string,
  signKey?: string,
  signal?: AbortSignal,
): Promise<ToneDictionary> {
  const extra = signKey ? { sign_key: signKey } : undefined
  return getJson(withSnapshot(tonePath(corpusId, 'dictionary'), snapshotId, extra), signal)
}

export function writeToneDictionary(
  corpusId: string,
  payload: ToneDictionaryWrite,
  signal?: AbortSignal,
): Promise<ToneDictionaryWritten> {
  return postJson(tonePath(corpusId, 'dictionary'), payload, signal)
}

export function fetchTonePhrases(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<TonePhrases> {
  return getJson(withSnapshot(tonePath(corpusId, 'phrases'), snapshotId), signal)
}

export function fetchToneArcs(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneArcs> {
  return getJson(withSnapshot(tonePath(corpusId, 'arcs'), snapshotId), signal)
}

export function fetchToneFollowUps(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneFollowUps> {
  return getJson(withSnapshot(tonePath(corpusId, 'follow-ups'), snapshotId), signal)
}

export function fetchToneChange(
  corpusId: string,
  query: ToneChangeQuery,
  signal?: AbortSignal,
): Promise<ToneChange> {
  return postJson(
    tonePath(corpusId, 'change'),
    {
      stratum: 'person',
      label: 'шутка',
      task: 'tone_key',
      ...query,
    },
    signal,
  )
}

export function pinToneOrChallengeFinding(
  corpusId: string,
  payload: PinFindingRequest,
  signal?: AbortSignal,
): Promise<PinFindingResult> {
  return postJson(
    `/api/corpora/${encodeURIComponent(corpusId)}/investigations/pin-finding`,
    {
      snapshot_id: payload.snapshot_id,
      source_kind: payload.source_kind,
      source_id: payload.source_id,
      title: payload.title,
      summary: payload.summary ?? null,
      existing_investigation_id: payload.existing_investigation_id ?? null,
    },
    signal,
  )
}

export function fetchToneLsm(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneLsm> {
  return getJson(withSnapshot(tonePath(corpusId, 'lsm'), snapshotId), signal)
}

export function fetchToneReactions(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneReactions> {
  return getJson(withSnapshot(tonePath(corpusId, 'reactions'), snapshotId), signal)
}

export function fetchToneReactionCard(
  corpusId: string,
  snapshotId: string,
  reactionKey: string,
  signal?: AbortSignal,
): Promise<ToneEnvelope & { community: ToneReactions; person: unknown; reaction_key: string }> {
  return getJson(
    withSnapshot(tonePath(corpusId, `reactions/${encodeURIComponent(reactionKey)}`), snapshotId),
    signal,
  )
}

export function fetchToneReactionGlosses(
  corpusId: string,
  snapshotId: string,
  signKey?: string,
  signal?: AbortSignal,
): Promise<ToneDictionary> {
  const extra = signKey ? { sign_key: signKey } : undefined
  return getJson(withSnapshot(tonePath(corpusId, 'reaction-glosses'), snapshotId, extra), signal)
}

export function writeToneReactionGloss(
  corpusId: string,
  payload: ToneReactionGlossWrite,
  signal?: AbortSignal,
): Promise<ToneGloss & { corpus_id: string; snapshot_id: string }> {
  return postJson(tonePath(corpusId, 'reaction-glosses'), payload, signal)
}

export function fetchToneVoices(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneVoices> {
  return getJson(withSnapshot(tonePath(corpusId, 'voices'), snapshotId), signal)
}

export function fetchToneIronyPairs(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneIronyPairs> {
  return getJson(withSnapshot(tonePath(corpusId, 'irony-pairs'), snapshotId), signal)
}

export function fetchToneFrames(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneFrames> {
  return getJson(withSnapshot(tonePath(corpusId, 'frames'), snapshotId), signal)
}

export function fetchToneChills(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneChills> {
  return getJson(withSnapshot(tonePath(corpusId, 'chills'), snapshotId), signal)
}

export function fetchToneShapes(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneShapes> {
  return getJson(withSnapshot(tonePath(corpusId, 'shapes'), snapshotId), signal)
}

export function fetchToneShifts(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneShifts> {
  return getJson(withSnapshot(tonePath(corpusId, 'shifts'), snapshotId), signal)
}

export function fetchToneStickers(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneStickers> {
  return getJson(withSnapshot(tonePath(corpusId, 'stickers'), snapshotId), signal)
}

export function fetchToneCascades(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneCascades> {
  return getJson(withSnapshot(tonePath(corpusId, 'cascades'), snapshotId), signal)
}

export function fetchToneStance(
  corpusId: string,
  snapshotId: string,
  src?: string,
  dst?: string,
  signal?: AbortSignal,
): Promise<ToneStance> {
  const extra: Record<string, string> = {}
  if (src) extra.src = src
  if (dst) extra.dst = dst
  return getJson(
    withSnapshot(
      tonePath(corpusId, 'stance'),
      snapshotId,
      Object.keys(extra).length ? extra : undefined,
    ),
    signal,
  )
}

export function fetchToneComputeStatus(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<ToneComputeStatus> {
  return getJson(withSnapshot(tonePath(corpusId, 'compute/status'), snapshotId), signal)
}

export function fetchChallengePacket(
  corpusId: string,
  snapshotId: string,
  claimId: string,
  signal?: AbortSignal,
): Promise<ChallengePacket> {
  return getJson(
    withSnapshot(
      epistemicPath(corpusId, `challenge-packets/${encodeURIComponent(claimId)}`),
      snapshotId,
    ),
    signal,
  )
}

export function fetchToneChallengePacket(
  corpusId: string,
  snapshotId: string,
  claimId: string,
  signal?: AbortSignal,
): Promise<ChallengePacket> {
  return getJson(
    withSnapshot(tonePath(corpusId, `challenge/${encodeURIComponent(claimId)}`), snapshotId),
    signal,
  )
}

export function postChallengeReview(
  corpusId: string,
  packetId: string,
  payload: ChallengeReviewWrite,
  signal?: AbortSignal,
): Promise<ChallengeReviewWritten> {
  return postJson(
    epistemicPath(corpusId, `challenge-packets/${encodeURIComponent(packetId)}/reviews`),
    payload,
    signal,
  )
}

export function fetchChallengeReviews(
  corpusId: string,
  snapshotId: string,
  packetId: string,
  signal?: AbortSignal,
): Promise<{ corpus_id: string; snapshot_id: string; packet_id: string; items: unknown[] }> {
  return getJson(
    withSnapshot(
      epistemicPath(corpusId, `challenge-packets/${encodeURIComponent(packetId)}/reviews`),
      snapshotId,
    ),
    signal,
  )
}
