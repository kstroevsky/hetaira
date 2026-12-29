import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Snowflake } from 'lucide-react'
import { useEffect, useState } from 'react'

import {
  advanceReferenceDriftProtocol,
  createChronologicalManifest,
  createFrozenTestManifest,
  createReferenceDriftProtocol,
  evaluateChronologicalManifest,
  fetchChronologicalManifests,
  fetchNextAcquisitionBlindItem,
  fetchNextBlindReferenceItem,
  fetchReferenceAcquisitionManifests,
  fetchReferenceDriftProtocols,
  fetchSnapshotRuns,
  fetchSplitUnitPolicies,
  recordMissedReferenceDriftChecks,
  snapshotInheritedSplitUnitPolicies,
} from '../api/client'
import type {
  AnnotationSet,
  AnnotationUnit,
  BlindReferenceQueueItem,
  ChronologicalSupportFailure,
  ReferenceDriftStability,
} from '../api/types'
import { MethodTip } from './MethodTip'
import { kindRu, SPLITS } from './ui/annotationLabels'
import { SourceQuote } from './ui/DomainKit'
import { countRu, dateRu, dateTimeRu, dayYearRu, intRu } from './ui/formatRu'
import { Fold, MethodFigure, MethodTable } from './ui/MethodFrame'
import { numRu } from './ui/methodLabels'
import { ScrollArea } from './ui/ScrollArea'

type ReferencePanelTab = 'splits' | 'acquisition' | 'drift' | 'chronological'

type ReferenceReliabilityPanelProps = {
  annotationSet: AnnotationSet
  annotator: string
  units: AnnotationUnit[]
  totalUnits: number
}

const SESSIONS_SHOWN = 24
const SPLIT_ORDER = ['train', 'development', 'test'] as const
const SPLIT_USE = {
  train: 'По ним правят правила',
  development: 'По ним выбирают вариант',
  test: 'Открывают один раз, в конце',
}
const INDEPENDENT: Record<string, string> = {
  conversation: 'Разговор',
  episode: 'Сессия',
  inherited_frozen_group: 'Группа из набора',
}
const TARGETS: Record<string, string> = {
  unseen_conversation: 'Новые разговоры',
  unseen_episode: 'Новые сессии',
  frozen_reference_holdout: 'Отложенные реплики этого набора',
}
const ROLES: Record<string, string> = {
  DEVELOPMENT: 'для обучения',
  CHALLENGE: 'трудные случаи',
  FROZEN_EVALUATION: 'для проверки',
}

function localTimeToIso(value: string): string | undefined {
  const parsed = new Date(value)
  return value.trim() && !Number.isNaN(parsed.getTime()) ? parsed.toISOString() : undefined
}

function extractBlindAnchorText(item: BlindReferenceQueueItem): string | null {
  const messages = Array.isArray(item.messages) ? item.messages : []
  return (
    messages.find((message) => message.labelable)?.text ||
    messages.find((message) => message.message_id === item.anchor_message_id)?.text ||
    null
  )
}

function extractBlindTasks(item: BlindReferenceQueueItem): string {
  const judgments = Array.isArray(item.judgments) ? item.judgments : []
  const pending = judgments.filter((judgment) => judgment.status === 'NOT_ANNOTATED')
  const tasks = (pending.length ? pending : judgments).map((judgment) => judgment.task)
  return [...new Set(tasks.filter(Boolean))].map(kindRu).join(', ') || 'не указано'
}

const hours = (seconds: number) => intRu(Math.round(seconds / 3600))

function failureRu(failure: ChronologicalSupportFailure): string {
  const name = failure.dimension === 'sample_units' ? 'реплик' : failure.dimension
  const scope = [failure.task ? kindRu(failure.task) : null, failure.class].filter(Boolean).join(', ')
  return `${name}${scope ? ` (${scope})` : ''}: ${intRu(failure.observed)}, нужно ${intRu(failure.minimum)}`
}

function Problem({ error }: { error: Error | null }) {
  return error ? (
    <p className="mt-error" role="alert">
      Не получилось: {error.message}
    </p>
  ) : null
}

/** What the queue gives an annotator. Never says why it was picked or that it is a repeat. */
function BlindItem({ item, empty }: { item: BlindReferenceQueueItem | null; empty: string }) {
  return (
    <div className="lab-card" role="status">
      {item ? (
        <>
          <SourceQuote text={extractBlindAnchorText(item)} />
          <p className="ov-note">
            Разметить: {extractBlindTasks(item)}. Аннотатор {item.slot ?? 'не указан'}. Реплика{' '}
            <code>{item.unit_id}</code>
          </p>
        </>
      ) : (
        <p>{empty}</p>
      )}
    </div>
  )
}

