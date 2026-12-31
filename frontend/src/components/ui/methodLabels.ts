import { dateTimeRu } from './formatRu'

/** Plain Russian for the codes the methods return. An unlisted code is shown as it came. */
const DIALOGUE_ACTS: Record<string, string> = {
  ASSERT: 'Утверждение',
  AGREE: 'Согласие',
  DISAGREE: 'Несогласие',
  QUESTION: 'Вопрос',
  PROPOSE: 'Предложение',
  COMMIT: 'Обязательство',
  ACKNOWLEDGE: 'Принято к сведению',
}

const REASONS: Record<string, string> = {
  required_valid_null_draws_not_obtained_before_proposal_cap:
    'не набралось допустимых случайных перестановок',
  no_meaningful_counterfactual_variability: 'случайные варианты почти не отличаются друг от друга',
  no_eligible_explicit_reply_events: 'нет подходящих явных ответов',
  fewer_than_20_complete_transitions: 'меньше 20 полных переходов',
  fewer_than_20_message_events: 'меньше 20 сообщений',
  calendar_gap_between_observed_months: 'между месяцами есть пустой',
  no_monthly_communities_available: 'месячных групп нет',
  fewer_than_two_observed_actors_after_churn: 'меньше двух общих участников',
  no_edges_after_actor_churn: 'у общих участников нет связей',
  validated_concept_uptake_edges_not_available: 'нет проверенных повторений мысли',
  participant_target_stance_layer_not_yet_materialized: 'позиции участников ещё не посчитаны',
  relationship_state_history_not_yet_materialized: 'история отношений ещё не посчитана',
  'LAB-01_recovery_contract_not_evaluated': 'метод не проверен на синтетике',
  ambiguous_multi_proposition_endpoints: 'в реплике несколько утверждений, непонятно, какое с каким связано',
  no_target_bound_argument_cue: 'нет слов, которые прямо связывают ответ с этой репликой',
  argument_cue_not_target_bound: 'похожее слово есть, но к этой реплике оно не относится',
  conflicting_support_and_attack_cues: 'есть и слова поддержки, и слова возражения',
  discourse_features_insufficient_for_argument_edge: 'по типу ответа аргумент не определить',
  outcome_dependent_pattern_discovery_requires_registered_evaluation_family:
    'проверка последовательностей не объявлена заранее',
  survival_did_not_reach_half: 'ответов меньше половины',
  direct_addressee_annotation_dependency_not_available: 'нет разметки',
  pinned_proposal_annotation_run_not_found: 'нет разметки',
  fewer_than_2_episode_clusters: 'меньше двух сессий',
  fewer_than_10_informative_risk_sets: 'меньше 10 ситуаций с выбором',
  endpoint_specific_review_contract_not_available: 'человек ещё не проверял связи',
  endpoint_specific_disputed_alternatives_not_available: 'оспоренных связей не размечено',
  explicit_native_receiver_choice_baseline_unavailable: 'основной расчёт недоступен',
  no_change_point_family_member_has_valid_calendar_complete_input:
    'ни в одном ряду нет сообщений за каждый месяц подряд',
  no_terms_with_message_proxy_vector_support: 'нет слов, которые встречались в обоих месяцах',
  rolling_window_width_not_predeclared: 'ширину окна не задали заранее',
  occurrence_target_not_predeclared: 'число употреблений не задали заранее',
  predicate_arguments_unresolved: 'не разобрано, кто что делает',
  unresolved_referent: 'непонятно, на кого указывает местоимение',
  unresolved_deictic_time: 'непонятно, о каком дне речь',
  unresolved_deictic_time_unknown_timezone: 'часовой пояс неизвестен',
  source_revision_availability_unknown: 'неизвестно, когда реплика стала доступна',
  event_source_availability_unknown: 'неизвестно, когда реплика стала доступна',
  object_source_revision_unknown: 'неизвестна версия реплики',
  review_observation_time_unknown: 'неизвестно время проверки',
  semantic_identity_availability_unknown: 'неизвестно, когда посчитали группы',
  semantic_identity_base_availability_unknown: 'неизвестно, когда посчитали группы',
  outcome_event_availability_unknown: 'неизвестно, когда появилась запись',
  outcome_object_availability_unknown: 'неизвестно, когда появился исход',
  episode_goal_availability_unknown: 'неизвестно, когда появилась цель',
  concept_specific_observed_exposure_unavailable: 'нет прямых свидетельств, что мысль видели',
  prior_exposure_unknown_for_reuse: 'неизвестно, видел ли повторивший мысль раньше',
  source_attribution_unknown_for_reuse: 'неизвестно, откуда повторивший её взял',
  prior_history_incomplete_or_unknown: 'неизвестно, что было до начала архива',
  interval_or_calibrated_uncertainty_unavailable: 'нет интервалов и калиброванной уверенности',
}

