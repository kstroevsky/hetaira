import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import {
  FACT_DOMAINS,
  createFactReview,
  createProfileCorrection,
  createProfileFactRun,
  createProfileRun,
  createPsychConsent,
  createPsychFrontierRun,
  createPsychQuestionnaire,
  createPsychRun,
  fetchCommunityAttributes,
  fetchFactReviewQueue,
  fetchNarrativePortrait,
  fetchPersonFacts,
  fetchPersonProfile,
  fetchPersonStories,
  fetchProfileSettings,
  fetchRecognitionAccuracy,
  pinProfileFinding,
  fetchPsychCoping,
  fetchPsychFraming,
  fetchPsychIdiographic,
  fetchPsychIpcTurns,
  fetchPsychJohari,
  fetchPsychLore,
  fetchPsychNarrative,
  fetchPsychQuestionnaires,
  fetchPsychSettings,
  fetchPsychTier1,
  fetchPsychTier2,
  fetchVisibilityPolicy,
  isMissingRunError,
  listPsychConsents,
  listProfileRuns,
  listRecognitionTrials,
  mapProfileErrorRu,
  mapProfilePinErrorRu,
  putPsychSettings,
  putScopedProfileSettings,
  putVisibilityPolicy,
  QUESTIONNAIRE_SPECS,
  runProfileF2,
  submitRecognitionTrial,
  withdrawPsychConsent,
  type EvidenceSpan,
  type FactClaim,
  type FactDomain,
  type PersonFinding,
  type PersonMeasure,
  type PsychInstrument,
  type PsychQuestionnaireRead,
} from '../api/profilesClient'
import {
  IPIP50_RU_PUBLIC_DOMAIN_NOTICE,
  ipip50RuPrompt,
} from '../data/ipip50Ru'
import type { SourceDeepLink } from '../sourceLinkState'
import { ParticipantRosterSelect } from './ParticipantRosterSelect'

type ParticipantProfileSectionsProps = {
  corpusId: string
  participantId: string
  snapshotId: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
  onChallengeClaim?: (claimId: string) => void
}

function backendClaimId(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

type ProfileTab = 'habits' | 'facts' | 'portrait' | 'psych'

const TABS: Array<{ id: ProfileTab; label: string }> = [
  { id: 'habits', label: 'Привычки и ситуации' },
  { id: 'facts', label: 'Факты о человеке' },
  { id: 'portrait', label: 'Словесный портрет' },
  { id: 'psych', label: 'Наблюдаемая психология' },
]

const DOMAIN_LABELS: Record<FactDomain, string> = {
  identity: 'личность',
  work: 'работа',
  interest: 'интересы',
  health: 'здоровье',
  substance: 'вещества',
  relation: 'отношения',
  faith: 'вера',
  politics: 'политика',
  lore: 'лор чата',
}

const MEASURE_LABELS: Record<string, string> = {
  activity_days: 'дни активности',
  tenure_days: 'срок в архиве',
  burstiness: 'неровность активности',
  burt_constraint: 'концентрация ответов в узком круге',
  coreness: 'положение в сети по кварталам',
  tie_strength: 'сила связей',
  reciprocity: 'взаимность ответов',
  f3_t2_peak_hour: 'часы сообщений в архиве',
}

const FAMILY_LABELS: Record<string, string> = {
  soc_starts: 'начинает разговоры',
  soc_newcomer: 'отвечает новичкам',
  assert_direct: 'прямые просьбы',
  energy_rate: 'темп своих реплик',
  comp_help: 'помощь в ответах',
  comp_thanks: 'благодарность',
  respect_repair: 'починка разговора',
  trust_recip: 'взаимные ответы',
  org_struct: 'структура объяснений',
  prod_follow: 'доведение ответа',
  resp_keep: 'удержание обещания',
}

const INSTRUMENTS: PsychInstrument[] = [
  'bfi2_ru',
  'hexaco_ru',
  'pvq_ru',
  'pvqrr_ru',
  'ipip50_ru',
]

const JOHARI_LABELS: Record<string, string> = {
  open: 'Открытая зона: сам, поведение и другие сходятся',
  blind: 'Расхождение: поведение и другие видят одно, сам человек говорит другое',
  hidden: 'Личное / непроявленное: сказано о себе, редко видно в общих ветках',
  unknown: 'Разный рисунок с разными людьми',
}

const JOHARI_FALLBACK_CAVEAT =
  'Вычислительное окно Джохари — геометрия показа, не валидированный психометрический инструмент. Четыре квадранта следуют [LUFT55] только со вторичной сверкой; расхождение самомодели опирается на [HIGG87].'

const MBTI_RE =
  /\b(INTJ|INTP|ENTJ|ENTP|INFJ|INFP|ENFJ|ENFP|ISTJ|ISFJ|ESTJ|ESFJ|ISTP|ISFP|ESTP|ESFP)\b/i

function formatRange(low: number | null | undefined, high: number | null | undefined): string {
  if (low == null && high == null) return 'диапазон не показан'
  if (low == null) return `до ${high}`
  if (high == null) return `от ${low}`
  return `${low}–${high}`
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function firstNumber(...values: unknown[]): number | undefined {
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value)) return value
  }
  return undefined
}

function spansOf(value: unknown): EvidenceSpan[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    const row = asRecord(item)
    if (!row || typeof row.message_id !== 'string') return []
    return [
      {
        message_id: row.message_id,
        revision_id: typeof row.revision_id === 'string' ? row.revision_id : null,
        span_start: firstNumber(row.span_start, row.start, row.start_codepoint),
        span_end: firstNumber(row.span_end, row.end, row.end_codepoint),
      },
    ]
  })
}

function spansFromPayloadList(value: unknown): EvidenceSpan[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((item) => {
    const record = asRecord(item)
    return record ? spansOf(record.evidence) : []
  })
}

function spansOfFinding(row: PersonFinding): EvidenceSpan[] {
  const fromEvidence = spansOf(row.evidence)
  const payload = asRecord(row.payload)
  return [
    ...fromEvidence,
    ...spansFromPayloadList(payload?.items),
    ...spansFromPayloadList(payload?.reactions),
  ]
}

function hasPinnableRowSpans(value: unknown): boolean {
  if (!Array.isArray(value) || value.length === 0) return false
  return value.some((item) => {
    const row = asRecord(item)
    return Boolean(
      row &&
        typeof row.message_id === 'string' &&
        row.message_id.trim() &&
        typeof row.revision_id === 'string' &&
        row.revision_id.trim(),
    )
  })
}

function findingHasPinnableSpans(row: PersonFinding): boolean {
  return hasPinnableRowSpans(row.evidence) || hasPinnableRowSpans(row.counter)
}

const FINDING_KIND_RU: Record<string, string> = {
  p9_jokes: 'Шутки по знакам чата',
  if_then: 'Ситуация «если — тогда»',
  p12: 'Ситуация «если — тогда»',
  topic: 'Тема',
  own_word: 'Своё слово',
  p7_period_trend: 'Тренд периода',
  pair: 'Пара',
  p14: 'Пара',
  f3_t2_hours: 'Часы сообщений',
}

function findingPinTitle(row: PersonFinding): string {
  const kindLabel = FINDING_KIND_RU[row.kind] ?? 'Вывод профиля'
  return `${kindLabel}: ${row.subject_key}`.slice(0, 240)
}

const PIN_UNAVAILABLE_TOOLTIP = 'Нет закреплённых ссылок на первоисточник в записи вывода'

function formatAccuracyNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'нет данных'
  return String(value)
}

function formatAccuracyInterval(
  interval: { low: number | null; high: number | null } | null | undefined,
): string {
  if (!interval || (interval.low == null && interval.high == null)) return 'нет данных'
  return `${formatAccuracyNumber(interval.low)}–${formatAccuracyNumber(interval.high)}`
}

function johariSpans(evidence: unknown): EvidenceSpan[] {
  if (Array.isArray(evidence)) return spansOf(evidence)
  const row = asRecord(evidence)
  if (!row) return []
  const streams = [
    ...spansOf(row.stream_a),
    ...spansOf(row.stream_b),
    ...spansOf(row.stream_c),
  ]
  if (streams.length > 0) return streams
  return spansOf(row.spans ?? row.items ?? row.evidence)
}

function queryErrorText(error: unknown): string {
  return mapProfileErrorRu(error)
}

function partnerIdsFromTier1(
  pairs: Record<string, unknown>[] | undefined,
  ipcPairs: Record<string, unknown>[] | undefined,
): string[] {
  const ids = new Set<string>()
  for (const row of [...(pairs ?? []), ...(ipcPairs ?? [])]) {
    if (typeof row.partner_id === 'string' && row.partner_id) ids.add(row.partner_id)
  }
  return [...ids]
}