function SplitFigure({ units, totalUnits }: { units: AnnotationUnit[]; totalUnits: number }) {
  const groups = new Map<string, AnnotationUnit[]>()
  for (const unit of units) groups.set(unit.group_id, [...(groups.get(unit.group_id) ?? []), unit])
  const sessions = [...groups]
    .map(([id, items]) => ({
      id,
      count: items.length,
      splits: [...new Set(items.map((item) => item.split))],
      from: items.reduce((first, item) => (item.sent_at < first ? item.sent_at : first), items[0].sent_at),
    }))
    .sort((a, b) => a.from.localeCompare(b.from))
  if (!sessions.length) return null
  const mixed = sessions.filter((session) => session.splits.length > 1).length
  const waiting = sessions.some((session) => session.splits.includes('pending'))
  const most = Math.max(...sessions.map((session) => session.count))
  return (
    <MethodFigure
      title={
        waiting
          ? 'Реплики ещё не распределены по наборам'
          : mixed
            ? `${countRu(mixed, 'сессия попала', 'сессии попали', 'сессий попали')} сразу в несколько наборов`
            : 'Сессия целиком попадает только в один набор'
      }
      sub={
        mixed
          ? 'Соседние реплики есть и в обучении, и в проверке. Оценка будет завышена.'
          : 'Соседние реплики не могут оказаться одновременно в обучении и в проверке.'
      }
      cap={[
        'Чем выше столбец, тем больше реплик.',
        totalUnits > units.length ? `Посчитано по первым ${intRu(units.length)} из ${intRu(totalUnits)}.` : '',
        sessions.length > SESSIONS_SHOWN
          ? `Показаны первые ${SESSIONS_SHOWN} сессий из ${intRu(sessions.length)}.`
          : '',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <ScrollArea label="Сессии набора">
        <ul className="an-sessions">
          {sessions.slice(0, SESSIONS_SHOWN).map((session) => (
            <li key={session.id}>
              <i
                className={session.splits.length > 1 ? 'mixed' : session.splits[0]}
                style={{ height: 24 + (session.count / most) * 100 }}
              />
              <b>{dayYearRu(session.from)}</b>
              <span>
                {countRu(session.count, 'реплика', 'реплики', 'реплик')}
                <br />
                {session.splits.map((split) => SPLITS[split].toLowerCase()).join(', ')}
              </span>
            </li>
          ))}
        </ul>
      </ScrollArea>
      {waiting ? null : (
        <ul className="an-three">
          {SPLIT_ORDER.map((split) => (
            <li key={split}>
              <strong>{intRu(units.filter((unit) => unit.split === split).length)}</strong>{' '}
              <b>{SPLITS[split]}</b>
              <p>{SPLIT_USE[split]}</p>
            </li>
          ))}
        </ul>
      )}
    </MethodFigure>
  )
}

function AcquisitionFigure({ steps }: { steps: Array<{ name: string; text: string; done: boolean }> }) {
  return (
    <MethodFigure
      title="Проверку замораживают раньше, чем появляются подсказки"
      sub="Иначе в неё попадут только удобные или только трудные случаи."
      cap="Порядок важен: отбор для обучения имеет смысл только после контрольной выборки."
    >
      <ol className="an-flow">
        {steps.map((step, index) => (
          <li key={step.name} className={step.done ? 'done' : undefined}>
            <b>
              {index + 1}. {step.name}
            </b>
            <p>{step.text}</p>
          </li>
        ))}
      </ol>
    </MethodFigure>
  )
}

function DriftFigure({
  sample,
  washout,
  cadence,
  example,
}: {
  sample: number
  washout: number
  cadence: number
  example: boolean
}) {
  return (
    <MethodFigure
      title="Человек сравнивается с самим собой"
      sub={`${countRu(sample, 'контрольная реплика', 'контрольные реплики', 'контрольных реплик')} незаметно возвращаются в очередь. Если решения разошлись, сместился аннотатор или кодбук.`}
      cap={`${example ? 'Числа взяты для примера: заполните поля, и рисунок изменится. ' : ''}Интерфейс никогда не сообщает, что реплика повторная.`}
    >
      <ol className="an-repeat">
        <li className="first">
          <b>Первая разметка</b>
          <span>Потом перерыв, не меньше {intRu(washout)}{'\u00a0'}ч</span>
        </li>
        <li>
          <b>Повтор 1</b>
          <span>В назначенный день</span>
        </li>
        <li>
          <b>Повтор 2</b>
          <span>Через {intRu(cadence)}{'\u00a0'}ч</span>
        </li>
        <li>
          <b>Повтор 3</b>
          <span>Ещё через {intRu(cadence)}{'\u00a0'}ч</span>
        </li>
      </ol>
    </MethodFigure>
  )
}

function SliceFigure({ from, to }: { from?: string; to?: string }) {
  return (
    <MethodFigure
      title="Срез и порог задают до оценки"
      sub="Так нельзя подобрать удобный отрезок времени, когда результат уже виден."
      cap="Оценка сделана задним числом: расчёт уже видел весь архив. Она не доказывает, что метод справится с будущими сообщениями."
    >
      <ol className="an-slice">
        <li>
          <b>Не участвует</b>
          <span>{from ? `до ${dateRu(from)}` : 'до начала среза'}</span>
        </li>
        <li className="in">
          <b>Срез оценки</b>
          <span>{from && to ? `${dateRu(from)} – ${dateRu(to)}` : 'по этим репликам считают точность'}</span>
        </li>
        <li>
          <b>Не участвует</b>
          <span>{to ? `с ${dateRu(to)}` : 'после конца среза'}</span>
        </li>
      </ol>
    </MethodFigure>
  )
}

const stabilityRow = (name: string, value: ReferenceDriftStability | undefined) => ({
  key: name,
  cells: [
    name,
    intRu(value?.eligible_repeated_units ?? 0),
    value?.exact_stability == null ? 'нет данных' : numRu(value.exact_stability, 2),
    value?.endpoint_stability == null ? 'нет данных' : numRu(value.endpoint_stability, 2),
  ],
})

export function ReferenceReliabilityPanel({
  annotationSet,
  annotator,
  units,
  totalUnits,
}: ReferenceReliabilityPanelProps) {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<ReferencePanelTab>('splits')

  // Blind item display state (never displays acquisition scores or repeat/sentinel flags)
  const [blindAcquisitionItem, setBlindAcquisitionItem] = useState<BlindReferenceQueueItem | null>(
    null,
  )
  const [blindAcquisitionChecked, setBlindAcquisitionChecked] = useState(false)
  const [blindDriftItem, setBlindDriftItem] = useState<BlindReferenceQueueItem | null>(null)
  const [blindDriftChecked, setBlindDriftChecked] = useState(false)

  // Drift protocol creation form (no silent protocol defaults — operator must specify explicitly)
  const [driftSlot, setDriftSlot] = useState<'A' | 'B' | 'FINAL'>('A')
  const [driftSampleSize, setDriftSampleSize] = useState('')
  const [driftSeed, setDriftSeed] = useState('')
  const [driftWashoutHours, setDriftWashoutHours] = useState('')
  const [driftCadenceHours, setDriftCadenceHours] = useState('')
  const [driftFirstRepeatAfter, setDriftFirstRepeatAfter] = useState('')
  const [driftFormError, setDriftFormError] = useState('')
  const [activeDriftActionId, setActiveDriftActionId] = useState<string | null>(null)

  // Chronological manifest creation form (caller-frozen slice boundaries & minimum support)
  const [selectedRunId, setSelectedRunId] = useState('')
  const [sliceKey, setSliceKey] = useState('')
  const [sliceStart, setSliceStart] = useState('')
  const [sliceEnd, setSliceEnd] = useState('')
  const [minSampleUnits, setMinSampleUnits] = useState('')
  const [evalSplit, setEvalSplit] = useState<'train' | 'development' | 'test'>('test')
  const [chronoFormError, setChronoFormError] = useState('')
  const [evaluatingManifestId, setEvaluatingManifestId] = useState<string | null>(null)

  const setId = annotationSet.id

  // Clear annotator-scoped blind previews whenever the active annotator changes
  useEffect(() => {
    setBlindAcquisitionItem(null)
    setBlindAcquisitionChecked(false)
    setBlindDriftItem(null)
    setBlindDriftChecked(false)
  }, [annotator])

  const policiesQuery = useQuery({
    queryKey: ['split-unit-policies', setId],
    queryFn: () => fetchSplitUnitPolicies(setId),
  })
  const acquisitionQuery = useQuery({
    queryKey: ['reference-acquisition-manifests', setId],
    queryFn: () => fetchReferenceAcquisitionManifests(setId),
  })
  const driftQuery = useQuery({
    queryKey: ['reference-drift-protocols', setId],
    queryFn: () => fetchReferenceDriftProtocols(setId),
  })
  const chronoQuery = useQuery({
    queryKey: ['chronological-manifests', setId],
    queryFn: () => fetchChronologicalManifests(setId),
  })
  const snapshotRunsQuery = useQuery({
    queryKey: ['snapshot-runs', annotationSet.snapshot_id],
    queryFn: () => fetchSnapshotRuns(annotationSet.snapshot_id),
    enabled: Boolean(annotationSet.snapshot_id),
  })

  const completedRuns = (Array.isArray(snapshotRunsQuery.data) ? snapshotRunsQuery.data : []).filter(
    (run) =>
      run &&
      typeof run.run_type === 'string' &&
      run.status === 'completed' &&
      run.run_type !== 'human-annotation' &&
      run.run_type !== 'reference-drift-repeat',
  )
  const effectiveRunId = completedRuns.some((run) => run.id === selectedRunId)
    ? selectedRunId
    : completedRuns[0]?.id || ''
  const policies = (Array.isArray(policiesQuery.data) ? policiesQuery.data : []).filter(
    (policy) =>
      policy &&
      typeof policy.task === 'string' &&
      Array.isArray(policy.connected_groups) &&
      Array.isArray(policy.grouping_keys),
  )
  const acquisitionManifests = (
    Array.isArray(acquisitionQuery.data) ? acquisitionQuery.data : []
  ).filter(
    (manifest) =>
      manifest &&
      typeof manifest.selector === 'string' &&
      typeof manifest.population_hash === 'string',
  )
  const driftProtocols = (Array.isArray(driftQuery.data) ? driftQuery.data : []).filter(
    (protocol) =>
      protocol &&
      typeof protocol.original_codebook === 'string' &&
      typeof protocol.manifest_hash === 'string',
  )
  const chronologicalManifests = (Array.isArray(chronoQuery.data) ? chronoQuery.data : []).filter(
    (manifest) =>
      manifest &&
      typeof manifest.evaluation_version === 'string' &&
      Array.isArray(manifest.slice_spec),
  )

  const snapshotPoliciesMutation = useMutation({
    mutationFn: () => snapshotInheritedSplitUnitPolicies(setId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['split-unit-policies', setId] })
    },
  })

  const freezeTestMutation = useMutation({
    mutationFn: () => createFrozenTestManifest(setId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ['reference-acquisition-manifests', setId],
      })
    },
  })

  const nextAcquisitionMutation = useMutation({
    mutationFn: (manifestId: string) => fetchNextAcquisitionBlindItem(manifestId, annotator),
    onSuccess: (item) => {
      setBlindAcquisitionItem(item)
      setBlindAcquisitionChecked(true)
    },
  })

  const createDriftMutation = useMutation({
    mutationFn: () => {
      const sampleSize = Number(driftSampleSize)
      const washoutHours = Number(driftWashoutHours)
      const cadenceHours = Number(driftCadenceHours)
      if (!Number.isInteger(sampleSize) || sampleSize < 1) {
        throw new Error('Контрольных реплик должно быть целое число, не меньше одной.')
      }
      if (!driftSeed.trim()) {
        throw new Error('Укажите зерно выбора: по нему выборку можно повторить.')
      }
      if (!Number.isFinite(washoutHours) || washoutHours <= 0) {
        throw new Error('Укажите перерыв в часах, больше нуля.')
      }
      if (!Number.isFinite(cadenceHours) || cadenceHours <= 0) {
        throw new Error('Укажите шаг повтора в часах, больше нуля.')
      }
      const firstRepeat = localTimeToIso(driftFirstRepeatAfter)
      if (!firstRepeat) {
        throw new Error('Укажите дату и время первого повтора.')
      }
      return createReferenceDriftProtocol(setId, {
        original_slot: driftSlot,
        sample_size: sampleSize,
        seed: driftSeed.trim(),
        washout_period_seconds: Math.round(washoutHours * 3600),
        cadence_seconds: Math.round(cadenceHours * 3600),
        first_repeat_after: firstRepeat,
      })
    },
    onSuccess: async () => {
      setDriftFormError('')
      await queryClient.invalidateQueries({ queryKey: ['reference-drift-protocols', setId] })
    },
    onError: (error) => {
      setDriftFormError(error instanceof Error ? error.message : String(error))
    },
  })

  const advanceDriftMutation = useMutation({
    mutationFn: (protocolId: string) => {
      setActiveDriftActionId(protocolId)
      return advanceReferenceDriftProtocol(protocolId)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['reference-drift-protocols', setId] })
    },
  })

  const missedDriftMutation = useMutation({
    mutationFn: (protocolId: string) => {
      setActiveDriftActionId(protocolId)
      return recordMissedReferenceDriftChecks(protocolId)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['reference-drift-protocols', setId] })
    },
  })

  const nextBlindDriftMutation = useMutation({
    mutationFn: () => fetchNextBlindReferenceItem(setId, annotator),
    onSuccess: (item) => {
      setBlindDriftItem(item)
      setBlindDriftChecked(true)
    },
  })

  const createChronoMutation = useMutation({
    mutationFn: () => {
      if (!effectiveRunId) {
        throw new Error('Для этого снимка нет завершённых расчётов.')
      }
      if (policies.length === 0) {
        throw new Error('Сначала зафиксируйте правила на вкладке «Разбиение».')
      }
      const parsedMin = Number(minSampleUnits)
      const startAt = localTimeToIso(sliceStart)
      const endAt = localTimeToIso(sliceEnd)
      if (!sliceKey.trim() || !startAt || !endAt) {
        throw new Error('Укажите название, начало и конец среза.')
      }
      if (!Number.isInteger(parsedMin) || parsedMin < 1) {
        throw new Error('Минимум реплик — целое число, не меньше одной.')
      }
      return createChronologicalManifest(setId, effectiveRunId, {
        split_policy_ids: policies.map((policy) => policy.id),
        slices: [
          {
            key: sliceKey.trim(),
            start_at: startAt,
            end_at: endAt,
          },
        ],
        minimum_support: { sample_units: parsedMin },
        evaluation_splits: [evalSplit],
        uncertainty_procedure: {
          method: 'connected_group_bootstrap_percentile',
          repetitions: 40,
          confidence_level: 0.95,
          seed: 1701,
        },
        operating_policy: { threshold_retuning: 'forbidden' },
      })
    },
    onSuccess: async () => {
      setChronoFormError('')
      await queryClient.invalidateQueries({ queryKey: ['chronological-manifests', setId] })
    },
    onError: (error) => {
      setChronoFormError(error instanceof Error ? error.message : String(error))
    },
  })

  const evaluateChronoMutation = useMutation({
    mutationFn: (manifestId: string) => {
      setEvaluatingManifestId(manifestId)
      return evaluateChronologicalManifest(manifestId)
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['chronological-manifests', setId] })
    },
  })

  const testManifest = acquisitionManifests.find(
    (manifest) => manifest.source_lineage?.selector_metadata?.manifest_role === 'FROZEN_EVALUATION',
  )
  const queueManifest = acquisitionManifests.find(
    (manifest) => manifest.selector === 'reference_active_learning',
  )
  const latestDrift = driftProtocols[0]
  const latestSlice = chronologicalManifests[0]?.slice_spec[0]
  const number = (text: string, saved: number | undefined, sample: number) =>
    Number(text) > 0 ? Number(text) : (saved ?? sample)
  const loadError =
    policiesQuery.error ?? acquisitionQuery.error ?? driftQuery.error ?? chronoQuery.error
  const tabs: Array<[ReferencePanelTab, string, number]> = [
    ['splits', 'Разбиение', policies.length],
    ['acquisition', 'Отбор и проверка', acquisitionManifests.length],
    ['drift', 'Дрейф', driftProtocols.length],
    ['chronological', 'Хронология', chronologicalManifests.length],
  ]

  return (
    <section className="ov-sec vw-rule" aria-label="Как набор защищён от самообмана">
      <header>
        <h2>
          Как набор защищён от самообмана <MethodTip tip="referenceReliability" />
        </h2>
        <p className="ov-note">
          Четыре протокола. Слепая очередь скрывает причины отбора и повторный контроль.
        </p>
      </header>
      <div className="vw-seg" role="tablist" aria-label="Протоколы надёжности">
        {tabs.map(([id, name, count]) => (
          <button
            key={id}
            role="tab"
            type="button"
            aria-selected={tab === id}
            onClick={() => setTab(id)}
          >
            {name} ({count})
          </button>
        ))}
      </div>
      {loadError ? (
        <p className="mt-error" role="alert">
          Протоколы не загрузились: {loadError.message}
        </p>
      ) : null}

      {tab === 'splits' ? (
        <>
          <SplitFigure units={units} totalUnits={totalUnits} />
          {policies.length ? (
            <>
              <MethodTable
                head={['Что размечают', 'Что независимо', 'Групп', 'На что переносится вывод']}
                numeric={[2]}
                rows={policies.map((policy) => ({
                  key: policy.id,
                  cells: [
                    kindRu(policy.task),
                    INDEPENDENT[policy.independence_unit] ?? policy.independence_unit,
                    intRu(policy.connected_groups.length),
                    <>
                      {TARGETS[policy.generalization_target] ?? policy.generalization_target}
                      {policy.limitation ? (
                        <span className="ov-note"> Ограничение: {policy.limitation}</span>
                      ) : null}
                    </>,
                  ],
                }))}
              />
              <Fold title="Ключи и хеши правил">
                <ul className="mt-limits">
                  {policies.map((policy) => (
                    <li key={policy.id}>
                      {kindRu(policy.task)}: <code>{policy.grouping_keys.join(', ')}</code>,{' '}
                      <code>{policy.claim_scope}</code>, <code>{policy.manifest_hash.slice(0, 12)}</code>
                    </li>
                  ))}
                </ul>
              </Fold>
            </>
          ) : null}
          <div className="vw-acts">
            <button
              type="button"
              className="vw-btn"
              disabled={snapshotPoliciesMutation.isPending}
              onClick={() => snapshotPoliciesMutation.mutate()}
            >
              <Snowflake size={15} aria-hidden="true" />{' '}
              {snapshotPoliciesMutation.isPending ? 'Фиксируем…' : 'Зафиксировать правила набора'}
            </button>
            {policies.length ? null : (
              <span className="ov-note">
                Правила ещё не заморожены. Без них нельзя создать очередь отбора и новую оценку.
              </span>
            )}
          </div>
          <Problem error={snapshotPoliciesMutation.error} />
        </>
      ) : null}

      {tab === 'acquisition' ? (
        <>
          <AcquisitionFigure
            steps={[
              {
                name: 'Правила разбиения',
                done: policies.length > 0,
                text: policies.length ? 'Записаны и неизменны' : 'Ещё не заморожены',
              },
              {
                name: 'Контрольная выборка',
                done: Boolean(testManifest),
                text: testManifest
                  ? `${countRu(testManifest.population_count, 'реплика выбрана', 'реплики выбраны', 'реплик выбрано')} без подсказок`
                  : 'Ещё не заморожена',
              },
              {
                name: 'Отбор для обучения',
                done: Boolean(queueManifest),
                text: queueManifest
                  ? countRu(queueManifest.population_count, 'реплика', 'реплики', 'реплик')
                  : 'Ещё не сделан',
              },
              {
                name: 'Слепая очередь',
                done: Boolean(queueManifest),
                text: 'Человек не видит, почему выпала реплика',
              },
            ]}
          />
          {acquisitionManifests.length ? (
            <MethodTable
              head={['Выборка', 'Реплик', 'Исключено', 'Хеш']}
              numeric={[1, 2]}
              rows={acquisitionManifests.map((manifest) => {
                const role = manifest.source_lineage?.selector_metadata?.manifest_role
                return {
                  key: manifest.id,
                  cells: [
                    `${manifest.selector === 'reference_active_learning' ? 'Очередь отбора' : 'Контрольная выборка'}, ${role ? (ROLES[role] ?? role) : 'роль не указана'}`,
                    intRu(manifest.population_count),
                    intRu(manifest.exclusion_count),
                    <code>{manifest.population_hash.slice(0, 12)}</code>,
                  ],
                }
              })}
            />
          ) : null}
          <div className="vw-acts">
            <button
              type="button"
              className="vw-btn"
              disabled={freezeTestMutation.isPending}
              onClick={() => freezeTestMutation.mutate()}
            >
              <Snowflake size={15} aria-hidden="true" />{' '}
              {freezeTestMutation.isPending ? 'Замораживаем…' : 'Заморозить контрольную выборку'}
            </button>
            {acquisitionManifests
              .filter((manifest) => manifest.selector === 'reference_active_learning')
              .map((manifest) => (
                <button
                  key={manifest.id}
                  type="button"
                  className="vw-btn"
                  disabled={nextAcquisitionMutation.isPending}
                  onClick={() => nextAcquisitionMutation.mutate(manifest.id)}
                >
                  Следующая реплика очереди
                </button>
              ))}
          </div>
          <Problem error={freezeTestMutation.error ?? nextAcquisitionMutation.error} />
          {blindAcquisitionChecked ? (
            <BlindItem item={blindAcquisitionItem} empty={`Очередь для ${annotator} закончилась.`} />
          ) : null}
        </>
      ) : null}

      {tab === 'drift' ? (
        <>
          <DriftFigure
            sample={number(driftSampleSize, latestDrift?.sentinel_unit_count, 5)}
            washout={number(
              driftWashoutHours,
              latestDrift && Math.round(latestDrift.washout_period_seconds / 3600),
              24,
            )}
            cadence={number(
              driftCadenceHours,
              latestDrift && Math.round(latestDrift.cadence_seconds / 3600),
              168,
            )}
            example={!latestDrift && !(driftSampleSize && driftWashoutHours && driftCadenceHours)}
          />
          {driftProtocols.map((protocol) => (
            <article className="lab-card" key={protocol.id}>
              <header>
                <h3>
                  {countRu(
                    protocol.sentinel_unit_count,
                    'контрольная реплика',
                    'контрольные реплики',
                    'контрольных реплик',
                  )}
                </h3>
              </header>
              <p className="ov-note">
                Перерыв {hours(protocol.washout_period_seconds)} ч, шаг повтора{' '}
                {hours(protocol.cadence_seconds)} ч, первый повтор {dateTimeRu(protocol.first_repeat_after)}.
                Кодбук <code>{protocol.original_codebook}</code>
                {protocol.repeated_codebook === protocol.original_codebook ? (
                  ''
                ) : (
                  <>
                    , повтор по <code>{protocol.repeated_codebook}</code>
                  </>
                )}
                .
              </p>
              {protocol.summary ? (
                <>
                  <MethodTable
                    head={['Тот же человек', 'Реплик', 'Решение совпало', 'Цель связи совпала']}
                    numeric={[1, 2, 3]}
                    rows={[
                      stabilityRow('Кодбук прежний', protocol.summary.within_annotator_within_codebook),
                      stabilityRow(
                        'Кодбук изменился',
                        protocol.summary.within_annotator_before_after_codebook_revision,
                      ),
                    ]}
                  />
                  <p className="ov-note">
                    Доля совпадений от 0 до 1. Повторил другой человек:{' '}
                    {intRu(protocol.summary.reviewer_changed?.count ?? 0)}, это считается отдельно.
                    Пропущено: {intRu(protocol.summary.incomplete_checks ?? 0)}, не подошло:{' '}
                    {intRu(protocol.summary.ineligible_checks ?? 0)}. Повтор не заменяет второго
                    независимого аннотатора.
                  </p>
                </>
              ) : null}
              <div className="vw-acts">
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={advanceDriftMutation.isPending || missedDriftMutation.isPending}
                  onClick={() => advanceDriftMutation.mutate(protocol.id)}
                >
                  Начать следующий повтор
                </button>
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={advanceDriftMutation.isPending || missedDriftMutation.isPending}
                  onClick={() => missedDriftMutation.mutate(protocol.id)}
                >
                  Записать пропуски
                </button>
              </div>
              {activeDriftActionId === protocol.id ? (
                <Problem error={advanceDriftMutation.error ?? missedDriftMutation.error} />
              ) : null}
            </article>
          ))}
          <form
            className="vw-form mt-form"
            aria-label="Новый протокол дрейфа"
            onSubmit={(event) => {
              event.preventDefault()
              createDriftMutation.mutate()
            }}
          >
            <label>
              Кого проверяем
              <select
                value={driftSlot}
                onChange={(event) => setDriftSlot(event.target.value as 'A' | 'B' | 'FINAL')}
              >
                <option value="A">Аннотатор A</option>
                <option value="B">Аннотатор B</option>
                <option value="FINAL">Согласующий</option>
              </select>
            </label>
            {(
              [
                ['Контрольных реплик', driftSampleSize, setDriftSampleSize, 'Например, 5'],
                ['Зерно выбора', driftSeed, setDriftSeed, 'pilot-drift-seed'],
                ['Перерыв, часов', driftWashoutHours, setDriftWashoutHours, 'Например, 24'],
                ['Шаг повтора, часов', driftCadenceHours, setDriftCadenceHours, 'Например, 168'],
              ] as const
            ).map(([name, value, change, hint]) => (
              <label key={name}>
                {name}
                <input
                  className="vw-in"
                  value={value}
                  inputMode={name === 'Зерно выбора' ? undefined : 'numeric'}
                  placeholder={hint}
                  onChange={(event) => change(event.target.value)}
                />
              </label>
            ))}
            <label>
              Первый повтор
              <input
                className="vw-in"
                type="datetime-local"
                value={driftFirstRepeatAfter}
                onChange={(event) => setDriftFirstRepeatAfter(event.target.value)}
              />
            </label>
            <div className="vw-acts an-wide">
              <button type="submit" className="vw-btn" disabled={createDriftMutation.isPending}>
                <Snowflake size={15} aria-hidden="true" />{' '}
                {createDriftMutation.isPending ? 'Создаём…' : 'Заморозить протокол'}
              </button>
              <button
                type="button"
                className="vw-btn"
                disabled={nextBlindDriftMutation.isPending}
                onClick={() => nextBlindDriftMutation.mutate()}
              >
                Следующая реплика очереди
              </button>
              {driftProtocols.length ? null : (
                <span className="ov-note">Протоколов дрейфа для этого набора ещё нет.</span>
              )}
            </div>
          </form>
          {driftFormError ? (
            <p className="mt-error" role="alert">
              {driftFormError}
            </p>
          ) : null}
          <Problem error={nextBlindDriftMutation.error} />
          {blindDriftChecked ? (
            <BlindItem item={blindDriftItem} empty="Сейчас размечать нечего." />
          ) : null}
        </>
      ) : null}

      {tab === 'chronological' ? (
        <>
          <SliceFigure
            from={localTimeToIso(sliceStart) ?? latestSlice?.start_at}
            to={localTimeToIso(sliceEnd) ?? latestSlice?.end_at}
          />
          {chronologicalManifests.map((manifest) => (
            <article className="lab-card" key={manifest.id}>
              <header>
                <h3>{countRu(manifest.slice_spec.length, 'срез', 'среза', 'срезов')}</h3>
              </header>
              <p className="ov-note">
                Расчёт <code>{manifest.analysis_run_id.slice(0, 8)}</code>, правил разбиения:{' '}
                {intRu(manifest.split_policy_ids.length)}, заморожен {dateRu(manifest.frozen_at)}.
              </p>
              {manifest.latest_result ? (
                <>
                  <MethodTable
                    head={['Срез', 'Данных', 'Реплик', 'macro-F1', 'micro-F1', 'Чего не хватает']}
                    numeric={[2, 3, 4]}
                    minWidth={640}
                    rows={(manifest.latest_result.report.chronological_slices ?? []).map((item, index) => ({
                      key: item.slice?.key || `slice-${index + 1}`,
                      cells: [
                        item.slice?.key || `Срез ${index + 1}`,
                        item.evidence_status === 'SUPPORTED'
                          ? 'хватает'
                          : item.evidence_status === 'INSUFFICIENT_SUPPORT'
                            ? 'мало'
                            : item.evidence_status,
                        intRu(item.metrics?.sample_units ?? 0),
                        item.metrics?.task_macro_f1 == null ? 'нет' : numRu(item.metrics.task_macro_f1, 2),
                        item.metrics?.micro_f1 == null ? 'нет' : numRu(item.metrics.micro_f1, 2),
                        (item.support?.failures ?? []).map(failureRu).join('; ') || '—',
                      ],
                    }))}
                  />
                  <Fold title="Полный отчёт">
                    <pre className="an-json">{JSON.stringify(manifest.latest_result.report, null, 2)}</pre>
                  </Fold>
                </>
              ) : null}
              <div className="vw-acts">
                <button
                  type="button"
                  className="vw-btn sm"
                  disabled={evaluateChronoMutation.isPending}
                  onClick={() => evaluateChronoMutation.mutate(manifest.id)}
                >
                  {evaluateChronoMutation.isPending && evaluatingManifestId === manifest.id
                    ? 'Оцениваем…'
                    : 'Оценить'}
                </button>
              </div>
              {evaluatingManifestId === manifest.id ? (
                <Problem error={evaluateChronoMutation.error} />
              ) : null}
            </article>
          ))}
          <form
            className="vw-form mt-form"
            aria-label="Новый срез"
            onSubmit={(event) => {
              event.preventDefault()
              createChronoMutation.mutate()
            }}
          >
            <label>
              Расчёт
              <select value={effectiveRunId} onChange={(event) => setSelectedRunId(event.target.value)}>
                {completedRuns.length ? (
                  completedRuns.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.run_type} ({run.id.slice(0, 8)})
                    </option>
                  ))
                ) : (
                  <option value="">Нет завершённых расчётов</option>
                )}
              </select>
            </label>
            <label>
              Название среза
              <input
                className="vw-in"
                value={sliceKey}
                placeholder="2026-Q1"
                onChange={(event) => setSliceKey(event.target.value)}
              />
            </label>
            <label>
              По каким репликам
              <select
                value={evalSplit}
                onChange={(event) => setEvalSplit(event.target.value as 'train' | 'development' | 'test')}
              >
                {(['test', 'development', 'train'] as const).map((split) => (
                  <option key={split} value={split}>
                    {SPLITS[split]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Начало
              <input
                className="vw-in"
                type="datetime-local"
                value={sliceStart}
                onChange={(event) => setSliceStart(event.target.value)}
              />
            </label>
            <label>
              Конец, не включая
              <input
                className="vw-in"
                type="datetime-local"
                value={sliceEnd}
                onChange={(event) => setSliceEnd(event.target.value)}
              />
            </label>
            <label>
              Минимум реплик
              <input
                className="vw-in"
                inputMode="numeric"
                value={minSampleUnits}
                placeholder="Например, 5"
                onChange={(event) => setMinSampleUnits(event.target.value)}
              />
            </label>
            <div className="vw-acts an-wide">
              <button type="submit" className="vw-btn" disabled={createChronoMutation.isPending}>
                <Snowflake size={15} aria-hidden="true" />{' '}
                {createChronoMutation.isPending ? 'Создаём…' : 'Заморозить срез'}
              </button>
              {chronologicalManifests.length ? null : (
                <span className="ov-note">Срезов для этого набора ещё нет.</span>
              )}
            </div>
          </form>
          {chronoFormError ? (
            <p className="mt-error" role="alert">
              {chronoFormError}
            </p>
          ) : null}
        </>
      ) : null}
    </section>
  )
}
