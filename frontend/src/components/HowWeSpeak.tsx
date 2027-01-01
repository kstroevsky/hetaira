import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  buildToneFacts,
  createCensusSet,
  fetchToneArcs,
  fetchToneCascades,
  fetchToneCensus,
  fetchToneCensusShares,
  fetchToneChills,
  fetchToneComputeStatus,
  fetchToneDictionary,
  fetchToneChange,
  fetchToneFollowUps,
  fetchToneFrames,
  fetchToneIronyPairs,
  fetchToneLsm,
  fetchToneOverview,
  fetchTonePhrases,
  fetchToneReactions,
  fetchToneShapes,
  fetchToneShifts,
  fetchToneSign,
  fetchToneSigns,
  fetchToneStance,
  fetchToneStickers,
  fetchToneVoices,
  listToneCensusSets,
  mapToneErrorRu,
  pinToneOrChallengeFinding,
  scheduleVal02Reread,
  sliceByCodepointsAsUtf16,
  writeToneDictionary,
  type ToneCensusShare,
} from '../api/toneClient'
import type { SourceDeepLink } from '../sourceLinkState'
import { ChallengePacketPanel } from './ChallengePacketPanel'
import { ParticipantRosterSelect } from './ParticipantRosterSelect'
import { EpistemicMark } from './ui/EpistemicMarks'
import { Tabs } from './ui/Tabs'

type HowWeSpeakProps = {
  corpusId: string
  snapshotId: string
  annotationSetId?: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}

type MainTab = 'overview' | 'signs' | 'reactions' | 'dynamics' | 'frontier'
type FrontierTab =
  | 'voices'
  | 'frames'
  | 'chills'
  | 'shapes'
  | 'shifts'
  | 'stickers'
  | 'cascades'
  | 'stance'

const MAIN_TABS: Array<{ id: MainTab; label: string }> = [
  { id: 'overview', label: 'Обзор и перепись' },
  { id: 'signs', label: 'Знаки и словарь' },
  { id: 'reactions', label: 'Реакции' },
  { id: 'dynamics', label: 'Динамика и сдвиги' },
  { id: 'frontier', label: 'Расширенные слои' },
]

const FRONTIER_TABS: Array<{ id: FrontierTab; label: string }> = [
  { id: 'voices', label: 'Голоса и ирония' },
  { id: 'frames', label: 'Рамки' },
  { id: 'chills', label: 'Паузы и охлаждение' },
  { id: 'shapes', label: 'Формы разговоров' },
  { id: 'shifts', label: 'Сдвиги смыслов' },
  { id: 'stickers', label: 'Стикеры' },
  { id: 'cascades', label: 'Каскады' },
  { id: 'stance', label: 'Позиция пары' },
]

const MOVE_RU: Record<string, string> = {
  backchannel: 'поддакивание',
  laugh_along: 'смех вместе',
  support: 'поддержка',
  agree: 'согласие',
  close: 'закрытие',
  ironize: 'ирония',
  affiliate: 'присоединение',
  unclear: 'неясно',
}

function shareWords(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return 'нет оценки'
  return `${Math.round(value * 100)} из 100`
}

function censusReadingState(readingCount: number, share: ToneCensusShare): string {
  if (readingCount <= 0 || share.state === 'unread') return 'unread'
  if (readingCount < 100) return 'too_few'
  if (readingCount < 400) return 'upper_bound'
  return 'published'
}

function upperBoundWords(share: ToneCensusShare): string {
  const bound = share.manski_upper ?? share.primary_p95 ?? share.primary_high
  return shareWords(bound)
}

function QueryStatus({
  pending,
  error,
  loadingText,
  errorText,
}: {
  pending: boolean
  error: unknown
  loadingText: string
  errorText: string
}) {
  if (pending) return <p>{loadingText}</p>
  if (error) {
    return (
      <p role="alert">
        {errorText} {mapToneErrorRu(error)}
      </p>
    )
  }
  return null
}

function CensusShareCard({
  share,
  readingCount,
}: {
  share: ToneCensusShare
  readingCount: number
}) {
  const state = censusReadingState(readingCount, share)
  return (
    <article className="ov-sec" aria-label="Доля по переписи">
      <h3>
        <EpistemicMark kind="hatched" label="оценка доли с диапазоном" showLabel /> Оценка доли
      </h3>
      <p>Так прочёл владелец: это чтение чата, а не чувство автора.</p>
      {state === 'unread' ? <p>Перепись ещё не прочитана.</p> : null}
      {state === 'too_few' ? (
        <p>Чтений слишком мало: меньше 100, долю публиковать рано.</p>
      ) : null}
      {state === 'upper_bound' ? (
        <p>Не больше {upperBoundWords(share)}: чтений пока от 100 до 399, полной доли нет.</p>
      ) : null}
      {state === 'published' && share.primary_median != null ? (
        <p>
          Основная медиана {shareWords(share.primary_median)} [5%–95%:{' '}
          {shareWords(share.primary_p05)} — {shareWords(share.primary_p95)}].
        </p>
      ) : null}
      {share.manski_upper != null ? (
        <p>
          Верхняя граница Мански при неразрешённых чтениях:{' '}
          {shareWords(share.manski_upper)}.
        </p>
      ) : null}
      {share.unresolved_material || share.material_unresolved ? (
        <p role="status">
          Неразрешённые чтения существенны: основная оценка и верхняя граница Мански расходятся
          заметно. Молчание не считается согласием.
        </p>
      ) : null}
    </article>
  )
}

function parseRationalNumber(v: unknown): number | null {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null
  if (typeof v !== 'string') return null
  const trimmed = v.trim()
  if (!trimmed) return null
  if (trimmed.includes('/')) {
    const [rawNumerator, rawDenominator] = trimmed.split('/')
    const numerator = Number(rawNumerator)
    const denominator = Number(rawDenominator)
    if (!Number.isFinite(numerator) || !Number.isFinite(denominator) || denominator === 0) {
      return null
    }
    const value = numerator / denominator
    return Number.isFinite(value) ? value : null
  }
  const numeric = Number(trimmed)
  return Number.isFinite(numeric) ? numeric : null
}

function formatDelta(value: unknown): string {
  const parsed = parseRationalNumber(value)
  if (parsed == null) return 'нет оценки'
  const points = Math.round(parsed * 100)
  const sign = points > 0 ? '+' : ''
  return `${sign}${points} из 100`
}

function manskiInterval(bounds: unknown): {
  lower: number | null
  upper: number | null
  containsZero: boolean
  screen: string | null
} {
  if (!bounds || typeof bounds !== 'object') {
    return { lower: null, upper: null, containsZero: false, screen: null }
  }
  const record = bounds as Record<string, unknown>
  const lower =
    parseRationalNumber(record.diff_lower) ??
    parseRationalNumber(record.lower) ??
    parseRationalNumber(record.manski_lower)
  const upper =
    parseRationalNumber(record.diff_upper) ??
    parseRationalNumber(record.upper) ??
    parseRationalNumber(record.manski_upper)
  const containsZero =
    record.crosses_zero === true ||
    record.contains_zero === true ||
    (lower != null && upper != null && lower <= 0 && upper >= 0)
  const screen = typeof record.screen === 'string' ? record.screen : null
  return { lower, upper, containsZero, screen }
}