const COPYRIGHTED_INSTRUMENTS = new Set<PsychInstrument>([
  'bfi2_ru',
  'hexaco_ru',
  'pvq_ru',
  'pvqrr_ru',
])

const LOCAL_PROMPT_FILE_MAX_BYTES = 1_048_576

const INSTRUMENT_TITLES_RU: Record<string, string> = {
  ipip50_ru: 'IPIP-50, маркеры Большой пятёрки',
  bfi2_ru: 'BFI-2',
  hexaco_ru: 'HEXACO',
  pvq_ru: 'PVQ, портретный опросник ценностей',
  pvqrr_ru: 'PVQ-RR, пересмотренный портретный опросник ценностей',
}

function instrumentTitleRu(instrument: string): string {
  return INSTRUMENT_TITLES_RU[instrument] ?? instrument
}

const SCALE_LABELS_RU: Record<string, string> = {
  extraversion: 'экстраверсия',
  agreeableness: 'доброжелательность',
  conscientiousness: 'добросовестность',
  emotional_stability: 'эмоциональная стабильность',
  intellect: 'интеллект / воображение',
  negative_emotionality: 'негативная эмоциональность',
  open_mindedness: 'открытость опыту',
  sociability: 'общительность',
  assertiveness: 'настойчивость',
  energy_level: 'энергичность',
  compassion: 'сострадание',
  respectfulness: 'уважительность',
  trust: 'доверие',
  organization: 'организованность',
  productiveness: 'продуктивность',
  responsibility: 'ответственность',
  anxiety: 'тревожность',
  depression: 'подавленность',
  emotional_volatility: 'эмоциональная изменчивость',
  intellectual_curiosity: 'интеллектуальное любопытство',
  aesthetic_sensitivity: 'эстетическая чувствительность',
  creative_imagination: 'творческое воображение',
  honesty_humility: 'честность — скромность',
  emotionality: 'эмоциональность',
  openness: 'открытость',
  sincerity: 'искренность',
  fairness: 'справедливость',
  greed_avoidance: 'избегание жадности',
  modesty: 'скромность',
  fearfulness: 'боязливость',
  dependence: 'зависимость',
  sentimentality: 'сентиментальность',
  social_self_esteem: 'социальная самооценка',
  social_boldness: 'социальная смелость',
  liveliness: 'живость',
  forgiveness: 'прощение',
  gentleness: 'мягкость',
  flexibility: 'гибкость',
  patience: 'терпение',
  diligence: 'усердие',
  perfectionism: 'перфекционизм',
  prudence: 'осмотрительность',
  aesthetic_appreciation: 'эстетическая оценка',
  inquisitiveness: 'любознательность',
  creativity: 'креативность',
  unconventionality: 'неконвенциональность',
  altruism: 'альтруизм',
  self_direction: 'самостоятельность',
  stimulation: 'стимуляция',
  hedonism: 'гедонизм',
  achievement: 'достижение',
  power: 'власть',
  security: 'безопасность',
  conformity: 'конформность',
  tradition: 'традиция',
  benevolence: 'благожелательность',
  universalism: 'универсализм',
  self_direction_thought: 'самостоятельность мысли',
  self_direction_action: 'самостоятельность действия',
  power_dominance: 'власть — доминирование',
  power_resources: 'власть — ресурсы',
  face: 'репутация',
  security_personal: 'личная безопасность',
  security_societal: 'общественная безопасность',
  conformity_rules: 'конформность правилам',
  conformity_interpersonal: 'межличностная конформность',
  humility: 'смирение',
  universalism_nature: 'универсализм — природа',
  universalism_concern: 'универсализм — забота',
  universalism_tolerance: 'универсализм — терпимость',
  benevolence_care: 'благожелательность — забота',
  benevolence_dependability: 'благожелательность — надёжность',
}

function scaleLabelRu(key: string): string {
  return SCALE_LABELS_RU[key] ?? key
}

function asBand(value: unknown): { low?: number; high?: number; sem?: number; score?: number } | null {
  if (!value || typeof value !== 'object') return null
  const row = value as Record<string, unknown>
  const low = typeof row.low === 'number' ? row.low : undefined
  const high = typeof row.high === 'number' ? row.high : undefined
  const sem = typeof row.sem === 'number' ? row.sem : undefined
  const score = typeof row.score === 'number' ? row.score : undefined
  if (low === undefined && high === undefined && sem === undefined && score === undefined) return null
  return { low, high, sem, score }
}

function formatScore(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(2)
}

function parseLocalQuestionnairePrompts(
  raw: unknown,
  expectedCount: number,
): string[] | null {
  const collected: string[] = []
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (typeof item === 'string' && item.trim()) collected.push(item.trim())
      else if (item && typeof item === 'object' && typeof (item as { text?: unknown }).text === 'string') {
        const text = (item as { text: string }).text.trim()
        if (text) collected.push(text)
      }
    }
  } else if (raw && typeof raw === 'object') {
    const record = raw as Record<string, unknown>
    if (Array.isArray(record.items)) {
      return parseLocalQuestionnairePrompts(record.items, expectedCount)
    }
    if (Array.isArray(record.prompts)) {
      return parseLocalQuestionnairePrompts(record.prompts, expectedCount)
    }
    for (let index = 1; index <= expectedCount; index += 1) {
      const value = record[String(index)]
      if (typeof value !== 'string' || !value.trim()) return null
      collected.push(value.trim())
    }
  }
  return collected.length === expectedCount ? collected : null
}

function QuestionnaireScoreCard({ row }: { row: PsychQuestionnaireRead }) {
  const keys = Object.keys(row.scores ?? {})
  return (
    <article className="ov-sec" aria-label={`Баллы ${instrumentTitleRu(row.instrument)}`}>
      <p>
        {instrumentTitleRu(row.instrument)}: диапазоны баллов, не тип
        {typeof row.alpha_used === 'number' ? ` · опубликованная α ${row.alpha_used}` : ''}
      </p>
      {keys.length === 0 ? (
        <p className="ov-note">Сервер не вернул шкалы для этой записи.</p>
      ) : (
        <ul>
          {keys.map((key) => {
            const score = row.scores[key]
            const band = asBand(row.bands?.[key])
            return (
              <li key={key}>
                {scaleLabelRu(key)}: {typeof score === 'number' ? formatScore(score) : '—'}
                {band?.low !== undefined && band.high !== undefined
                  ? ` · диапазон [${formatScore(band.low)}; ${formatScore(band.high)}]`
                  : ''}
                {band?.sem !== undefined
                  ? ` · ± стандартная ошибка ${formatScore(band.sem)}`
                  : ''}
              </li>
            )
          })}
        </ul>
      )}
    </article>
  )
}

function FindingBlock({
  title,
  empty,
  rows,
  corpusId,
  snapshotId,
  participantId,
  onOpenSourceAnchor,
  onChallengeClaim,
  onPinFinding,
  pinPending,
}: {
  title: string
  empty: string
  rows: PersonFinding[]
  corpusId: string
  snapshotId: string
  participantId: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
  onChallengeClaim?: (claimId: string) => void
  onPinFinding?: (vars: {
    corpusId: string
    snapshotId: string
    participantId: string
    findingId: string
    title: string
  }) => void
  pinPending?: boolean
}) {
  return (
    <>
      <h5>{title}</h5>
      {rows.length === 0 ? <p className="ov-note">{empty}</p> : null}
      <ul>
        {rows.map((row) => {
          const claimId = backendClaimId(row.id)
          const canPin = findingHasPinnableSpans(row)
          return (
            <li key={row.id}>
              {row.subject_key}: {row.state === 'little_data' ? 'мало данных' : row.state}
              <SpanBadges
                corpusId={corpusId}
                snapshotId={snapshotId}
                spans={spansOfFinding(row)}
                onOpenSourceAnchor={onOpenSourceAnchor}
              />
              {row.state === 'shown' && onPinFinding ? (
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={pinPending || !canPin}
                  title={canPin ? undefined : PIN_UNAVAILABLE_TOOLTIP}
                  onClick={() => {
                    if (!canPin) return
                    onPinFinding({
                      corpusId,
                      snapshotId,
                      participantId,
                      findingId: row.id,
                      title: findingPinTitle(row),
                    })
                  }}
                >
                  Закрепить в исследовании
                </button>
              ) : null}
              {claimId && onChallengeClaim ? (
                <button
                  type="button"
                  className="vw-btn sm"
                  onClick={() => onChallengeClaim(claimId)}
                >
                  Оспорить этот вывод
                </button>
              ) : null}
            </li>
          )
        })}
      </ul>
    </>
  )
}

