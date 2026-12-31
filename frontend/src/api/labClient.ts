/** Typed HTTP client for the default-off experimental laboratory (`/experimental-lab`). */

export const LAB_CONSENT_TEXT_VERSION = 'lab-consent-ru@0.1.0'

export const LAB_SUBMODULE_FLAGS = [
  'clinical_signals',
  'cognitive_complexity',
  'sensitivity_triggers',
  'comparative_rankings',
  'csd_patterns',
  'bradley_terry',
  'cutler_breiman',
  'signed_balance',
] as const

export type LabSubmoduleFlag = (typeof LAB_SUBMODULE_FLAGS)[number]

export const LAB_ARCHETYPE_KEYS = [
  'bridge_broker',
  'catalyst_seeder',
  'peacemaker_repairer',
  'deep_explainer',
  'lexical_innovator',
  'consistency_anchor',
  'humor_spark',
  'constructive_challenger',
] as const

export type LabArchetypeKey = (typeof LAB_ARCHETYPE_KEYS)[number]

export type LabSettingsRead = {
  lab_enabled: boolean
  clinical_signals: boolean
  cognitive_complexity: boolean
  sensitivity_triggers: boolean
  comparative_rankings: boolean
  csd_patterns: boolean
  bradley_terry: boolean
  cutler_breiman: boolean
  signed_balance: boolean
  consent_text_version: string | null
  consented_at: string | null
}

export type LabSettingsUpdate = {
  lab_enabled?: boolean | null
  consent_box_signals_not_diagnoses?: boolean | null
  consent_box_competing_explanations?: boolean | null
  consent_box_default_off_and_erasable?: boolean | null
  consent_box_isolated_from_portraits?: boolean | null
  consent_boxes?: [boolean, boolean, boolean, boolean] | boolean[] | null
  consent_text_version?: string | null
  consented_at?: string | null
  clinical_signals?: boolean | null
  cognitive_complexity?: boolean | null
  sensitivity_triggers?: boolean | null
  comparative_rankings?: boolean | null
  csd_patterns?: boolean | null
  bradley_terry?: boolean | null
  cutler_breiman?: boolean | null
  signed_balance?: boolean | null
}

export type LabRunRequest = {
  snapshot_id: string
}

export type LabFrontierRunRequest = {
  snapshot_id: string
}

export type LabRunRead = {
  run_id: string
  status: string
  config_hash: string | null
  rules_version: string | null
  corpus_id: string | null
  snapshot_id: string | null
  submodules: string[]
  summary: Record<string, unknown> | null
}

export type LabClinicalItem = {
  id: string | null
  participant_id: string
  signal_key: string
  window_start_day: number | null
  window_end_day: number | null
  baseline_median: number | null
  window_median: number | null
  mad: number | null
  effect: number | null
  boot_low: number | null
  boot_high: number | null
  days_baseline: number | null
  days_window: number | null
  state: string
  competing: Record<string, unknown> | unknown[] | null
  evidence: unknown[] | Record<string, unknown> | null
}

export type LabClinicalRead = {
  run_id: string
  items: LabClinicalItem[]
}

export type LabCognitiveItem = {
  id: string | null
  participant_id: string
  register: string
  indicator_key: string
  value: number | null
  boot_low: number | null
  boot_high: number | null
  days: number | null
  turns: number | null
  tokens: number | null
  coverage: number | null
  state: string
  caveats: Record<string, unknown> | unknown[] | null
}

export type LabCognitiveRead = {
  run_id: string
  items: LabCognitiveItem[]
}

export type LabSensitivityItem = {
  id: string | null
  participant_id: string
  condition_kind: string
  condition_key: string
  shift_key: string
  observed_delta: number | null
  p_raw: number | null
  p_adj: number | null
  days_conditioned: number | null
  days_unconditioned: number | null
  boot_low: number | null
  boot_high: number | null
  state: string
  competing: Record<string, unknown> | unknown[] | null
  evidence: unknown[] | Record<string, unknown> | null
}

export type LabSensitivityRead = {
  run_id: string
  items: LabSensitivityItem[]
}