export const actRu = (code: string) => DIALOGUE_ACTS[code] ?? code

export const reasonRu = (code: string | null | undefined) =>
  code ? (REASONS[code] ?? code) : 'причина не указана'

/** Outcome kinds and states, shared by Исходы and Потоки знаний. */
export const OUTCOME_KINDS: Record<string, string> = {
  QUESTION: 'Вопрос',
  PROPOSAL: 'Предложение',
  DECISION: 'Решение',
  COMMITMENT: 'Обязательство',
  DISAGREEMENT: 'Несогласие',
}
const OUTCOME_STATES: Record<string, string> = {
  open: 'открыт',
  answered: 'получен ответ',
  partially_answered: 'ответ неполный',
  abandoned: 'оставлен',
  proposed: 'предложено',
  discussed: 'обсуждалось',
  accepted: 'принято',
  rejected: 'отклонено',
  superseded: 'заменено',
  reached: 'решено',
  reversed: 'отменено',
  made: 'обещано',
  completed: 'выполнено',
  failed: 'не выполнено',
  unknown: 'неизвестно',
  unresolved: 'не разрешено',
  repaired: 'улажено',
  converged: 'пришли к согласию',
}
export const outcomeStateRu = (code: string | null | undefined) =>
  code ? (OUTCOME_STATES[code] ?? code) : 'нет'

/** When a record could first be known; a missing time is said, with its reason. */
export function availabilityRu(value: {
  availability_status: string
  available_at?: string | null
  reason?: string | null
}): string {
  return value.available_at
    ? `Стало известно ${dateTimeRu(value.available_at)}`
    : `Когда стало известно, не установлено: ${reasonRu(value.reason)}`
}

/** One plain sentence about whether a result could have been known at the time. */
export function hindsightRu(scope?: {
  predictive_eligible?: boolean
  unknown_reasons?: string[]
}): string {
  if (scope?.predictive_eligible)
    return 'Расчёт опирается только на то, что уже было известно к выбранному моменту.'
  const unknown = scope?.unknown_reasons ?? []
  return `Расчёт сделан задним числом и не годится для прогнозов${unknown.length ? `: ${unknown.map(reasonRu).join(', ')}` : ''}.`
}

const MONTHS = ['янв.', 'февр.', 'март', 'апр.', 'май', 'июнь', 'июль', 'авг.', 'сент.', 'окт.', 'нояб.', 'дек.']
const MONTHS_FULL = [
  'январь', 'февраль', 'март', 'апрель', 'май', 'июнь',
  'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь',
]

/** «2024-11» → «нояб.» */
export const monthShortRu = (key: string) => MONTHS[Number(key.slice(5, 7)) - 1] ?? key

/** «2024-11» → «Ноябрь 2024» */
export function monthRu(key: string) {
  const name = MONTHS_FULL[Number(key.slice(5, 7)) - 1]
  return name ? `${name[0].toUpperCase()}${name.slice(1)} ${key.slice(0, 4)}` : key
}

/** Every calendar month between the first and the last one, so that empty months stay visible. */
export function calendarMonths(keys: string[]): string[] {
  const sorted = keys.filter((key) => /^\d{4}-\d{2}$/.test(key)).sort()
  if (!sorted.length) return []
  const [year, month] = sorted[0].split('-').map(Number)
  const [lastYear, lastMonth] = sorted[sorted.length - 1].split('-').map(Number)
  const count = (lastYear - year) * 12 + lastMonth - month + 1
  return Array.from({ length: count }, (_, i) => {
    const at = month - 1 + i
    return `${year + Math.floor(at / 12)}-${String((at % 12) + 1).padStart(2, '0')}`
  })
}

/** «0,167»; a dash when nothing was measured. */
export function numRu(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—'
  return new Intl.NumberFormat('ru-RU', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
    .format(value)
    .replace('-', '−')
}

/** «+2,46», «−1,67» */
export function signedRu(value: number | null | undefined, digits = 2): string {
  const text = numRu(value, digits)
  return typeof value === 'number' && value > 0 && /[1-9]/.test(text) ? `+${text}` : text
}