function SpanBadges({
  corpusId,
  snapshotId,
  spans,
  onOpenSourceAnchor,
}: {
  corpusId: string
  snapshotId: string
  spans: EvidenceSpan[]
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  if (spans.length === 0) return null
  return (
    <span className="profile-spans">
      {spans.map((span, index) => (
        <button
          key={`${span.message_id}:${span.revision_id ?? ''}:${index}`}
          type="button"
          className="ov-link"
          onClick={() =>
            onOpenSourceAnchor?.({
              corpusId,
              snapshotId,
              messageId: span.message_id,
              revisionId: span.revision_id ?? undefined,
              startCodepoint: span.span_start,
              endCodepoint: span.span_end,
            })
          }
        >
          {span.message_id}
          {span.revision_id ? ` / ${span.revision_id}` : ''}
        </button>
      ))}
    </span>
  )
}

function ClaimList({
  items,
  peer,
  corpusId,
  snapshotId,
  onOpenSourceAnchor,
}: {
  items: FactClaim[]
  peer: boolean
  corpusId: string
  snapshotId: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  if (items.length === 0) {
    return <p className="ov-note">В этом срезе показанных утверждений нет.</p>
  }
  return (
    <ul>
      {items.map((item) => (
        <li key={item.id}>
          <strong>{item.thing_norm}</strong>
          <span>
            {' '}
            · {DOMAIN_LABELS[item.domain as FactDomain] ?? item.domain} · {item.slot}
          </span>
          {peer ? (
            <span>
              {' '}
              · сказал {item.speaker_id}
              {item.resolution_method ? ` · способ: ${item.resolution_method}` : ''}
            </span>
          ) : null}
          <SpanBadges
            corpusId={corpusId}
            snapshotId={snapshotId}
            spans={[
              {
                message_id: item.message_id,
                revision_id: item.revision_id,
                span_start: item.span_start,
                span_end: item.span_end,
              },
            ]}
            onOpenSourceAnchor={onOpenSourceAnchor}
          />
        </li>
      ))}
    </ul>
  )
}

export function ParticipantProfileSections({
  corpusId,
  participantId,
  snapshotId,
  onOpenSourceAnchor,
  onChallengeClaim,
}: ParticipantProfileSectionsProps) {
  const queryClient = useQueryClient()
  const scope = `${corpusId}:${participantId}:${snapshotId}`
  const [tab, setTab] = useState<ProfileTab>('habits')
  const [tier2Open, setTier2Open] = useState(false)
  const [grantedConsent, setGrantedConsent] = useState<{ scope: string; id: string } | null>(null)
  const [instrument, setInstrument] = useState<PsychInstrument>('bfi2_ru')
  const [hexacoCount, setHexacoCount] = useState<60 | 100>(60)
  const [answers, setAnswers] = useState<Record<number, number>>({})
  const [trialChoice, setTrialChoice] = useState<string>('')
  const [pinFeedback, setPinFeedback] = useState<string | null>(null)
  const [partnerId, setPartnerId] = useState('')
  const [importedPrompts, setImportedPrompts] = useState<Partial<Record<string, string[]>>>({})
  const [promptImportError, setPromptImportError] = useState<string | null>(null)
  const snapshotReady = snapshotId.trim().length > 0
  const itemCount =
    instrument === 'hexaco_ru' ? hexacoCount : QUESTIONNAIRE_SPECS[instrument].itemCount
  const scale = QUESTIONNAIRE_SPECS[instrument]
  const answersComplete =
    Array.from({ length: itemCount }, (_, index) => answers[index + 1]).every(
      (value) =>
        typeof value === 'number' && value >= scale.min && value <= scale.max,
    )

  const settingsQuery = useQuery({
    queryKey: ['profile-settings', corpusId, participantId],
    queryFn: ({ signal }) => fetchProfileSettings(corpusId, participantId, signal),
    enabled: Boolean(corpusId && participantId),
  })
  const profileQuery = useQuery({
    queryKey: ['person-profile', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPersonProfile(corpusId, participantId, snapshotId, undefined, signal),
    enabled: snapshotReady,
  })
  const profileRunsQuery = useQuery({
    queryKey: ['profile-runs', corpusId, snapshotId],
    queryFn: ({ signal }) => listProfileRuns(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const policyQuery = useQuery({
    queryKey: ['visibility-policy', corpusId],
    queryFn: ({ signal }) => fetchVisibilityPolicy(corpusId, signal),
    enabled: Boolean(corpusId),
  })
  const attributesQuery = useQuery({
    queryKey: ['community-attributes', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchCommunityAttributes(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const factsQuery = useQuery({
    queryKey: ['person-facts', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPersonFacts(corpusId, participantId, snapshotId, undefined, signal),
    enabled: snapshotReady,
  })
  const reviewQuery = useQuery({
    queryKey: ['fact-review-queue', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchFactReviewQueue(corpusId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const storiesQuery = useQuery({
    queryKey: ['person-stories', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPersonStories(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const portraitQuery = useQuery({
    queryKey: ['narrative-portrait', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchNarrativePortrait(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const trialsQuery = useQuery({
    queryKey: ['recognition-trials', corpusId, snapshotId],
    queryFn: ({ signal }) => listRecognitionTrials(corpusId, snapshotId, undefined, signal),
    enabled: snapshotReady,
  })
  const profileRunIdForAccuracy =
    profileQuery.data?.run_id ?? profileRunsQuery.data?.latest?.id ?? null
  const recognitionAccuracyQuery = useQuery({
    queryKey: ['recognition-accuracy', corpusId, snapshotId, profileRunIdForAccuracy],
    queryFn: ({ signal }) =>
      fetchRecognitionAccuracy(corpusId, snapshotId, profileRunIdForAccuracy ?? undefined, signal),
    enabled: snapshotReady && Boolean(profileRunIdForAccuracy),
  })
  const psychSettingsQuery = useQuery({
    queryKey: ['psych-settings', corpusId],
    queryFn: ({ signal }) => fetchPsychSettings(corpusId, signal),
    enabled: Boolean(corpusId),
  })
  const tier1Query = useQuery({
    queryKey: ['psych-tier1', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychTier1(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const tier2Query = useQuery({
    queryKey: ['psych-tier2', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychTier2(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady && tier2Open,
  })
  const loreQuery = useQuery({
    queryKey: ['psych-lore', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychLore(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const questionnairesQuery = useQuery({
    queryKey: ['psych-questionnaires', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychQuestionnaires(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const consentsQuery = useQuery({
    queryKey: ['psych-consents', corpusId, participantId],
    queryFn: ({ signal }) => listPsychConsents(corpusId, participantId, signal),
    enabled: Boolean(corpusId && participantId),
  })
  const idioQuery = useQuery({
    queryKey: ['psych-idio', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychIdiographic(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const copingQuery = useQuery({
    queryKey: ['psych-coping', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychCoping(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const framingQuery = useQuery({
    queryKey: ['psych-framing', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychFraming(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const johariQuery = useQuery({
    queryKey: ['psych-johari', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychJohari(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const narrativeQuery = useQuery({
    queryKey: ['psych-narrative', corpusId, participantId, snapshotId],
    queryFn: ({ signal }) => fetchPsychNarrative(corpusId, participantId, snapshotId, signal),
    enabled: snapshotReady,
  })
  const ipcTurnsQuery = useQuery({
    queryKey: ['psych-ipc-turns', corpusId, participantId, snapshotId, partnerId],
    queryFn: ({ signal }) =>
      fetchPsychIpcTurns(corpusId, participantId, snapshotId, partnerId, signal),
    enabled: snapshotReady && partnerId.trim().length > 0,
  })

  const invalidateScope = (scope: {
    corpusId: string
    participantId: string
    snapshotId: string
  }) => {
    void queryClient.invalidateQueries({
      queryKey: ['profile-settings', scope.corpusId, scope.participantId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['person-profile', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['person-facts', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({ queryKey: ['visibility-policy', scope.corpusId] })
    void queryClient.invalidateQueries({ queryKey: ['psych-settings', scope.corpusId] })
    void queryClient.invalidateQueries({
      queryKey: ['psych-tier2', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['recognition-trials', scope.corpusId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['recognition-accuracy', scope.corpusId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['fact-review-queue', scope.corpusId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-questionnaires', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-consents', scope.corpusId, scope.participantId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['profile-runs', scope.corpusId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-tier1', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-lore', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-idio', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-coping', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-framing', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-johari', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['psych-narrative', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['community-attributes', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['person-stories', scope.corpusId, scope.participantId, scope.snapshotId],
    })
    void queryClient.invalidateQueries({
      queryKey: ['narrative-portrait', scope.corpusId, scope.participantId, scope.snapshotId],
    })
  }
  const invalidate = () => invalidateScope({ corpusId, participantId, snapshotId })

  useEffect(() => {
    setAnswers({})
    setPinFeedback(null)
  }, [corpusId, participantId, snapshotId])

  const consentScope = `${corpusId}:${participantId}`
  const scopedGrantedConsentId =
    grantedConsent?.scope === consentScope ? grantedConsent.id : null
  const consentId =
    consentsQuery.data !== undefined
      ? consentsQuery.data.active_consent_id
      : scopedGrantedConsentId

  const settingsMutation = useMutation({
    mutationFn: (payload: { profile_off?: boolean; local_portrait_llm?: boolean }) =>
      putScopedProfileSettings(corpusId, participantId, payload),
    onSuccess: invalidate,
  })
  const policyMutation = useMutation({
    mutationFn: (payload: {
      domains_visible?: Record<string, boolean>
      public_safe_view?: boolean
      hours_visible?: boolean
      local_schema_extract?: boolean
    }) => putVisibilityPolicy(corpusId, payload),
    onSuccess: invalidate,
  })
  const profileRunMutation = useMutation({
    mutationFn: () => createProfileRun(corpusId, { snapshot_id: snapshotId }),
    onSuccess: invalidate,
  })
  const profileF2Mutation = useMutation({
    mutationFn: (runId: string) => runProfileF2(corpusId, runId),
    onSuccess: invalidate,
  })
  const factRunMutation = useMutation({
    mutationFn: () => createProfileFactRun(corpusId, snapshotId),
    onSuccess: invalidate,
  })
  const psychRunMutation = useMutation({
    mutationFn: () => createPsychRun(corpusId, snapshotId),
    onSuccess: invalidate,
  })
  const psychFrontierMutation = useMutation({
    mutationFn: () => createPsychFrontierRun(corpusId, { snapshot_id: snapshotId }),
    onSuccess: invalidate,
  })
  const reviewMutation = useMutation({
    mutationFn: (payload: {
      claim_table: 'self' | 'peer'
      claim_id: string
      action: 'confirm' | 'reject'
    }) => createFactReview(corpusId, { snapshot_id: snapshotId, ...payload }),
    onSuccess: invalidate,
  })
  const trialMutation = useMutation({
    mutationFn: (payload: { trialId: string; chosen_id: string }) =>
      submitRecognitionTrial(corpusId, payload.trialId, {
        snapshot_id: snapshotId,
        chosen_id: payload.chosen_id,
      }),
    onSuccess: invalidate,
  })
  const pinFindingMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      snapshotId: string
      participantId: string
      findingId: string
      title: string
    }) =>
      pinProfileFinding(vars.corpusId, {
        snapshot_id: vars.snapshotId,
        source_kind: 'profile_finding',
        source_id: vars.findingId,
        title: vars.title,
      }),
    onSuccess: (_row, vars) => {
      if (
        vars.corpusId !== corpusId ||
        vars.participantId !== participantId ||
        vars.snapshotId !== snapshotId
      ) {
        return
      }
      setPinFeedback('Вывод закреплён в исследовании.')
      void queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] })
    },
    onError: (error, vars) => {
      if (
        vars.corpusId !== corpusId ||
        vars.participantId !== participantId ||
        vars.snapshotId !== snapshotId
      ) {
        return
      }
      setPinFeedback(mapProfilePinErrorRu(error))
    },
  })
  const psychSettingsMutation = useMutation({
    mutationFn: (tier2_on: boolean) => putPsychSettings(corpusId, { tier2_on }),
    onSuccess: () => {
      setTier2Open(true)
      invalidate()
    },
  })
  const consentMutation = useMutation({
    mutationFn: (vars: { corpusId: string; participantId: string }) =>
      createPsychConsent(vars.corpusId, vars.participantId),
    onSuccess: (row, vars) => {
      setGrantedConsent({ scope: `${vars.corpusId}:${vars.participantId}`, id: row.id })
      queryClient.setQueryData(['psych-consents', vars.corpusId, vars.participantId], {
        corpus_id: vars.corpusId,
        participant_id: vars.participantId,
        items: [
          {
            id: row.id,
            instrument: '',
            granted_at: null,
            withdrawn_at: null,
            active: true,
          },
        ],
        active_consent_id: row.id,
      })
      void queryClient.invalidateQueries({
        queryKey: ['psych-consents', vars.corpusId, vars.participantId],
      })
    },
  })
  const withdrawMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      participantId: string
      snapshotId: string
      consentId: string
    }) => withdrawPsychConsent(vars.corpusId, vars.consentId),
    onSuccess: (_row, vars) => {
      setGrantedConsent((current) =>
        current?.scope === `${vars.corpusId}:${vars.participantId}` ? null : current,
      )
      queryClient.setQueryData(['psych-consents', vars.corpusId, vars.participantId], {
        corpus_id: vars.corpusId,
        participant_id: vars.participantId,
        items: [],
        active_consent_id: null,
      })
      invalidateScope(vars)
    },
  })
  const questionnaireMutation = useMutation({
    mutationFn: () => {
      if (!consentId) throw new Error('consent_required')
      const payload: number[] = []
      for (let index = 1; index <= itemCount; index += 1) {
        const value = answers[index]
        if (typeof value !== 'number' || value < scale.min || value > scale.max) {
          throw new Error('answer_out_of_range')
        }
        payload.push(value)
      }
      return createPsychQuestionnaire(corpusId, participantId, {
        consent_id: consentId,
        instrument,
        answers: payload,
      })
    },
    onSuccess: invalidate,
  })
  const correctionMutation = useMutation({
    mutationFn: (payload: { kind: string; subject_key: string }) =>
      createProfileCorrection(corpusId, participantId, {
        kind: payload.kind,
        subject_key: payload.subject_key,
        action: 'hide',
        made_by: 'owner',
      }),
    onSuccess: invalidate,
  })

  const profile = profileQuery.data
  const settings = settingsQuery.data
  const policy = policyQuery.data
  const suppressedReason =
    profile?.reason === 'profile_off' || profile?.profile_off
      ? 'profile_off'
      : profile?.reason === 'reserved' || profile?.state === 'reserved'
        ? 'reserved'
        : settings?.profile_off
          ? 'profile_off'
          : null

  const hoursVisible = policy?.hours_visible !== false
  const measures = (profile?.measures ?? []).filter(
    (row: PersonMeasure) => hoursVisible || row.measure !== 'f3_t2_peak_hour',
  )
  const findings = (profile?.findings ?? []).filter((row: PersonFinding) => {
    if (hoursVisible) return true
    return row.kind !== 'f3_t2_hours'
  })
  const hoursFinding = (profile?.findings ?? []).find((row) => row.kind === 'f3_t2_hours')
  const hoursPayload = asRecord(hoursFinding?.payload)
  const ifThen = findings.filter((row) => row.kind === 'if_then' || row.kind === 'p12')
  const pairs = findings.filter((row) => row.kind === 'pair' || row.kind === 'p14')
  const ownWords = findings.filter((row) => row.kind === 'own_word')
  const jokes = findings.filter((row) => row.kind === 'p9_jokes')
  const topics = findings.filter((row) => row.kind === 'topic')
  const knownPartners = partnerIdsFromTier1(
    tier1Query.data?.pairs,
    tier1Query.data?.ipc_pairs,
  )
  const loadingAny =
    snapshotReady &&
    (profileQuery.isLoading ||
      factsQuery.isLoading ||
      portraitQuery.isLoading ||
      tier1Query.isLoading)
  const profileMissing = isMissingRunError(profileQuery.error, 'profile_run_not_found')
  const psychMissing = isMissingRunError(tier1Query.error, 'psych_run_not_found')
  const profileRunId = profile?.run_id ?? profileRunsQuery.data?.latest?.id ?? null
  const firstError =
    (profileMissing ? null : profileQuery.error) ??
    factsQuery.error ??
    portraitQuery.error ??
    attributesQuery.error ??
    storiesQuery.error ??
    trialsQuery.error ??
    (psychMissing ? null : tier1Query.error) ??
    johariQuery.error ??
    narrativeQuery.error ??
    ipcTurnsQuery.error
  const reservedTrial = (trialsQuery.data?.trials ?? []).find((trial) => trial.state === 'reserved')
  const reviewItems = (reviewQuery.data?.items ?? []).filter((item) => item.target_id === participantId)
  const moralOthersOn = psychSettingsQuery.data?.moral_discourse_others_on === true
  const discourseHits = (tier1Query.data?.discourse_hits ?? []).filter(
    (hit) => moralOthersOn || hit.source !== 'other',
  )

  const johariByQuadrant: Record<string, NonNullable<typeof johariQuery.data>['items']> = {
    open: [],
    blind: [],
    hidden: [],
    unknown: [],
  }
  for (const item of johariQuery.data?.items ?? []) {
    const key = item.quadrant && item.quadrant in johariByQuadrant ? item.quadrant : 'unknown'
    johariByQuadrant[key] = [...(johariByQuadrant[key] ?? []), item]
  }

  return (
    <section className="portrait-panel" aria-label="Профиль участника" data-scope={scope}>
      <header className="ov-head">
        <h3>Профиль участника</h3>
        <p className="ov-note">Наблюдения по этому архиву, не оценка человека.</p>
      </header>

      <div className="ov-window" aria-label="Настройки и конфиденциальность">
        <label>
          <input
            type="checkbox"
            checked={Boolean(settings?.profile_off)}
            disabled={settingsMutation.isPending}
            onChange={(event) =>
              settingsMutation.mutate({ profile_off: event.currentTarget.checked })
            }
          />{' '}
          Скрыть профиль
        </label>
        <label>
          <input
            type="checkbox"
            checked={Boolean(settings?.local_portrait_llm)}
            disabled={settingsMutation.isPending}
            onChange={(event) =>
              settingsMutation.mutate({ local_portrait_llm: event.currentTarget.checked })
            }
          />{' '}
          Локальная модель для словесного портрета (по умолчанию выключена)
        </label>
        {settingsMutation.isError ? (
          <p className="search-banner error" role="alert">
            {queryErrorText(settingsMutation.error)}
          </p>
        ) : null}
      </div>

      {suppressedReason === 'profile_off' ? (
        <p className="search-banner info" role="status">
          Профиль скрыт настройкой участника.
        </p>
      ) : null}
      {suppressedReason === 'reserved' ? (
        <p className="search-banner info" role="status">
          Профиль отложен для слепой проверки узнавания (W-7). Письменные наблюдения скрыты до
          завершения раундов.
        </p>
      ) : null}

      {!snapshotReady ? (
        <p className="search-banner error" role="alert">
          Снимок не выбран: запросы профиля не отправляются.
        </p>
      ) : null}
      {loadingAny ? (
        <p className="ov-note" role="status">
          Загрузка разделов профиля…
        </p>
      ) : null}
      {firstError ? (
        <p className="search-banner error" role="alert">
          {queryErrorText(firstError)}
        </p>
      ) : null}

      {(() => {
        const accuracy = recognitionAccuracyQuery.data
        if (!accuracy) return null
        if (!accuracy.rounds_finished && suppressedReason !== 'reserved') return null
        return (
          <section aria-label="Точность слепого узнавания">
            <h4>Точность узнавания</h4>
            {accuracy.rounds_finished ? (
              <>
                <p>
                  Верно {formatAccuracyNumber(accuracy.n_correct)} из{' '}
                  {formatAccuracyNumber(accuracy.n_total)}. Точечная оценка:{' '}
                  {formatAccuracyNumber(accuracy.point_estimate ?? accuracy.accuracy)}.
                </p>
                <p>
                  Интервал Уилсона 95%: {formatAccuracyInterval(accuracy.wilson_95)}. Интервал
                  Клоппера–Пирсона 95%: {formatAccuracyInterval(accuracy.clopper_pearson_95)}.
                </p>
                <p>
                  Порог проверки:{' '}
                  {accuracy.meets_threshold === true
                    ? 'достигнут'
                    : accuracy.meets_threshold === false
                      ? 'не достигнут'
                      : 'нет данных'}
                  .
                </p>
              </>
            ) : (
              <p className="ov-note">
                Точность слепого узнавания появится после завершения обоих раундов. До этого числа
                скрыты.
              </p>
            )}
          </section>
        )
      })()}

      {suppressedReason === 'reserved' && reservedTrial ? (
        <section aria-label="Слепая проверка узнавания">
          <h4>Проверка узнавания</h4>
          <p className="ov-note">
            Кандидаты показаны без имени и без идентификатора участника. Выберите непрозрачный
            вариант.
          </p>
          <ul>
            {(reservedTrial.candidates?.options ?? []).map((option) => (
              <li key={option.candidate_id}>
                <label>
                  <input
                    type="radio"
                    name={`trial-${reservedTrial.id}`}
                    value={option.candidate_id}
                    checked={trialChoice === option.candidate_id}
                    onChange={() => setTrialChoice(option.candidate_id)}
                  />{' '}
                  Кандидат {option.candidate_id}
                </label>
                <ul>
                  {option.lines.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
          <button
            type="button"
            className="vw-btn sm"
            disabled={!trialChoice || trialMutation.isPending}
            onClick={() =>
              trialMutation.mutate({ trialId: reservedTrial.id, chosen_id: trialChoice })
            }
          >
            Отправить выбор
          </button>
        </section>
      ) : null}

      {suppressedReason ? null : (
        <>
          <div role="tablist" aria-label="Разделы профиля">
            {TABS.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={tab === item.id}
                className="vw-btn sm"
                onClick={() => setTab(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>

          {tab === 'habits' ? (
            <section aria-label="Привычки и ситуации">
              <h4>Привычки и ситуации</h4>
              {profileQuery.isLoading ? <p role="status">Загрузка привычек…</p> : null}
              {profileMissing ? (
                <div>
                  <p className="ov-note" role="status">
                    Профиль ещё не рассчитан
                  </p>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={profileRunMutation.isPending}
                    onClick={() => profileRunMutation.mutate()}
                  >
                    Рассчитать профиль
                  </button>
                  {profileRunMutation.isError ? (
                    <p className="search-banner error" role="alert">
                      {queryErrorText(profileRunMutation.error)}
                    </p>
                  ) : null}
                </div>
              ) : null}
              {profileQuery.isError && !profileMissing ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(profileQuery.error)}
                </p>
              ) : null}
              {profileRunId ? (
                <p>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={profileF2Mutation.isPending}
                    onClick={() => profileF2Mutation.mutate(profileRunId)}
                  >
                    Рассчитать узнавание
                  </button>
                  {profileF2Mutation.isError ? (
                    <span className="search-banner error" role="alert">
                      {queryErrorText(profileF2Mutation.error)}
                    </span>
                  ) : null}
                </p>
              ) : null}
              <ul>
                {measures.map((row) => (
                  <li key={`${row.measure}:${row.period}`}>
                    {MEASURE_LABELS[row.measure] ?? row.word ?? row.measure}: 90% ДИ{' '}
                    {formatRange(row.low, row.high)}
                    {row.days != null ? ` · ${row.days} дн.` : ''}
                    <button
                      type="button"
                      className="ov-link"
                      onClick={() =>
                        correctionMutation.mutate({ kind: 'measure', subject_key: row.measure })
                      }
                    >
                      Скрыть наблюдение
                    </button>
                  </li>
                ))}
              </ul>
              {hoursVisible && hoursPayload ? (
                <div>
                  <h5>Распределение активности за 24 часа и 7 дней</h5>
                  <p className="ov-note">
                    Часы показывают, когда сообщения попали в архив, а не сон.
                  </p>
                  <ul>
                    {Array.isArray(hoursPayload.hour_histogram)
                      ? hoursPayload.hour_histogram.map((item) => {
                          const row = asRecord(item)
                          if (!row) return null
                          return (
                            <li key={String(row.hour)}>
                              {String(row.label ?? row.hour)}: {String(row.count ?? 0)}
                            </li>
                          )
                        })
                      : null}
                  </ul>
                  <ul>
                    {Array.isArray(hoursPayload.weekday_histogram)
                      ? hoursPayload.weekday_histogram.map((item) => {
                          const row = asRecord(item)
                          if (!row) return null
                          return (
                            <li key={String(row.weekday)}>
                              {String(row.label ?? row.weekday)}: {String(row.count ?? 0)}
                            </li>
                          )
                        })
                      : null}
                  </ul>
                </div>
              ) : (
                <p className="ov-note">Часы сообщений скрыты политикой видимости.</p>
              )}
              {pinFeedback ? (
                <p className="ov-note" role="status">
                  {pinFeedback}
                </p>
              ) : null}
              <FindingBlock
                title="Свои слова"
                empty="Показанных своих слов нет."
                rows={ownWords}
                corpusId={corpusId}
                snapshotId={snapshotId}
                participantId={participantId}
                onOpenSourceAnchor={onOpenSourceAnchor}
                onChallengeClaim={onChallengeClaim}
                onPinFinding={(vars) => pinFindingMutation.mutate(vars)}
                pinPending={
                  pinFindingMutation.isPending &&
                  pinFindingMutation.variables?.corpusId === corpusId &&
                  pinFindingMutation.variables?.snapshotId === snapshotId &&
                  pinFindingMutation.variables?.participantId === participantId
                }
              />
              <FindingBlock
                title="Шутки по знакам чата"
                empty="Показанных шуток нет."
                rows={jokes}
                corpusId={corpusId}
                snapshotId={snapshotId}
                participantId={participantId}
                onOpenSourceAnchor={onOpenSourceAnchor}
                onChallengeClaim={onChallengeClaim}
                onPinFinding={(vars) => pinFindingMutation.mutate(vars)}
                pinPending={
                  pinFindingMutation.isPending &&
                  pinFindingMutation.variables?.corpusId === corpusId &&
                  pinFindingMutation.variables?.snapshotId === snapshotId &&
                  pinFindingMutation.variables?.participantId === participantId
                }
              />
              <FindingBlock
                title="Темы"
                empty="Показанных тем нет."
                rows={topics}
                corpusId={corpusId}
                snapshotId={snapshotId}
                participantId={participantId}
                onOpenSourceAnchor={onOpenSourceAnchor}
                onChallengeClaim={onChallengeClaim}
                onPinFinding={(vars) => pinFindingMutation.mutate(vars)}
                pinPending={
                  pinFindingMutation.isPending &&
                  pinFindingMutation.variables?.corpusId === corpusId &&
                  pinFindingMutation.variables?.snapshotId === snapshotId &&
                  pinFindingMutation.variables?.participantId === participantId
                }
              />
              <FindingBlock
                title="Ситуации «если — тогда»"
                empty="Показанных ситуаций нет."
                rows={ifThen}
                corpusId={corpusId}
                snapshotId={snapshotId}
                participantId={participantId}
                onOpenSourceAnchor={onOpenSourceAnchor}
                onChallengeClaim={onChallengeClaim}
                onPinFinding={(vars) => pinFindingMutation.mutate(vars)}
                pinPending={
                  pinFindingMutation.isPending &&
                  pinFindingMutation.variables?.corpusId === corpusId &&
                  pinFindingMutation.variables?.snapshotId === snapshotId &&
                  pinFindingMutation.variables?.participantId === participantId
                }
              />
              <FindingBlock
                title="Пары"
                empty="Показанных парных линий нет."
                rows={pairs}
                corpusId={corpusId}
                snapshotId={snapshotId}
                participantId={participantId}
                onOpenSourceAnchor={onOpenSourceAnchor}
                onChallengeClaim={onChallengeClaim}
                onPinFinding={(vars) => pinFindingMutation.mutate(vars)}
                pinPending={
                  pinFindingMutation.isPending &&
                  pinFindingMutation.variables?.corpusId === corpusId &&
                  pinFindingMutation.variables?.snapshotId === snapshotId &&
                  pinFindingMutation.variables?.participantId === participantId
                }
              />
              <h5>В этом чате</h5>
              <ul>
                {(attributesQuery.data?.items ?? []).map((row) => (
                  <li key={row.id}>
                    {MEASURE_LABELS[row.measure] ?? row.measure} · {row.period}: 90% ДИ{' '}
                    {formatRange(row.low, row.high)}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {tab === 'facts' ? (
            <section aria-label="Факты о человеке">
              <h4>Факты о человеке</h4>
              <p>
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={factRunMutation.isPending}
                  onClick={() => factRunMutation.mutate()}
                >
                  Рассчитать факты
                </button>
              </p>
              {factRunMutation.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(factRunMutation.error)}
                </p>
              ) : null}
              <fieldset>
                <legend>Политика видимости доменов</legend>
                {FACT_DOMAINS.map((domain) => (
                  <label key={domain}>
                    <input
                      type="checkbox"
                      checked={policy?.domains_visible?.[domain] !== false}
                      disabled={policyMutation.isPending}
                      onChange={(event) => {
                        const next = { ...(policy?.domains_visible ?? {}) }
                        for (const key of FACT_DOMAINS) {
                          if (next[key] === undefined) next[key] = true
                        }
                        next[domain] = event.currentTarget.checked
                        policyMutation.mutate({ domains_visible: next })
                      }}
                    />{' '}
                    {DOMAIN_LABELS[domain]}
                  </label>
                ))}
                <label>
                  <input
                    type="checkbox"
                    checked={Boolean(policy?.public_safe_view)}
                    disabled={policyMutation.isPending}
                    onChange={(event) =>
                      policyMutation.mutate({ public_safe_view: event.currentTarget.checked })
                    }
                  />{' '}
                  Публичный безопасный вид
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={policy?.hours_visible !== false}
                    disabled={policyMutation.isPending}
                    onChange={(event) =>
                      policyMutation.mutate({ hours_visible: event.currentTarget.checked })
                    }
                  />{' '}
                  Показывать распределение по часам
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={Boolean(policy?.local_schema_extract)}
                    disabled={policyMutation.isPending}
                    onChange={(event) =>
                      policyMutation.mutate({ local_schema_extract: event.currentTarget.checked })
                    }
                  />{' '}
                  Локальное извлечение схемы
                </label>
              </fieldset>
              {policyMutation.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(policyMutation.error)}
                </p>
              ) : null}

              <section aria-label="Сказано о себе">
                <h5>Сказано о себе</h5>
                <ClaimList
                  items={factsQuery.data?.track_a.items ?? []}
                  peer={false}
                  corpusId={corpusId}
                  snapshotId={snapshotId}
                  onOpenSourceAnchor={onOpenSourceAnchor}
                />
              </section>
              <section aria-label="Сказано другими">
                <h5>Сказано другими</h5>
                <ClaimList
                  items={factsQuery.data?.track_b.items ?? []}
                  peer
                  corpusId={corpusId}
                  snapshotId={snapshotId}
                  onOpenSourceAnchor={onOpenSourceAnchor}
                />
              </section>
              <section aria-label="Сверка">
                <h5>Сверка</h5>
                <p className="ov-note">
                  Сверка показывает состояние ссылок. Третья сводная фраза не строится.
                </p>
                <ul>
                  {(factsQuery.data?.reconciliation.items ?? []).map((item) => (
                    <li key={item.id}>
                      {item.domain} · {item.slot} · {item.thing_norm} · состояние {item.state}
                      {item.state === 'tension' || item.state === 'divergent'
                        ? ' · стороны расходятся, обе ссылки открываются'
                        : ''}
                    </li>
                  ))}
                </ul>
              </section>
              <section aria-label="Очередь проверки фактов">
                <h5>Очередь проверки</h5>
                {reviewItems.length === 0 ? (
                  <p className="ov-note">Открытых пунктов очереди нет.</p>
                ) : null}
                <ul>
                  {reviewItems.map((item) => (
                    <li key={item.claim_id}>
                      {item.thing_norm} · {item.provenance}
                      <button
                        type="button"
                        className="vw-btn sm"
                        onClick={() =>
                          reviewMutation.mutate({
                            claim_table: item.claim_table,
                            claim_id: item.claim_id,
                            action: 'confirm',
                          })
                        }
                      >
                        Подтвердить
                      </button>
                      {backendClaimId(item.claim_id) && onChallengeClaim ? (
                        <button
                          type="button"
                          className="vw-btn sm"
                          onClick={() => onChallengeClaim(item.claim_id)}
                        >
                          Оспорить этот вывод
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="vw-btn sm"
                        onClick={() =>
                          reviewMutation.mutate({
                            claim_table: item.claim_table,
                            claim_id: item.claim_id,
                            action: 'reject',
                          })
                        }
                      >
                        Отклонить
                      </button>
                    </li>
                  ))}
                </ul>
              </section>
            </section>
          ) : null}

          {tab === 'portrait' ? (
            <section aria-label="Словесный портрет">
              <h4>Словесный портрет</h4>
              {(portraitQuery.data?.suppressed_barnum_count ?? 0) > 0 ? (
                <p className="search-banner info" role="status">
                  Скрыто шаблонов низкой специфичности (S {'<'} 0,35):{' '}
                  {portraitQuery.data?.suppressed_barnum_count}. Это шаблоны Барнума, которые
                  подходят почти любому человеку, поэтому они не показаны как наблюдение об этом
                  участнике.
                </p>
              ) : null}
              {(portraitQuery.data?.sentences ?? []).map((sentence, index) => (
                <p key={`${sentence.template_id ?? 's'}:${index}`}>
                  {sentence.text}{' '}
                  <SpanBadges
                    corpusId={corpusId}
                    snapshotId={snapshotId}
                    spans={sentence.evidence ?? []}
                    onOpenSourceAnchor={onOpenSourceAnchor}
                  />
                </p>
              ))}
              {portraitQuery.data?.reason === 'little_data' ? (
                <p className="ov-note">Данных мало: линия не показывается.</p>
              ) : null}
              <h5>Рассказы</h5>
              <ul>
                {(storiesQuery.data?.stories ?? []).map((story, index) => (
                  <li key={`story-${index}`}>
                    Даты: {(story.dates ?? []).join(', ') || 'нет дат'}
                    <SpanBadges
                      corpusId={corpusId}
                      snapshotId={snapshotId}
                      spans={story.evidence ?? []}
                      onOpenSourceAnchor={onOpenSourceAnchor}
                    />
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {tab === 'psych' ? (
            <section aria-label="Наблюдаемая психология">
              <h4>Наблюдаемая психология</h4>
              {psychMissing ? (
                <div>
                  <p className="ov-note" role="status">
                    Наблюдаемый психопрофиль ещё не рассчитан
                  </p>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={psychRunMutation.isPending}
                    onClick={() => psychRunMutation.mutate()}
                  >
                    Рассчитать наблюдаемую психологию
                  </button>
                  {psychRunMutation.isError ? (
                    <p className="search-banner error" role="alert">
                      {queryErrorText(psychRunMutation.error)}
                    </p>
                  ) : null}
                </div>
              ) : (
                <p>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={psychRunMutation.isPending}
                    onClick={() => psychRunMutation.mutate()}
                  >
                    Рассчитать наблюдаемую психологию
                  </button>
                  {psychRunMutation.isError ? (
                    <span className="search-banner error" role="alert">
                      {queryErrorText(psychRunMutation.error)}
                    </span>
                  ) : null}
                </p>
              )}
              <p className="ov-note">
                Показаны плотности наблюдаемых действий за день, не имена черт.
              </p>
              <h5>Плотности действий</h5>
              <ul>
                {(tier1Query.data?.density ?? []).map((row) => (
                  <li key={row.family_id}>
                    {FAMILY_LABELS[row.family_id] ?? row.family_id}: типичная доля{' '}
                    {row.mu_mean ?? row.mu_eb ?? '—'}, разброс {row.sigma ?? '—'}, 90% ДИ{' '}
                    {formatRange(row.low, row.high)}
                  </li>
                ))}
              </ul>
              <h5>Сигнатуры ситуаций</h5>
              <ul>
                {(tier1Query.data?.caps ?? []).map((row, index) => (
                  <li key={`${row.act_id}:${index}`}>
                    {row.act_id} в ситуации {row.situation_key ?? row.situation_kind}: {row.state}
                  </li>
                ))}
              </ul>
              <h5>Межличностный клин агентность × общность</h5>
              {tier1Query.data?.ipc ? (
                <p>
                  агентность {tier1Query.data.ipc.agency ?? '—'} (
                  {formatRange(tier1Query.data.ipc.agency_low, tier1Query.data.ipc.agency_high)}),
                  общность {tier1Query.data.ipc.communion ?? '—'} (
                  {formatRange(
                    tier1Query.data.ipc.communion_low,
                    tier1Query.data.ipc.communion_high,
                  )}
                  )
                  {tier1Query.data.ipc.wedge_octants?.length
                    ? ` · клин: ${tier1Query.data.ipc.wedge_octants.join(', ')}`
                    : ''}
                </p>
              ) : (
                <p className="ov-note">Осей IPC пока нет.</p>
              )}
              <h5>Пары Tier 1</h5>
              {(tier1Query.data?.pairs ?? []).length === 0 ? (
                <p className="ov-note">Парных мер пока нет.</p>
              ) : (
                <ul>
                  {(tier1Query.data?.pairs ?? []).map((row, index) => (
                    <li key={`${String(row.partner_id)}:${String(row.measure)}:${index}`}>
                      {String(row.partner_id ?? '—')} · {String(row.measure ?? 'мера')} ·{' '}
                      {String(row.value ?? '—')} · {String(row.state ?? '')}
                      {typeof row.caveat === 'string' ? ` · ${row.caveat}` : ''}
                    </li>
                  ))}
                </ul>
              )}
              <h5>Пары IPC</h5>
              {(tier1Query.data?.ipc_pairs ?? []).length === 0 ? (
                <p className="ov-note">Парных осей IPC пока нет.</p>
              ) : (
                <ul>
                  {(tier1Query.data?.ipc_pairs ?? []).map((row, index) => (
                    <li key={`${String(row.partner_id)}:ipc:${index}`}>
                      {String(row.partner_id ?? '—')} · агентность {String(row.agency ?? '—')} ·
                      общность {String(row.communion ?? '—')} · {String(row.state ?? '')}
                    </li>
                  ))}
                </ul>
              )}
              <h5>Дискурс</h5>
              <ul>
                {(tier1Query.data?.discourse ?? []).map((row) => (
                  <li key={`${row.scheme}:${row.label}`}>
                    {row.scheme} · {row.label}: {row.messages ?? 0} сообщ.
                  </li>
                ))}
              </ul>
              <ul>
                {discourseHits.map((hit, index) => (
                  <li key={`${hit.message_id}:${index}`}>
                    {hit.scheme} · {hit.label}
                    <SpanBadges
                      corpusId={corpusId}
                      snapshotId={snapshotId}
                      spans={[hit]}
                      onOpenSourceAnchor={onOpenSourceAnchor}
                    />
                  </li>
                ))}
              </ul>

              <h5>Вероятностные оси</h5>
              <p className="ov-note">По умолчанию выключены. Это не тип личности.</p>
              <button
                type="button"
                className="vw-btn sm"
                onClick={() => {
                  setTier2Open(true)
                  psychSettingsMutation.mutate(true)
                }}
              >
                Включить вероятностные оси
              </button>
              {tier2Open ? (
                <div>
                  <p>{tier2Query.data?.caveat ?? 'Экспериментальная проекция. Это не тип личности.'}</p>
                  {(tier2Query.data?.lenses ?? []).map((lens) => {
                    const blob = JSON.stringify(lens)
                    if (MBTI_RE.test(blob) || 'quadra' in (lens.payload ?? {})) {
                      return (
                        <p key={lens.lens} className="ov-note">
                          Линза скрыта: полезная нагрузка содержала запрещённый код.
                        </p>
                      )
                    }
                    return (
                      <article key={lens.lens}>
                        <strong>{lens.lens}</strong>
                        <span>
                          {' '}
                          энтропия {lens.entropy ?? lens.entropy_norm ?? '—'}
                          {lens.badge ? ` · ${lens.badge}` : ' · конструктивная валидность не заявлена'}
                        </span>
                      </article>
                    )
                  })}
                </div>
              ) : (
                <p className="ov-note">Вероятностные оси выключены.</p>
              )}

              <h5>Опросники по согласию</h5>
              <button
                type="button"
                className="vw-btn sm"
                disabled={consentMutation.isPending}
                onClick={() => consentMutation.mutate({ corpusId, participantId })}
              >
                Дать согласие
              </button>
              {consentsQuery.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(consentsQuery.error)}
                </p>
              ) : null}
              {consentMutation.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(consentMutation.error)}
                </p>
              ) : null}
              {withdrawMutation.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(withdrawMutation.error)}
                </p>
              ) : null}
              {questionnaireMutation.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(questionnaireMutation.error)}
                </p>
              ) : null}
              {consentId ? (
                <>
                  <label>
                    Инструмент{' '}
                    <select
                      value={instrument}
                      onChange={(event) => {
                        setInstrument(event.currentTarget.value as PsychInstrument)
                        setAnswers({})
                        setPromptImportError(null)
                      }}
                    >
                      {INSTRUMENTS.map((item) => (
                        <option key={item} value={item}>
                          {item}
                        </option>
                      ))}
                    </select>
                  </label>
                  {instrument === 'hexaco_ru' ? (
                    <label>
                      Длина HEXACO{' '}
                      <select
                        value={hexacoCount}
                        onChange={(event) => {
                          setHexacoCount(Number(event.currentTarget.value) === 100 ? 100 : 60)
                          setAnswers({})
                        }}
                      >
                        <option value={60}>60</option>
                        <option value={100}>100</option>
                      </select>
                    </label>
                  ) : null}
                  {instrument === 'ipip50_ru' ? (
                    <p className="ov-note">{IPIP50_RU_PUBLIC_DOMAIN_NOTICE}</p>
                  ) : null}
                  {COPYRIGHTED_INSTRUMENTS.has(instrument) ? (
                    <div>
                      <p className="ov-note">
                        Тексты пунктов BFI-2, HEXACO-60/100 и PVQ / PVQ-RR защищены авторским правом
                        и не входят в эту сборку. Если у вас есть лицензированные локальные
                        формулировки, загрузите JSON только в этом браузере: файл не отправляется на
                        сервер и не сохраняется в репозитории. Без файла остаются номера пунктов.
                      </p>
                      <label>
                        Локальный JSON с формулировками пунктов{' '}
                        <input
                          type="file"
                          accept="application/json"
                          aria-label="Локальный JSON с формулировками пунктов"
                          onChange={(event) => {
                            const file = event.currentTarget.files?.[0]
                            event.currentTarget.value = ''
                            if (!file) return
                            if (file.size > LOCAL_PROMPT_FILE_MAX_BYTES) {
                              setPromptImportError(
                                'Файл больше 1 МиБ. Выберите меньший JSON; файл остаётся только в браузере.',
                              )
                              return
                            }
                            const reader = new FileReader()
                            reader.onload = () => {
                              try {
                                const parsed = parseLocalQuestionnairePrompts(
                                  JSON.parse(String(reader.result ?? '')) as unknown,
                                  itemCount,
                                )
                                if (!parsed) {
                                  setPromptImportError(
                                    `Нужен JSON с ${itemCount} непустыми формулировками. Файл остаётся только в браузере.`,
                                  )
                                  return
                                }
                                setImportedPrompts((current) => ({
                                  ...current,
                                  [`${instrument}:${itemCount}`]: parsed,
                                }))
                                setPromptImportError(null)
                              } catch {
                                setPromptImportError(
                                  'Не удалось прочитать JSON. Файл остаётся только в браузере.',
                                )
                              }
                            }
                            reader.onerror = () => {
                              setPromptImportError(
                                'Не удалось прочитать JSON. Файл остаётся только в браузере.',
                              )
                            }
                            reader.readAsText(file)
                          }}
                        />
                      </label>
                      {promptImportError ? (
                        <p className="search-banner error" role="alert">
                          {promptImportError}
                        </p>
                      ) : null}
                    </div>
                  ) : null}
                  <p className="ov-note">
                    Ответьте на все {itemCount} пунктов шкалы {scale.min}–{scale.max}.
                  </p>
                  <ol>
                    {Array.from({ length: itemCount }, (_, index) => {
                      const item = index + 1
                      const imported = importedPrompts[`${instrument}:${itemCount}`]?.[index]
                      const prompt =
                        instrument === 'ipip50_ru' ? ipip50RuPrompt(item) : imported ?? null
                      return (
                        <li key={item}>
                          <label>
                            {prompt ? `${prompt} ` : `Пункт ${item} `}
                            <select
                              aria-label={`Пункт ${item}`}
                              value={answers[item] ?? ''}
                              onChange={(event) => {
                                const value = Number(event.currentTarget.value)
                                setAnswers((current) => ({ ...current, [item]: value }))
                              }}
                            >
                              <option value="">—</option>
                              {Array.from(
                                { length: scale.max - scale.min + 1 },
                                (_, offset) => scale.min + offset,
                              ).map((value) => (
                                <option key={value} value={value}>
                                  {value}
                                </option>
                              ))}
                            </select>
                          </label>
                        </li>
                      )
                    })}
                  </ol>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={!answersComplete || questionnaireMutation.isPending}
                    onClick={() => questionnaireMutation.mutate()}
                  >
                    Сохранить опросник
                  </button>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={withdrawMutation.isPending}
                    onClick={() =>
                      withdrawMutation.mutate({
                        corpusId,
                        participantId,
                        snapshotId,
                        consentId,
                      })
                    }
                  >
                    Отозвать согласие
                  </button>
                </>
              ) : null}
              <ul>
                {(questionnairesQuery.data?.items ?? []).map((row) => (
                  <li key={row.id}>
                    <QuestionnaireScoreCard row={row} />
                  </li>
                ))}
              </ul>

              <h5>Вычислительное окно Джохари</h5>
              <p className="ov-note">{johariQuery.data?.caveat ?? JOHARI_FALLBACK_CAVEAT}</p>
              <div className="ov-split">
                {(['open', 'blind', 'hidden', 'unknown'] as const).map((quadrant) => (
                  <section key={quadrant} aria-label={JOHARI_LABELS[quadrant]}>
                    <h6>{JOHARI_LABELS[quadrant]}</h6>
                    {(johariByQuadrant[quadrant] ?? []).length === 0 ? (
                      <p className="ov-note">Неизвестно остаётся неизвестным.</p>
                    ) : null}
                    <ul>
                      {(johariByQuadrant[quadrant] ?? []).map((item) => (
                        <li key={item.construct_key}>
                          {item.construct_key} · {item.state ?? 'shown'}
                          {Array.isArray(item.competing) && item.competing.length > 0
                            ? ` · конкурирующие объяснения: ${item.competing.join('; ')}`
                            : ''}
                          <SpanBadges
                            corpusId={corpusId}
                            snapshotId={snapshotId}
                            spans={johariSpans(item.evidence)}
                            onOpenSourceAnchor={onOpenSourceAnchor}
                          />
                        </li>
                      ))}
                    </ul>
                  </section>
                ))}
              </div>

              <h5>Идиографические петли</h5>
              <p>
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={psychFrontierMutation.isPending}
                  onClick={() => psychFrontierMutation.mutate()}
                >
                  Рассчитать идиографический слой
                </button>
              </p>
              {psychFrontierMutation.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(psychFrontierMutation.error)}
                </p>
              ) : null}
              <p className="ov-note">{idioQuery.data?.caveat ?? 'Петли описательные, не причинные.'}</p>
              {idioQuery.data?.reason === 'little_data' || idioQuery.data?.floor ? (
                <p className="ov-note">Данных мало для идиографической сети.</p>
              ) : null}
              <ul>
                {(idioQuery.data?.loops ?? []).map((loop) => (
                  <li key={loop.loop_hash}>
                    {Array.isArray(loop.node_cycle) ? loop.node_cycle.join(' → ') : loop.node_cycle} ·{' '}
                    {loop.state}
                  </li>
                ))}
              </ul>

              <h5>Совладание и формулировки</h5>
              <p className="ov-note">
                Кодирование следует [PERR93]. Конкурирующие объяснения показаны рядом.
              </p>
              <ul>
                {(copingQuery.data?.competing ?? []).map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
              <ul>
                {(copingQuery.data?.items ?? []).map((item, index) => (
                  <li key={`${item.message_id}:${index}`}>
                    {item.family ?? item.trigger_kind} · {item.state}
                    {(item.competing ?? []).length > 0
                      ? ` · ${item.competing.join('; ')}`
                      : ''}
                    <SpanBadges
                      corpusId={corpusId}
                      snapshotId={snapshotId}
                      spans={[item]}
                      onOpenSourceAnchor={onOpenSourceAnchor}
                    />
                  </li>
                ))}
              </ul>
              <ul>
                {(framingQuery.data?.items ?? []).map((item, index) => (
                  <li key={`${item.message_id}:frame:${index}`}>
                    наблюдаемая формулировка · {item.family ?? item.act_id}
                    <SpanBadges
                      corpusId={corpusId}
                      snapshotId={snapshotId}
                      spans={[item]}
                      onOpenSourceAnchor={onOpenSourceAnchor}
                    />
                  </li>
                ))}
              </ul>
              <h5>Нарратив слоя 3</h5>
              {narrativeQuery.isLoading ? <p role="status">Загрузка нарратива…</p> : null}
              {narrativeQuery.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(narrativeQuery.error)}
                </p>
              ) : null}
              {(narrativeQuery.data?.items ?? []).length === 0 ? (
                <p className="ov-note">Нарративных эпизодов нет.</p>
              ) : (
                <ul>
                  {(narrativeQuery.data?.items ?? []).map((item, index) => (
                    <li key={`${item.message_id}:${index}`}>
                      {item.redemption ? 'искупление' : ''}
                      {item.contamination ? ' заражение' : ''}
                      {item.agency ? ' агентность' : ''}
                      {item.communion ? ' общность' : ''}
                      <SpanBadges
                        corpusId={corpusId}
                        snapshotId={snapshotId}
                        spans={[item]}
                        onOpenSourceAnchor={onOpenSourceAnchor}
                      />
                    </li>
                  ))}
                </ul>
              )}

              <h5>Ходы IPC</h5>
              <ParticipantRosterSelect
                corpusId={corpusId}
                snapshotId={snapshotId}
                value={partnerId}
                onChange={setPartnerId}
                label="Собеседник"
                ariaLabel="Собеседник для ходов IPC"
                excludeIds={[participantId]}
                extraOptions={knownPartners.map((id) => ({ id, label: id }))}
              />
              {!partnerId ? (
                <p className="ov-note">Выберите собеседника, чтобы загрузить ходы IPC.</p>
              ) : null}
              {ipcTurnsQuery.isLoading ? <p role="status">Загрузка ходов IPC…</p> : null}
              {ipcTurnsQuery.isError ? (
                <p className="search-banner error" role="alert">
                  {queryErrorText(ipcTurnsQuery.error)}
                </p>
              ) : null}
              <ul>
                {(ipcTurnsQuery.data?.items ?? []).map((item, index) => (
                  <li key={`${item.message_id}:${index}`}>
                    ход {item.message_id} → {item.next_message_id} · комплементарность{' '}
                    {item.comp ?? '—'}
                  </li>
                ))}
              </ul>

              <h5>Лор-метки</h5>
              <ul>
                {(loreQuery.data?.items ?? []).map((item, index) => (
                  <li key={`${item.message_id}:${index}`}>
                    {item.system} · {item.tag} · {item.attribution}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </>
      )}
    </section>
  )
}