export type LabRankingItem = {
  id: string | null
  participant_id: string
  archetype_key: string
  n_days: number | null
  raw_rate: number | null
  shrunk_theta: number | null
  shrink_weight: number | null
  sucra: number | null
  rank_ci_low: number | null
  rank_ci_high: number | null
  tier: string | null
  p_top3: number | null
  rankogram: unknown[] | Record<string, unknown> | null
  state: string
  evidence: Record<string, unknown> | unknown[] | null
}

export type LabRankingsRead = {
  run_id: string
  archetype_key: string
  items: LabRankingItem[]
}

export type LabCsdItem = {
  id: string | null
  participant_id: string
  signal_key: string
  window_start_day: number | null
  window_end_day: number | null
  var_base: number | null
  var_window: number | null
  acf_base: number | null
  acf_window: number | null
  boot_low: number | null
  boot_high: number | null
  state: string
  competing: Record<string, unknown> | unknown[] | null
  evidence: Record<string, unknown> | unknown[] | null
}

export type LabCsdRead = {
  run_id: string
  items: LabCsdItem[]
}

export type LabBradleyTerryItem = {
  id: string | null
  participant_id: string
  board_key: string
  pi: number | null
  pi_note: string | null
  rank_low: number | null
  rank_high: number | null
  n_comparisons: number | null
  state: string
  caveat: string | null
}

export type LabBradleyTerryRead = {
  run_id: string
  board_key: string
  items: LabBradleyTerryItem[]
}

export type LabArchetypeCorner = {
  archetype_index: number
  label_ru: string
  feature_loadings: Record<string, unknown> | null
  stability: number | null
  state: string
  caveat: string | null
}

export type LabArchetypePerson = {
  participant_id: string
  weights: Array<Record<string, unknown>>
  weight_sum: number | null
  caveat: string | null
}

export type LabArchetypesRead = {
  run_id: string
  corners: LabArchetypeCorner[]
  people: LabArchetypePerson[]
  caveat: string | null
}

export type LabSignedBalanceRead = {
  run_id: string
  id: string | null
  state: string
  t_ppp: number | null
  t_ppm: number | null
  t_pmm: number | null
  t_mmm: number | null
  balance_rate: number | null
  low: number | null
  high: number | null
  null_p: number | null
  directed_status_share: number | null
  manski_low: number | null
  manski_high: number | null
  frustration_index: number | null
  caveat: string | null
}

export type LabDerivedWipeRead = {
  corpus_id: string
  snapshot_id: string
  deleted: number
}

function labBase(corpusId: string): string {
  return `/api/corpora/${encodeURIComponent(corpusId)}/experimental-lab`
}

function querySuffix(params: Record<string, string | undefined>): string {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value) qs.set(key, value)
  }
  const encoded = qs.toString()
  return encoded ? `?${encoded}` : ''
}

async function labRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (typeof init?.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(url, init ? { ...init, headers } : undefined)
  if (!response.ok) {
    let message = `HTTP ${response.status}`
    const raw = await response.text()
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as {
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
        } else {
          message = raw
        }
      } catch {
        message = raw
      }
    }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

const LAB_ERROR_RU: Record<string, string> = {
  run_not_found: 'Расчёт лаборатории ещё не выполнен.',
  lab_disabled: 'Экспериментальная лаборатория выключена.',
  laboratory_disabled: 'Экспериментальная лаборатория выключена.',
  lab_submodule_disabled: 'Этот подмодуль лаборатории выключен.',
  lab_consent_required: 'Нужно явное согласие перед включением лаборатории.',
  consent_required: 'Нужно согласие перед этим действием.',
  invalid_request: 'Запрос составлен неверно.',
  profile_off: 'Профиль участника скрыт.',
  excluded: 'Участник исключён из персональных наблюдений.',
  lab_invalid: 'Запрос лаборатории составлен неверно.',
  snapshot_id_required: 'Нужен идентификатор снимка.',
  participant_id_required: 'Нужен идентификатор участника.',
  'HTTP 404': 'Ресурс экспериментального раздела не найден.',
  'snapshot_id is required': 'Нужен идентификатор снимка.',
  'participant_id is required': 'Нужен идентификатор участника.',
  'corpus not found': 'Корпус не найден.',
  'snapshot not found': 'Снимок не найден.',
  'participant not found': 'Участник не найден.',
  'not found': 'Не найдено.',
}