function ChangeBounds({
  bounds,
  unresolvedForCues,
}: {
  bounds: unknown
  unresolvedForCues: unknown
}) {
  const interval = manskiInterval(bounds)
  const unresolvedBlocks = unresolvedForCues != null && unresolvedForCues !== 0
  if (interval.screen || interval.containsZero || unresolvedBlocks) {
    return <p>не видно с учётом пропусков</p>
  }
  if (interval.lower == null && interval.upper == null) {
    return <p>Границы Мански: нет оценки.</p>
  }
  return (
    <p>
      Границы Мански: от {formatDelta(interval.lower)} до {formatDelta(interval.upper)}.
    </p>
  )
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : null
}

function hasNonEmptyId(value: unknown): boolean {
  return typeof value === 'string' ? value.trim().length > 0 : Boolean(value)
}

function hasSnapshotPinnedSpan(raw: unknown): boolean {
  if (Array.isArray(raw)) return raw.some((item) => hasSnapshotPinnedSpan(item))
  const record = asRecord(raw)
  if (!record) return false
  if (hasNonEmptyId(record.message_id) && hasNonEmptyId(record.revision_id)) return true
  return Object.values(record).some((value) => hasSnapshotPinnedSpan(value))
}

type ScopedFeedback = { scope: string; text: string }

function scopedText(state: ScopedFeedback | null, scope: string): string | null {
  return state?.scope === scope ? state.text : null
}

function cueHonestyLabel(basis: unknown, publishedAsCensus: unknown): string {
  if (basis === 'census_enriched_form03') {
    return 'Слой уточнён чтениями переписи, но это не опубликованная доля переписи.'
  }
  if (publishedAsCensus === false || basis === 'cue_counts' || basis == null) {
    return 'Это счёт признаков формы, без калибровки переписью.'
  }
  return 'Основание измерения показано отдельно от доли переписи.'
}

function evidenceBounds(span: Record<string, unknown>): { start: number; end: number } {
  const startRaw = span.start_codepoint ?? span.span_start ?? span.start
  const endRaw = span.end_codepoint ?? span.span_end ?? span.end
  const start = typeof startRaw === 'number' ? startRaw : 0
  const end = typeof endRaw === 'number' ? endRaw : start
  return { start, end }
}