function looksLikeRawEnglishOrHttp(raw: string): boolean {
  if (/^HTTP \d+/i.test(raw)) return true
  return !/[А-Яа-яЁё]/.test(raw) && /[A-Za-z]/.test(raw)
}

export function mapLabErrorRu(error: unknown): string {
  const raw =
    error instanceof Error ? error.message : typeof error === 'string' ? error : 'запрос не выполнен'
  if (LAB_ERROR_RU[raw]) return LAB_ERROR_RU[raw]
  if (/[А-Яа-яЁё]/.test(raw)) return raw
  if (
    !raw ||
    raw === 'запрос не выполнен' ||
    looksLikeRawEnglishOrHttp(raw) ||
    /^[a-z0-9_]+$/.test(raw)
  ) {
    return 'Не удалось выполнить запрос экспериментального раздела'
  }
  return raw
}

export function getLabSettings(corpusId: string, signal?: AbortSignal): Promise<LabSettingsRead> {
  return labRequest(`${labBase(corpusId)}/settings`, signal ? { signal } : undefined)
}

export function updateLabSettings(
  corpusId: string,
  payload: LabSettingsUpdate,
): Promise<LabSettingsRead> {
  return labRequest(`${labBase(corpusId)}/settings`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function runLabWave4(corpusId: string, payload: LabRunRequest): Promise<LabRunRead> {
  return labRequest(`${labBase(corpusId)}/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function runLabFrontier(
  corpusId: string,
  payload: LabFrontierRunRequest,
): Promise<LabRunRead> {
  return labRequest(`${labBase(corpusId)}/frontier/runs`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function getLabLatestRun(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<LabRunRead> {
  return labRequest(
    `${labBase(corpusId)}/runs/latest${querySuffix({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabE1Clinical(
  corpusId: string,
  snapshotId: string,
  participantId: string,
  signal?: AbortSignal,
): Promise<LabClinicalRead> {
  return labRequest(
    `${labBase(corpusId)}/e1-clinical${querySuffix({
      snapshot_id: snapshotId,
      participant_id: participantId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabE2Cognitive(
  corpusId: string,
  snapshotId: string,
  participantId: string,
  signal?: AbortSignal,
): Promise<LabCognitiveRead> {
  return labRequest(
    `${labBase(corpusId)}/e2-cognitive${querySuffix({
      snapshot_id: snapshotId,
      participant_id: participantId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabE3Sensitivity(
  corpusId: string,
  snapshotId: string,
  participantId: string,
  signal?: AbortSignal,
): Promise<LabSensitivityRead> {
  return labRequest(
    `${labBase(corpusId)}/e3-sensitivity${querySuffix({
      snapshot_id: snapshotId,
      participant_id: participantId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabE4Rankings(
  corpusId: string,
  snapshotId: string,
  archetypeKey?: string,
  signal?: AbortSignal,
): Promise<LabRankingsRead> {
  return labRequest(
    `${labBase(corpusId)}/e4-rankings${querySuffix({
      snapshot_id: snapshotId,
      archetype_key: archetypeKey,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabFrontierCsd(
  corpusId: string,
  snapshotId: string,
  participantId: string,
  signal?: AbortSignal,
): Promise<LabCsdRead> {
  return labRequest(
    `${labBase(corpusId)}/frontier/csd${querySuffix({
      snapshot_id: snapshotId,
      participant_id: participantId,
    })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabFrontierBt(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<LabBradleyTerryRead> {
  return labRequest(
    `${labBase(corpusId)}/frontier/bradley-terry${querySuffix({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabFrontierArchetypes(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<LabArchetypesRead> {
  return labRequest(
    `${labBase(corpusId)}/frontier/archetypes${querySuffix({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function getLabFrontierSignedBalance(
  corpusId: string,
  snapshotId: string,
  signal?: AbortSignal,
): Promise<LabSignedBalanceRead> {
  return labRequest(
    `${labBase(corpusId)}/frontier/signed-balance${querySuffix({ snapshot_id: snapshotId })}`,
    signal ? { signal } : undefined,
  )
}

export function deleteLabDerived(
  corpusId: string,
  snapshotId: string,
): Promise<LabDerivedWipeRead> {
  return labRequest(
    `${labBase(corpusId)}/derived${querySuffix({ snapshot_id: snapshotId })}`,
    { method: 'DELETE' },
  )
}