function EvidenceJumpList({
  title,
  spans,
  corpusId,
  snapshotId,
  onOpenSourceAnchor,
}: {
  title: string
  spans: unknown
  corpusId: string
  snapshotId: string
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}) {
  const items = Array.isArray(spans) ? spans : []
  if (items.length === 0) return <p>Опорных фрагментов нет.</p>
  return (
    <ul aria-label={title}>
      {items.map((item, index) => {
        const span = asRecord(item) ?? {}
        const messageId = typeof span.message_id === 'string' ? span.message_id : ''
        const revisionId = typeof span.revision_id === 'string' ? span.revision_id : undefined
        const { start, end } = evidenceBounds(span)
        const text = typeof span.text === 'string' ? span.text : ''
        const excerpt =
          text && end > start && end <= Array.from(text).length
            ? sliceByCodepointsAsUtf16(text, start, end)
            : text
        return (
          <li key={`${messageId}-${revisionId ?? ''}-${start}-${end}-${index}`}>
            {messageId ? `сообщение ${messageId}` : 'фрагмент без сообщения'}
            {excerpt ? ` · «${excerpt}»` : ''}
            {` · кодовые точки ${start}–${end}`}
            {messageId ? (
              <button
                type="button"
                className="vw-btn"
                onClick={() =>
                  onOpenSourceAnchor?.({
                    corpusId,
                    snapshotId,
                    messageId,
                    revisionId,
                    startCodepoint: start,
                    endCodepoint: end,
                  })
                }
              >
                Открыть в контексте
              </button>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}

function Form11Placebo({ placebo, rulers }: { placebo: unknown; rulers: unknown }) {
  const record = asRecord(placebo)
  const rulerItems = Array.isArray(rulers)
    ? rulers
    : Array.isArray(record?.rulers)
      ? (record?.rulers as unknown[])
      : []
  if (!record && rulerItems.length === 0) {
    return <p>Плацебо FORM-11 для этих окон недоступно.</p>
  }
  const screen = typeof record?.screen === 'string' ? record.screen : null
  return (
    <div>
      <p>
        Плацебо FORM-11
        {typeof record?.cue === 'string' ? ` для признака ${record.cue}` : ''}:{' '}
        {screen ?? 'экран не оценён'}. Ответ всегда называет признак формы, не ярлык тона.
      </p>
      {rulerItems.length === 0 ? (
        <p>Девять линеек пока не посчитаны.</p>
      ) : (
        <ul aria-label="Девять линеек FORM-11">
          {rulerItems.map((item, index) => {
            const ruler = asRecord(item) ?? {}
            const windowDays = ruler.window_days ?? '?'
            const unit = ruler.unit === 'talks' ? 'разговоры' : ruler.unit === 'people' ? 'люди' : String(ruler.unit ?? 'единица')
            if (ruler.status !== 'available') {
              return (
                <li key={`${windowDays}-${unit}-${index}`}>
                  Окно {String(windowDays)} дн., {unit}: {String(ruler.reason ?? 'недоступно')}
                </li>
              )
            }
            return (
              <li key={`${windowDays}-${unit}-${index}`}>
                Окно {String(windowDays)} дн., {unit}: сдвиг {formatDelta(ruler.g)}, p=
                {typeof ruler.p === 'number' ? ruler.p.toLocaleString('ru-RU') : 'нет'}, плацебо{' '}
                {String(ruler.placebo_n ?? 0)}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}

function Form12bLabelBounds({ bounds }: { bounds: unknown }) {
  const record = asRecord(bounds)
  if (!record) return <p>Границы ярлыка FORM-12b: нет оценки.</p>
  if (record.status === 'unavailable') {
    return (
      <p>
        Границы ярлыка FORM-12b недоступны
        {typeof record.reason === 'string' ? ` (${record.reason})` : ''}. Пропуск не считается нулём.
      </p>
    )
  }
  const manski = asRecord(record.manski_period) ?? record
  const interval = manskiInterval(manski)
  return (
    <div>
      <p>
        FORM-12b, ярлык {typeof record.label === 'string' ? record.label : 'переписи'}: интервал
        Мански по периодам
        {interval.lower == null || interval.upper == null
          ? ' без оценки'
          : ` от ${formatDelta(interval.lower)} до ${formatDelta(interval.upper)}`}
        . Персональные доли людей не показываются.
      </p>
      {interval.containsZero ? <p>не видно с учётом пропусков</p> : null}
    </div>
  )
}

export function HowWeSpeak({
  corpusId,
  snapshotId,
  annotationSetId,
  onOpenSourceAnchor,
}: HowWeSpeakProps) {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<MainTab>('overview')
  const [frontierTab, setFrontierTab] = useState<FrontierTab>('voices')
  const [challengeClaimId, setChallengeClaimId] = useState<string | null>(null)
  const [signKey, setSignKey] = useState('')
  const [gloss, setGloss] = useState('')
  const [glossError, setGlossError] = useState<string | null>(null)
  const [cueName, setCueName] = useState('laugh')
  const [beforeStart, setBeforeStart] = useState('2026-01-01T00:00:00Z')
  const [beforeEnd, setBeforeEnd] = useState('2026-02-01T00:00:00Z')
  const [afterStart, setAfterStart] = useState('2026-02-01T00:00:00Z')
  const [afterEnd, setAfterEnd] = useState('2026-03-01T00:00:00Z')
  const [eventAt, setEventAt] = useState('2026-02-01T00:00:00Z')
  const [changeLabel, setChangeLabel] = useState('шутка')
  const [changeTask, setChangeTask] = useState('tone_key')
  const [selectedSignKey, setSelectedSignKey] = useState('')
  const [pinNotice, setPinNotice] = useState<ScopedFeedback | null>(null)
  const [pinError, setPinError] = useState<ScopedFeedback | null>(null)
  const [val02Notice, setVal02Notice] = useState<ScopedFeedback | null>(null)
  const [val02Error, setVal02Error] = useState<ScopedFeedback | null>(null)
  const [stanceSrc, setStanceSrc] = useState('')
  const [stanceDst, setStanceDst] = useState('')
  const censusScope = `${corpusId}:${snapshotId}`
  const [createdAnnotationSet, setCreatedAnnotationSet] = useState<{
    scope: string
    id: string
  } | null>(null)
  const scopedCreatedSetId =
    createdAnnotationSet?.scope === censusScope ? createdAnnotationSet.id : undefined
  const censusSetsQuery = useQuery({
    queryKey: ['tone-census-sets', corpusId, snapshotId],
    queryFn: ({ signal }) => listToneCensusSets(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId && snapshotId && !annotationSetId),
  })
  const activeAnnotationSetId =
    annotationSetId ??
    scopedCreatedSetId ??
    censusSetsQuery.data?.latest_set_id ??
    undefined
  const censusSetsSettled =
    Boolean(annotationSetId) || censusSetsQuery.isFetched || censusSetsQuery.isError

  const statusQuery = useQuery({
    queryKey: ['tone-compute-status', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneComputeStatus(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId && snapshotId),
  })

  const factsReady = Boolean(statusQuery.data?.facts_ready)

  const overviewQuery = useQuery({
    queryKey: ['tone-overview', corpusId, snapshotId, activeAnnotationSetId ?? ''],
    queryFn: ({ signal }) => fetchToneOverview(corpusId, snapshotId, activeAnnotationSetId, signal),
    enabled: factsReady && censusSetsSettled,
  })

  const censusSharesQuery = useQuery({
    queryKey: ['tone-census-shares', corpusId, snapshotId, activeAnnotationSetId ?? ''],
    queryFn: ({ signal }) =>
      fetchToneCensusShares(
        corpusId,
        snapshotId,
        activeAnnotationSetId as string,
        'tone_key',
        'шутка',
        signal,
      ),
    enabled:
      factsReady &&
      Boolean(activeAnnotationSetId) &&
      (overviewQuery.data?.reading_count ?? 0) > 0,
  })

  const censusQuery = useQuery({
    queryKey: ['tone-census', corpusId, snapshotId, activeAnnotationSetId ?? ''],
    queryFn: ({ signal }) => fetchToneCensus(corpusId, snapshotId, activeAnnotationSetId, signal),
    enabled: factsReady && censusSetsSettled,
  })

  const signCardQuery = useQuery({
    queryKey: ['tone-sign-card', corpusId, snapshotId, selectedSignKey],
    queryFn: ({ signal }) => fetchToneSign(corpusId, snapshotId, selectedSignKey, signal),
    enabled: factsReady && tab === 'signs' && Boolean(selectedSignKey),
  })

  const signsQuery = useQuery({
    queryKey: ['tone-signs', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneSigns(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'signs',
  })

  const dictionaryQuery = useQuery({
    queryKey: ['tone-dictionary', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneDictionary(corpusId, snapshotId, undefined, signal),
    enabled: factsReady && tab === 'signs',
  })

  const phrasesQuery = useQuery({
    queryKey: ['tone-phrases', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchTonePhrases(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'signs',
  })

  const reactionsQuery = useQuery({
    queryKey: ['tone-reactions', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneReactions(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'reactions',
  })

  const arcsQuery = useQuery({
    queryKey: ['tone-arcs', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneArcs(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'dynamics',
  })

  const followQuery = useQuery({
    queryKey: ['tone-follow-ups', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneFollowUps(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'dynamics',
  })

  const lsmQuery = useQuery({
    queryKey: ['tone-lsm', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneLsm(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'dynamics',
  })

  const voicesQuery = useQuery({
    queryKey: ['tone-voices', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneVoices(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'voices',
  })

  const ironyQuery = useQuery({
    queryKey: ['tone-irony-pairs', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneIronyPairs(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'voices',
  })

  const framesQuery = useQuery({
    queryKey: ['tone-frames', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneFrames(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'frames',
  })

  const chillsQuery = useQuery({
    queryKey: ['tone-chills', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneChills(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'chills',
  })

  const shapesQuery = useQuery({
    queryKey: ['tone-shapes', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneShapes(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'shapes',
  })

  const shiftsQuery = useQuery({
    queryKey: ['tone-shifts', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneShifts(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'shifts',
  })

  const stickersQuery = useQuery({
    queryKey: ['tone-stickers', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneStickers(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'stickers',
  })

  const cascadesQuery = useQuery({
    queryKey: ['tone-cascades', corpusId, snapshotId],
    queryFn: ({ signal }) => fetchToneCascades(corpusId, snapshotId, signal),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'cascades',
  })

  const stancePairReady = Boolean(stanceSrc.trim() && stanceDst.trim())
  const stanceQuery = useQuery({
    queryKey: ['tone-stance', corpusId, snapshotId, stanceSrc.trim(), stanceDst.trim()],
    queryFn: ({ signal }) =>
      fetchToneStance(
        corpusId,
        snapshotId,
        stancePairReady ? stanceSrc.trim() : undefined,
        stancePairReady ? stanceDst.trim() : undefined,
        signal,
      ),
    enabled: factsReady && tab === 'frontier' && frontierTab === 'stance',
  })

  const rebuild = useMutation({
    mutationFn: () => buildToneFacts(corpusId, snapshotId),
    onSuccess: () => {
      const toneKeys = [
        'tone-overview',
        'tone-compute-status',
        'tone-signs',
        'tone-phrases',
        'tone-dictionary',
        'tone-reactions',
        'tone-arcs',
        'tone-follow-ups',
        'tone-change',
        'tone-lsm',
        'tone-voices',
        'tone-irony-pairs',
        'tone-frames',
        'tone-chills',
        'tone-shapes',
        'tone-shifts',
        'tone-stickers',
        'tone-cascades',
        'tone-stance',
        'tone-census-shares',
        'tone-census',
        'tone-sign-card',
      ]
      for (const key of toneKeys) {
        void queryClient.invalidateQueries({ queryKey: [key, corpusId, snapshotId] })
      }
    },
  })

  const censusSetMutation = useMutation({
    mutationFn: (vars: { corpusId: string; snapshotId: string; targetSize: number }) =>
      createCensusSet(vars.corpusId, {
        snapshot_id: vars.snapshotId,
        name: 'Перепись тона',
        target_size: vars.targetSize,
      }),
    onSuccess: (created, vars) => {
      setCreatedAnnotationSet({
        scope: `${vars.corpusId}:${vars.snapshotId}`,
        id: created.annotation_set_id,
      })
      void queryClient.invalidateQueries({
        queryKey: ['tone-overview', vars.corpusId, vars.snapshotId],
      })
      void queryClient.invalidateQueries({
        queryKey: ['tone-census-shares', vars.corpusId, vars.snapshotId],
      })
      void queryClient.invalidateQueries({
        queryKey: ['tone-census-sets', vars.corpusId, vars.snapshotId],
      })
      void queryClient.invalidateQueries({
        queryKey: ['tone-census', vars.corpusId, vars.snapshotId],
      })
    },
  })

  const val02Mutation = useMutation({
    mutationFn: (vars: { corpusId: string; snapshotId: string; sourceSetId?: string }) =>
      scheduleVal02Reread(vars.corpusId, {
        snapshot_id: vars.snapshotId,
        source_set_id: vars.sourceSetId ?? null,
        min_delay_days: 14,
      }),
    onSuccess: (_result, vars) => {
      const scope = `${vars.corpusId}:${vars.snapshotId}`
      setVal02Error((prev) => (prev?.scope === scope ? null : prev))
      setVal02Notice({
        scope,
        text: 'Слепая перепроверка VAL-02 запланирована на 14 дней.',
      })
      void queryClient.invalidateQueries({
        queryKey: ['tone-census', vars.corpusId, vars.snapshotId],
      })
      void queryClient.invalidateQueries({
        queryKey: ['tone-overview', vars.corpusId, vars.snapshotId],
      })
    },
    onError: (error: Error, vars) => {
      const scope = `${vars.corpusId}:${vars.snapshotId}`
      setVal02Notice((prev) => (prev?.scope === scope ? null : prev))
      setVal02Error({
        scope,
        text: `Не удалось запланировать слепую перепроверку. ${mapToneErrorRu(error)}`,
      })
    },
  })
  const val02Pending = Boolean(
    val02Mutation.isPending &&
      val02Mutation.variables?.corpusId === corpusId &&
      val02Mutation.variables?.snapshotId === snapshotId,
  )
  const val02NoticeText = scopedText(val02Notice, censusScope)
  const val02ErrorText = scopedText(val02Error, censusScope)

  const pinClaimMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      snapshotId: string
      sourceId: string
      title: string
      summary?: string
    }) =>
      pinToneOrChallengeFinding(vars.corpusId, {
        snapshot_id: vars.snapshotId,
        source_kind: 'tone_claim',
        source_id: vars.sourceId,
        title: vars.title,
        summary: vars.summary ?? null,
      }),
    onSuccess: (_result, vars) => {
      const scope = `${vars.corpusId}:${vars.snapshotId}`
      setPinError((prev) => (prev?.scope === scope ? null : prev))
      setPinNotice({ scope, text: 'Вывод закреплён в исследовании.' })
      void queryClient.invalidateQueries({
        queryKey: ['saved-investigations', vars.corpusId],
      })
    },
    onError: (error: Error, vars) => {
      const scope = `${vars.corpusId}:${vars.snapshotId}`
      setPinNotice((prev) => (prev?.scope === scope ? null : prev))
      setPinError({
        scope,
        text: mapToneErrorRu(error) || 'Не удалось закрепить вывод.',
      })
    },
  })
  const pinPending = Boolean(
    pinClaimMutation.isPending &&
      pinClaimMutation.variables?.corpusId === corpusId &&
      pinClaimMutation.variables?.snapshotId === snapshotId,
  )
  const pinNoticeText = scopedText(pinNotice, censusScope)
  const pinErrorText = scopedText(pinError, censusScope)

  const changeMutation = useMutation({
    mutationFn: () =>
      fetchToneChange(corpusId, {
        snapshot_id: snapshotId,
        cue_name: cueName.trim() || 'laugh',
        before_start: beforeStart,
        before_end: beforeEnd,
        after_start: afterStart,
        after_end: afterEnd,
        stratum: 'person',
        event_at: eventAt.trim() || afterStart,
        label: changeLabel.trim() || 'шутка',
        task: changeTask.trim() || 'tone_key',
      }),
  })

  const glossMutation = useMutation({
    mutationFn: () =>
      writeToneDictionary(corpusId, {
        snapshot_id: snapshotId,
        sign_key: signKey.trim(),
        gloss: gloss.trim(),
        evidence: [],
      }),
    onSuccess: () => {
      setGloss('')
      setGlossError(null)
      void queryClient.invalidateQueries({ queryKey: ['tone-dictionary', corpusId, snapshotId] })
    },
    onError: (error: Error) => {
      setGlossError(mapToneErrorRu(error) || 'Не удалось записать пометку.')
    },
  })

  const overview = overviewQuery.data
  const censusShare = censusSharesQuery.data?.share ?? overview?.census
  const censusReadingCount =
    censusQuery.data?.reading_count ?? overview?.reading_count ?? 0
  const censusStage =
    censusQuery.data?.census_stage ?? overview?.census_stage ?? censusShare?.census_stage
  const val02Verified = Boolean(
    censusQuery.data?.val02_verified ?? overview?.val02_verified ?? censusShare?.val02_verified,
  )
  const capNotice =
    censusQuery.data?.display_cap_notice ??
    overview?.display_cap_notice ??
    censusShare?.display_cap_notice ??
    null
  const cappedUntilVal02 = Boolean(
    censusShare?.capped_until_val02 ||
      censusQuery.data?.share?.capped_until_val02 ||
      (censusReadingCount >= 400 && !val02Verified),
  )
  const stage1Ready =
    Boolean(activeAnnotationSetId) &&
    (censusReadingCount >= 100 ||
      censusStage === 'bounded_100_399' ||
      censusStage === 'unverified_400' ||
      censusStage === 'verified_400')
  const canExpandTo400 =
    Boolean(activeAnnotationSetId) && censusReadingCount < 400 && stage1Ready
  const cueDays = overview?.cue_counts?.days ?? []
  const dayCueTotal = cueDays.reduce((sum, day) => {
    const counts = Object.values(day.cue_counts ?? {})
    return sum + counts.reduce((inner, value) => inner + value, 0)
  }, 0)

  if (!corpusId || !snapshotId) {
    return (
      <section className="overview-with-findings" aria-label="Как мы говорим">
        <p>Нужны корпус и снимок, чтобы открыть страницу «Как мы говорим».</p>
      </section>
    )
  }

  if (statusQuery.isLoading) {
    return (
      <section className="overview-with-findings" aria-busy="true" aria-label="Как мы говорим">
        <h1>Как мы говорим</h1>
        <p>Проверяем, посчитаны ли признаки тона…</p>
      </section>
    )
  }

  if (statusQuery.isError) {
    return (
      <section className="overview-with-findings" role="alert" aria-label="Как мы говорим">
        <h1>Как мы говорим</h1>
        <p>Не удалось прочитать состояние расчёта тона.</p>
      </section>
    )
  }

  return (
    <section className="overview-with-findings" aria-label="Как мы говорим">
      <header className="ov-head">
        <div>
          <h1>Как мы говорим</h1>
          <p>
            Тон здесь — как участник этого чата, скорее всего, прочтёт эти слова в этом месте. Это
            не чувство автора. Каждая опубликованная доля говорит: так прочёл владелец.
          </p>
        </div>
        <button
          type="button"
          className="primary-btn"
          disabled={rebuild.isPending}
          onClick={() => rebuild.mutate()}
        >
          Пересчитать признаки тона
        </button>
      </header>
      {rebuild.isError ? (
        <p className="search-banner error" role="alert">
          Не удалось пересчитать признаки тона. {mapToneErrorRu(rebuild.error)}
        </p>
      ) : null}

      <div className="hx-key" aria-label="Виды утверждений">
        <EpistemicMark kind="solid" label="посчитанный признак" showLabel />
        <EpistemicMark kind="dashed" label="прочтение владельца" showLabel />
        <EpistemicMark kind="hatched" label="оценка доли с диапазоном" showLabel />
        <EpistemicMark kind="hollow" label="пометка владельца" showLabel />
      </div>

      {!factsReady ? (
        <p role="status">
          Признаки тона ещё не посчитаны для этого снимка. Нажмите «Пересчитать признаки тона».
        </p>
      ) : (
        <>
          <Tabs label="Разделы страницы «Как мы говорим»" value={tab} tabs={MAIN_TABS} onChange={setTab} />

          {tab === 'overview' ? (
            <div>
              {overviewQuery.isLoading ? <p>Загружаем обзор…</p> : null}
              {overviewQuery.isError ? (
                <p role="alert">Обзор тона недоступен для этого снимка.</p>
              ) : null}
              {overview && censusShare ? (
                <>
                  <article className="ov-sec" aria-label="Набор переписи">
                    <h3>Перепись владельца</h3>
                    {activeAnnotationSetId ? (
                      <p>Активный набор переписи: {activeAnnotationSetId}.</p>
                    ) : (
                      <p>Набор переписи ещё не выбран. Создайте его, чтобы читать долю по разметке владельца.</p>
                    )}
                    <p>
                      Ступени переписи: сначала 100 чтений, затем расширение до 400. Сейчас чтений:{' '}
                      {censusReadingCount}
                      {censusStage ? ` · ступень ${censusStage}` : ''}.
                    </p>
                    {censusQuery.isError ? (
                      <p role="status">Состояние ступенчатой переписи недоступно для этого снимка.</p>
                    ) : null}
                    {cappedUntilVal02 ? (
                      <p role="status">
                        {capNotice === 'шаткая разметка: через две недели вы читали эти сообщения иначе'
                          ? capNotice
                          : 'Доля ещё не проверена: после 400 чтений публикация ограничена, пока не пройдена слепая перепроверка VAL-02.'}
                      </p>
                    ) : null}
                    <button
                      type="button"
                      className="vw-btn"
                      disabled={censusSetMutation.isPending}
                      onClick={() =>
                        censusSetMutation.mutate({ corpusId, snapshotId, targetSize: 100 })
                      }
                    >
                      Создать набор переписи
                    </button>
                    {canExpandTo400 ? (
                      <button
                        type="button"
                        className="vw-btn"
                        disabled={censusSetMutation.isPending}
                        onClick={() =>
                          censusSetMutation.mutate({ corpusId, snapshotId, targetSize: 400 })
                        }
                      >
                        Расширить перепись до 400
                      </button>
                    ) : null}
                    {activeAnnotationSetId ? (
                      <button
                        type="button"
                        className="vw-btn"
                        disabled={val02Pending}
                        onClick={() =>
                          val02Mutation.mutate({
                            corpusId,
                            snapshotId,
                            sourceSetId: activeAnnotationSetId,
                          })
                        }
                      >
                        Запланировать слепую перепроверку (VAL-02, 14 дн.)
                      </button>
                    ) : null}
                    {censusSetMutation.isError ? (
                      <p role="alert">
                        Не удалось создать набор переписи. {mapToneErrorRu(censusSetMutation.error)}
                      </p>
                    ) : null}
                    {val02ErrorText ? <p role="alert">{val02ErrorText}</p> : null}
                    {val02NoticeText ? <p role="status">{val02NoticeText}</p> : null}
                  </article>
                  <CensusShareCard
                    share={censusShare}
                    readingCount={censusReadingCount}
                  />
                  <article className="ov-sec" aria-label="Признаки по дням">
                    <h3>
                      <EpistemicMark kind="solid" label="посчитанный признак" showLabel /> Счёт
                      признаков по дням
                    </h3>
                    <p>
                      День показывает только число признаков, без дневной доли тона. Всего
                      признаков: {dayCueTotal}.
                    </p>
                    {cueDays.length === 0 ? (
                      <p>По дням пока нет посчитанных признаков.</p>
                    ) : (
                      <table>
                        <thead>
                          <tr>
                            <th>День активности</th>
                            <th>Сообщения</th>
                            <th>Признаки</th>
                          </tr>
                        </thead>
                        <tbody>
                          {cueDays.map((day) => (
                            <tr key={day.activity_day}>
                              <td>{day.activity_day}</td>
                              <td>{day.messages}</td>
                              <td>
                                {Object.entries(day.cue_counts)
                                  .map(([name, count]) => `${name}: ${count}`)
                                  .join(', ') || '0'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </article>
                  <p>
                    Telegram назвал {overview.coverage.named} из {overview.coverage.total} реакций.
                  </p>
                </>
              ) : null}
            </div>
          ) : null}

          {tab === 'signs' ? (
            <div>
              <article className="ov-sec" aria-label="Знаки">
                <h3>
                  <EpistemicMark kind="solid" label="посчитанный признак" showLabel /> Знаки
                </h3>
                <QueryStatus
                  pending={signsQuery.isLoading}
                  error={signsQuery.error}
                  loadingText="Загружаем знаки…"
                  errorText="Знаки недоступны для этого снимка."
                />
                {(signsQuery.data?.items ?? []).length === 0 &&
                !signsQuery.isLoading &&
                !signsQuery.isError ? (
                  <p>Знаков в этом снимке нет.</p>
                ) : null}
                {signsQuery.data && !signsQuery.isError ? (
                  <ul>
                    {(signsQuery.data.items ?? []).map((item) => (
                      <li key={`${item.sign_kind}-${item.sign_key}`}>
                        <button
                          type="button"
                          className="vw-btn"
                          onClick={() => setSelectedSignKey(item.sign_key)}
                        >
                          {item.sign_key} · {item.sign_kind} · {item.uses}
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {selectedSignKey ? (
                  <div>
                    <h4>Карточка знака {selectedSignKey}</h4>
                    <QueryStatus
                      pending={signCardQuery.isLoading}
                      error={signCardQuery.error}
                      loadingText="Загружаем карточку знака…"
                      errorText="Карточка знака недоступна для этого снимка."
                    />
                    {signCardQuery.data && !signCardQuery.isError ? (
                      <EvidenceJumpList
                        title="Опора карточки знака"
                        spans={
                          (signCardQuery.data.card as { evidence?: unknown; glosses?: unknown })
                            .evidence ??
                          (signCardQuery.data.person as { items?: Array<{ evidence?: unknown }> } | null)
                            ?.items?.[0]?.evidence ??
                          []
                        }
                        corpusId={corpusId}
                        snapshotId={snapshotId}
                        onOpenSourceAnchor={onOpenSourceAnchor}
                      />
                    ) : null}
                    {signCardQuery.data && !signCardQuery.isError
                      ? (
                          (signCardQuery.data.card as { glosses?: Array<{ evidence?: unknown }> })
                            .glosses ?? []
                        ).map((glossItem, index) => (
                          <EvidenceJumpList
                            key={`gloss-evidence-${index}`}
                            title="Опора пометки знака"
                            spans={glossItem.evidence}
                            corpusId={corpusId}
                            snapshotId={snapshotId}
                            onOpenSourceAnchor={onOpenSourceAnchor}
                          />
                        ))
                      : null}
                  </div>
                ) : null}
              </article>
              <article className="ov-sec" aria-label="Словарь владельца">
                <h3>
                  <EpistemicMark kind="hollow" label="пометка владельца" showLabel /> Словарь
                </h3>
                <p>Новая пометка добавляется, прежняя запись не затирается.</p>
                <form
                  onSubmit={(event) => {
                    event.preventDefault()
                    if (!signKey.trim() || !gloss.trim()) {
                      setGlossError('Нужны знак и текст пометки.')
                      return
                    }
                    glossMutation.mutate()
                  }}
                >
                  <label>
                    Знак
                    <input value={signKey} onChange={(event) => setSignKey(event.target.value)} />
                  </label>
                  <label>
                    Пометка владельца
                    <textarea value={gloss} onChange={(event) => setGloss(event.target.value)} />
                  </label>
                  <button type="submit" className="primary-btn" disabled={glossMutation.isPending}>
                    Добавить пометку
                  </button>
                </form>
                {glossError ? <p role="alert">{glossError}</p> : null}
                {pinNoticeText ? <p role="status">{pinNoticeText}</p> : null}
                {pinErrorText ? <p role="alert">{pinErrorText}</p> : null}
                <QueryStatus
                  pending={dictionaryQuery.isLoading}
                  error={dictionaryQuery.error}
                  loadingText="Загружаем словарь…"
                  errorText="Словарь недоступен для этого снимка."
                />
                {dictionaryQuery.data && !dictionaryQuery.isError ? (
                  <ul>
                    {(dictionaryQuery.data.items ?? []).map((item) => {
                      const canPin = hasSnapshotPinnedSpan(item.evidence)
                      return (
                      <li key={item.id}>
                        {item.sign_key}: {item.gloss}{' '}
                        <button
                          type="button"
                          className="vw-btn"
                          onClick={() => setChallengeClaimId(item.id)}
                        >
                          Оспорить этот вывод
                        </button>{' '}
                        <button
                          type="button"
                          className="vw-btn"
                          disabled={pinPending || !canPin}
                          title={
                            canPin ? undefined : 'Нет закреплённых фрагментов первоисточника'
                          }
                          onClick={() =>
                            pinClaimMutation.mutate({
                              corpusId,
                              snapshotId,
                              sourceId: item.id,
                              title: `Пометка: ${item.sign_key}`,
                              summary: item.gloss,
                            })
                          }
                        >
                          Закрепить в исследовании
                        </button>
                        {Array.isArray(item.evidence) && item.evidence.length > 0 ? (
                          <EvidenceJumpList
                            title={`Опора пометки ${item.sign_key}`}
                            spans={item.evidence}
                            corpusId={corpusId}
                            snapshotId={snapshotId}
                            onOpenSourceAnchor={onOpenSourceAnchor}
                          />
                        ) : null}
                      </li>
                      )
                    })}
                  </ul>
                ) : null}
              </article>
              <QueryStatus
                pending={phrasesQuery.isLoading}
                error={phrasesQuery.error}
                loadingText="Загружаем крылатые фразы…"
                errorText="Крылатые фразы недоступны для этого снимка."
              />
              {phrasesQuery.data && !phrasesQuery.isError ? (
                <p>
                  <EpistemicMark kind="dashed" label="прочтение владельца" showLabel /> Крылатые
                  фразы, ритуалы и истории показаны как описания форм, без оценки характера.
                </p>
              ) : null}
            </div>
          ) : null}

          {tab === 'reactions' ? (
            <div>
              <QueryStatus
                pending={reactionsQuery.isLoading}
                error={reactionsQuery.error}
                loadingText="Загружаем реакции…"
                errorText="Реакции недоступны для этого снимка."
              />
              {reactionsQuery.data && !reactionsQuery.isError ? (
                <>
                  <p>
                    Покрытие имён: {reactionsQuery.data.named} / {reactionsQuery.data.total}.{' '}
                    {reactionsQuery.data.coverage}
                  </p>
                  <p>
                    Реакции вторичны и не подписывают сообщение. У эмодзи нет заранее заданной
                    тональности.
                  </p>
                  {(reactionsQuery.data.cards ?? []).map((card) => (
                    <article key={card.reaction_key} className="ov-sec" aria-label={`Реакция ${card.reaction_key}`}>
                      <h3>
                        {card.reaction_key} · уровень {card.level}
                      </h3>
                      <p>
                        Названо {card.named} из {card.total}.
                      </p>
                      {card.level === 0 ? (
                        <p>{card.note || 'мало данных сообщества'}</p>
                      ) : (
                        <ul>
                          {Object.entries(card.posterior ?? {}).map(([move, value]) => (
                            <li key={move}>
                              {MOVE_RU[move] ?? move}: {shareWords(value)}
                            </li>
                          ))}
                        </ul>
                      )}
                    </article>
                  ))}
                </>
              ) : null}
            </div>
          ) : null}

          {tab === 'dynamics' ? (
            <div>
              <article className="ov-sec" aria-label="Дуги разговоров">
                <h3>Дуги разговоров</h3>
                <QueryStatus
                  pending={arcsQuery.isLoading}
                  error={arcsQuery.error}
                  loadingText="Загружаем дуги…"
                  errorText="Дуги разговоров недоступны для этого снимка."
                />
                {arcsQuery.data && !arcsQuery.isError ? (
                  <p>
                    Разговоров: {arcsQuery.data.talk_count}. Сообщений: {arcsQuery.data.message_count}.
                    Дуги описывают ход, без победителя.
                  </p>
                ) : null}
                {arcsQuery.data &&
                !arcsQuery.isError &&
                (arcsQuery.data.arcs ?? []).length === 0 ? (
                  <p>Дуг разговоров в этом снимке нет.</p>
                ) : null}
              </article>
              <QueryStatus
                pending={followQuery.isLoading}
                error={followQuery.error}
                loadingText="Загружаем исходы следом…"
                errorText="Исходы следом недоступны для этого снимка."
              />
              {followQuery.data && !followQuery.isError ? (
                <>
                  <article className="ov-sec" aria-label="Описательная форма ответа">
                    <h3>Форма следом</h3>
                    <p>
                      Никто не ответил: {followQuery.data.estimand_1_descriptive.никто_не_ответил}.
                      Ответили в течение минуты:{' '}
                      {followQuery.data.estimand_1_descriptive.answered_within_60}.
                    </p>
                    <p>{followQuery.data.estimand_1_descriptive.note}</p>
                  </article>
                  <article className="ov-sec" aria-label="Границы принятия">
                    <h3>Границы Мански для принятия</h3>
                    <p>
                      Нижняя граница {shareWords(followQuery.data.estimand_2_uptake.manski.manski_lower)},
                      верхняя {shareWords(followQuery.data.estimand_2_uptake.manski.manski_upper)}.
                      Неразрешённых случаев: {followQuery.data.estimand_2_uptake.unresolved}.
                    </p>
                    <p>Пропуск следующего хода остаётся неразрешённым и не становится отрицательной меткой тона.</p>
                  </article>
                </>
              ) : null}
              <article className="ov-sec" aria-label="Сдвиг признаков">
                <h3>Сдвиг признаков: Китагава и Мански</h3>
                <p>
                  Сравнение периодов отделяет изменение внутри слоёв от смены состава и показывает
                  консервативные границы пропуска. Запрос уходит телом POST, без текста чата в адресе.
                </p>
                <form
                  onSubmit={(event) => {
                    event.preventDefault()
                    changeMutation.mutate()
                  }}
                >
                  <label>
                    Признак
                    <input value={cueName} onChange={(event) => setCueName(event.target.value)} />
                  </label>
                  <label>
                    Начало раннего окна
                    <input
                      value={beforeStart}
                      onChange={(event) => setBeforeStart(event.target.value)}
                    />
                  </label>
                  <label>
                    Конец раннего окна
                    <input value={beforeEnd} onChange={(event) => setBeforeEnd(event.target.value)} />
                  </label>
                  <label>
                    Начало позднего окна
                    <input value={afterStart} onChange={(event) => setAfterStart(event.target.value)} />
                  </label>
                  <label>
                    Конец позднего окна
                    <input value={afterEnd} onChange={(event) => setAfterEnd(event.target.value)} />
                  </label>
                  <label>
                    Момент события для плацебо
                    <input value={eventAt} onChange={(event) => setEventAt(event.target.value)} />
                  </label>
                  <label>
                    Ярлык переписи
                    <input
                      value={changeLabel}
                      onChange={(event) => setChangeLabel(event.target.value)}
                    />
                  </label>
                  <label>
                    Задача переписи
                    <input value={changeTask} onChange={(event) => setChangeTask(event.target.value)} />
                  </label>
                  <button type="submit" className="vw-btn" disabled={changeMutation.isPending}>
                    Сравнить периоды
                  </button>
                </form>
                {changeMutation.data ? (
                  <div>
                    <p>
                      Внутри слоёв: {formatDelta(changeMutation.data.within_stratum)}. Смена
                      состава: {formatDelta(changeMutation.data.compositional)}.
                    </p>
                    <ChangeBounds
                      bounds={changeMutation.data.manski_bounds}
                      unresolvedForCues={changeMutation.data.unresolved_for_cues}
                    />
                    <Form11Placebo
                      placebo={changeMutation.data.form11_placebo}
                      rulers={changeMutation.data.nine_rulers}
                    />
                    <Form12bLabelBounds bounds={changeMutation.data.form12b_label_bounds} />
                  </div>
                ) : null}
                {changeMutation.isError ? (
                  <p role="alert">Сравнение периодов недоступно для этих окон.</p>
                ) : null}
              </article>
              <article className="ov-sec" aria-label="Совпадение стиля">
                <h3>Совпадение языкового стиля</h3>
                <QueryStatus
                  pending={lsmQuery.isLoading}
                  error={lsmQuery.error}
                  loadingText="Загружаем совпадение стиля…"
                  errorText="Совпадение стиля недоступно для этого снимка."
                />
                {lsmQuery.data && !lsmQuery.isError ? (
                  lsmQuery.data.shown ? (
                    <p>Сходство стиля выше перемешанной проверки. Это не заражение эмоцией и не рейтинг людей.</p>
                  ) : (
                    <p>Совпадение стиля скрыто: мало дней или перемешанная проверка не пройдена.</p>
                  )
                ) : null}
              </article>
            </div>
          ) : null}

          {tab === 'frontier' ? (
            <div>
              <Tabs
                label="Расширенные слои"
                value={frontierTab}
                tabs={FRONTIER_TABS}
                onChange={setFrontierTab}
              />
              {frontierTab === 'voices' ? (
                <article className="ov-sec" aria-label="Голоса и ирония">
                  <h3>Голоса и ирония</h3>
                  <QueryStatus
                    pending={voicesQuery.isLoading}
                    error={voicesQuery.error}
                    loadingText="Загружаем голоса…"
                    errorText="Голоса недоступны для этого снимка."
                  />
                  {voicesQuery.data && !voicesQuery.isError ? (
                    <>
                      <p>
                        {cueHonestyLabel(
                          voicesQuery.data.measurement_basis,
                          voicesQuery.data.published_as_census_share,
                        )}
                      </p>
                      {Object.keys(voicesQuery.data.counts ?? {}).length === 0 ? (
                        <p>Голосов в этом снимке нет.</p>
                      ) : (
                        <ul>
                          {Object.entries(voicesQuery.data.counts).map(([kind, count]) => (
                            <li key={kind}>
                              {kind}: {count}
                            </li>
                          ))}
                        </ul>
                      )}
                    </>
                  ) : null}
                  <QueryStatus
                    pending={ironyQuery.isLoading}
                    error={ironyQuery.error}
                    loadingText="Загружаем кандидатов иронии…"
                    errorText="Кандидаты иронии недоступны для этого снимка."
                  />
                  {ironyQuery.data && !ironyQuery.isError ? (
                    <p>
                      Кандидатов иронии: {ironyQuery.data.candidate_count}. Подтверждено владельцем:{' '}
                      {ironyQuery.data.owner_confirmed_count}. Кандидаты — признаки формы, не
                      калиброванная доля переписи
                      {ironyQuery.data.unread_candidate_count != null
                        ? `; непрочитанных кандидатов: ${ironyQuery.data.unread_candidate_count}`
                        : ''}
                      .
                    </p>
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'frames' ? (
                <article className="ov-sec" aria-label="Рамки">
                  <h3>Рамки тем</h3>
                  <QueryStatus
                    pending={framesQuery.isLoading}
                    error={framesQuery.error}
                    loadingText="Загружаем рамки…"
                    errorText="Рамки недоступны для этого снимка."
                  />
                  {framesQuery.data && !framesQuery.isError ? (
                    <>
                      <p>
                        {cueHonestyLabel(
                          framesQuery.data.measurement_basis,
                          framesQuery.data.published_as_census_share,
                        )}
                      </p>
                      {Object.keys(framesQuery.data.topics ?? {}).length === 0 ? (
                        <p>Рамок тем в этом снимке нет.</p>
                      ) : (
                        <ul>
                          {Object.entries(framesQuery.data.topics).map(([topic, frames]) => (
                            <li key={topic}>
                              {topic}:{' '}
                              {Object.entries(frames)
                                .map(([frame, count]) => `${frame} ${count}`)
                                .join(', ')}
                            </li>
                          ))}
                        </ul>
                      )}
                    </>
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'chills' ? (
                <article className="ov-sec" aria-label="Паузы и охлаждение">
                  <h3>Паузы и охлаждение</h3>
                  <QueryStatus
                    pending={chillsQuery.isLoading}
                    error={chillsQuery.error}
                    loadingText="Загружаем паузы и охлаждение…"
                    errorText="Паузы и охлаждение недоступны для этого снимка."
                  />
                  {chillsQuery.data && !chillsQuery.isError ? (
                    <p>
                      Кандидатов: {chillsQuery.data.candidate_count}. Ночная тишина сама по себе
                      не считается охлаждением.{' '}
                      {chillsQuery.data.calibration_status === 'uncalibrated_candidates' ||
                      chillsQuery.data.threshold_calibrated === false ||
                      chillsQuery.data.published_as_rate === false
                        ? 'Порог ещё не калиброван, частота не публикуется.'
                        : 'Кандидаты пауз показаны без скрытой калибровки.'}
                    </p>
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'shapes' ? (
                <article className="ov-sec" aria-label="Формы разговоров">
                  <h3>Формы разговоров</h3>
                  <QueryStatus
                    pending={shapesQuery.isLoading}
                    error={shapesQuery.error}
                    loadingText="Загружаем формы разговоров…"
                    errorText="Формы разговоров недоступны для этого снимка."
                  />
                  {shapesQuery.data && !shapesQuery.isError ? (
                    (shapesQuery.data.items ?? []).length === 0 ? (
                      <p>Форм разговоров в этом снимке нет.</p>
                    ) : (
                      <ul>
                        {(shapesQuery.data.items ?? []).map((item, index) => (
                          <li key={`${String(item.talk_id ?? index)}`}>
                            {String(item.archetype ?? 'форма')} · сообщений{' '}
                            {String(item.n_messages ?? '')}
                          </li>
                        ))}
                      </ul>
                    )
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'shifts' ? (
                <article className="ov-sec" aria-label="Сдвиги смыслов">
                  <h3>Сдвиги смыслов</h3>
                  <QueryStatus
                    pending={shiftsQuery.isLoading}
                    error={shiftsQuery.error}
                    loadingText="Загружаем сдвиги смыслов…"
                    errorText="Сдвиги смыслов недоступны для этого снимка."
                  />
                  {shiftsQuery.data && !shiftsQuery.isError ? (
                    (shiftsQuery.data.items ?? []).length === 0 ? (
                      <p>Сдвигов смыслов в этом снимке нет.</p>
                    ) : (
                      <ul>
                        {(shiftsQuery.data.items ?? []).map((item, index) => (
                          <li key={`${String(item.lemma ?? index)}`}>
                            {String(item.lemma ?? 'лемма')} · {String(item.period_a ?? '')} →{' '}
                            {String(item.period_b ?? '')}
                          </li>
                        ))}
                      </ul>
                    )
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'stickers' ? (
                <article className="ov-sec" aria-label="Стикеры">
                  <h3>Стикеры</h3>
                  <p>Без чтения владельца стикер не получает угаданной подписи и тональности.</p>
                  <QueryStatus
                    pending={stickersQuery.isLoading}
                    error={stickersQuery.error}
                    loadingText="Загружаем стикеры…"
                    errorText="Стикеры недоступны для этого снимка."
                  />
                  {stickersQuery.data && !stickersQuery.isError ? (
                    (stickersQuery.data.items ?? []).length === 0 ? (
                      <p>Стикеров в этом снимке нет.</p>
                    ) : (
                      <ul>
                        {(stickersQuery.data.items ?? []).map((item) => (
                          <li key={item.reaction_key}>
                            {item.reaction_key}: {item.uses}
                            {item.gloss ? ` · ${item.gloss}` : ''}
                          </li>
                        ))}
                      </ul>
                    )
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'cascades' ? (
                <article className="ov-sec" aria-label="Каскады">
                  <h3>Каскады реакций</h3>
                  <QueryStatus
                    pending={cascadesQuery.isLoading}
                    error={cascadesQuery.error}
                    loadingText="Загружаем каскады…"
                    errorText="Каскады недоступны для этого снимка."
                  />
                  {cascadesQuery.data && !cascadesQuery.isError ? (
                    Object.keys(cascadesQuery.data.counts ?? {}).length === 0 ? (
                      <p>Каскадов в этом снимке нет.</p>
                    ) : (
                      <ul>
                        {Object.entries(cascadesQuery.data.counts).map(([name, count]) => (
                          <li key={name}>
                            {name}: {count}
                          </li>
                        ))}
                      </ul>
                    )
                  ) : null}
                </article>
              ) : null}
              {frontierTab === 'stance' ? (
                <article className="ov-sec" aria-label="Позиция пары">
                  <h3>Позиция пары</h3>
                  <p>
                    Слой позиции читается только для выбранной пары участников. Без пары сервер
                    возвращает недоступность, а не нулевую позицию.
                  </p>
                  <ParticipantRosterSelect
                    corpusId={corpusId}
                    snapshotId={snapshotId}
                    value={stanceSrc}
                    onChange={setStanceSrc}
                    label="Первый участник"
                    excludeIds={stanceDst.trim() ? [stanceDst.trim()] : []}
                  />
                  <ParticipantRosterSelect
                    corpusId={corpusId}
                    snapshotId={snapshotId}
                    value={stanceDst}
                    onChange={setStanceDst}
                    label="Второй участник"
                    excludeIds={stanceSrc.trim() ? [stanceSrc.trim()] : []}
                  />
                  {stanceQuery.isLoading ? <p>Загружаем позицию пары…</p> : null}
                  {stanceQuery.isError ? (
                    <p role="alert">Позиция пары недоступна для этого снимка.</p>
                  ) : null}
                  {stanceQuery.data?.reason === 'pair_required' ||
                  stanceQuery.data?.state === 'unavailable' ? (
                    <p role="status">
                      Пара не выбрана или слой недоступен: нужны оба участника, иначе позиция не
                      считается.
                    </p>
                  ) : null}
                  {stanceQuery.data &&
                  stanceQuery.data.state !== 'unavailable' &&
                  stanceQuery.data.reason !== 'pair_required' ? (
                    <ul>
                      <li>Жёсткое согласие: {stanceQuery.data.hard_pos ?? 0}</li>
                      <li>Жёсткое несогласие: {stanceQuery.data.hard_neg ?? 0}</li>
                      <li>Слабое согласие: {stanceQuery.data.weak_pos ?? 0}</li>
                      <li>Слабое несогласие: {stanceQuery.data.weak_neg ?? 0}</li>
                      <li>Неразрешённых: {stanceQuery.data.unresolved ?? 0}</li>
                    </ul>
                  ) : null}
                </article>
              ) : null}
            </div>
          ) : null}
        </>
      )}

      {challengeClaimId ? (
        <ChallengePacketPanel
          key={`${corpusId}:${snapshotId}:${challengeClaimId}`}
          corpusId={corpusId}
          snapshotId={snapshotId}
          claimId={challengeClaimId}
          onClose={() => setChallengeClaimId(null)}
          onOpenSourceAnchor={onOpenSourceAnchor}
        />
      ) : null}
    </section>
  )
}
