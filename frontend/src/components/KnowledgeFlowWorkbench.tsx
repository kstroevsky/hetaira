import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import {
  createKnowledgeEvent,
  createKnowledgeFlowRun,
  fetchKnowledgeFlow,
  fetchKnowledgeFlowRuns,
  fetchOutcomeRuns,
} from '../api/client'
import type { KnowledgeEvent, KnowledgeExposureEvidence, KnowledgeTrace } from '../api/types'
import { useParticipantNames } from '../hooks/useParticipantNames'
import { useRevisionMessages } from '../hooks/useRevisionMessages'
import { AnalysisPreflight } from './AnalysisPreflight'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { usePagedItems } from './pagedCollection'
import { RunPicker } from './ui/DomainKit'
import { countRu, dateRu, dateTimeRu, excerptRu, intRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
  MethodError,
  MethodFigure,
  MethodLoading,
  MethodPage,
  MethodSection,
  MethodTable,
  MethodTrust,
  RunButton,
} from './ui/MethodFrame'
import { availabilityRu, hindsightRu, outcomeStateRu, reasonRu } from './ui/methodLabels'
import { ScrollArea } from './ui/ScrollArea'

const LABEL = 'Потоки знаний'
const PEOPLE_SHOWN = 9

const EVENTS: Record<KnowledgeEvent['event_type'], string> = {
  INTRODUCED: 'Впервые прозвучала',
  EXPOSED: 'Увидел',
  ACKNOWLEDGED: 'Отметил, что получил',
  REUSED: 'Повторил',
  ENDORSED: 'Одобрил',
  TRANSMITTED: 'Передал',
  INCORPORATED_INTO_DECISION: 'Вошла в решение',
}
const LEVELS = {
  OBSERVED: 'Точно видел',
  LIKELY: 'Вероятно',
  POTENTIAL: 'Возможно',
  UNKNOWN: 'Неизвестно',
} as const
const REVIEW = {
  CONFIRMED: 'Подтверждено',
  DISPUTED: 'Спорно',
  REJECTED: 'Отклонено',
  ABSTAIN: 'Воздержались',
} as const
const ALTERNATIVES: Record<string, [string, string]> = {
  INDEPENDENT_REINVENTION: ['Придумали независимо.', 'Похожая мысль могла прийти сама.'],
  UNOBSERVED_EXTERNAL_SOURCE: ['Узнали вне чата.', 'Архив этого не покажет.'],
  PRIOR_HISTORY: ['Знали раньше.', 'Что было до начала архива, неизвестно.'],
  POSSIBLE_PRIOR_SOURCE: ['Взяли из более ранней реплики.', 'Мысль звучала и до этого.'],
}

/* What is known about one person and one thought, from the strongest sign to the weakest */
const CELLS = {
  author: { name: 'автор', key: 'Автор первого появления в архиве' },
  reused: { name: 'повторил', key: 'Повторил мысль' },
  seen: { name: 'видел', key: 'Есть свидетельство, что видел именно эту мысль' },
  reply: { name: 'ответ', key: 'Ответил на реплику' },
  likely: { name: 'вероятно', key: 'Есть реплики до и после неё' },
  possible: { name: 'возможно', key: 'Есть реплики раньше в той же части разговора' },
  none: { name: 'неизвестно', key: 'Нет данных' },
} as const
type Cell = keyof typeof CELLS

function cellOf(trace: KnowledgeTrace, person: string): Cell {
  const events = trace.events.filter((event) => event.actor_id === person)
  if (events.some((event) => event.event_type === 'INTRODUCED')) return 'author'
  if (events.some((event) => event.event_type === 'REUSED')) return 'reused'
  const signs = trace.opportunities_and_exposure.filter((item) => item.participant_id === person)
  if (
    events.some((event) => event.event_type === 'EXPOSED') ||
    signs.some((item) => item.concept_exposure_level === 'OBSERVED')
  )
    return 'seen'
  if (signs.some((item) => item.basis === 'SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY')) return 'reply'
  if (signs.some((item) => item.concept_exposure_level === 'LIKELY')) return 'likely'
  if (signs.some((item) => item.concept_exposure_level === 'POTENTIAL')) return 'possible'
  return 'none'
}

function signRu(item: KnowledgeExposureEvidence): string {
  if (item.basis === 'SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY')
    return 'ответил на реплику; прочёл ли мысль, неизвестно'
  const level = LEVELS[item.concept_exposure_level].toLowerCase()
  return `${level} видел${
    item.retrospective_proxy_uses_future_bracket
      ? ': есть реплики до и после, это видно только задним числом'
      : item.basis === 'PRIOR_SAME_EPISODE_PARTICIPATION'
        ? ': есть реплики раньше в той же части разговора'
        : ''
  }`
}

type DecisionState = {
  state?: string
  status?: string | null
  tied_statuses?: string[]
  reversal_status?: string
}
function decisionRu(value: DecisionState | null | undefined): string {
  if (!value) return 'неизвестно'
  if (value.state === 'CONFLICTED')
    return `записи спорят: ${(value.tied_statuses ?? []).map(outcomeStateRu).join(' или ')}`
  if (value.reversal_status === 'REVERSED') return 'отменено'
  if (value.reversal_status === 'NOT_REVERSED') return 'не отменено'
  return value.status ? outcomeStateRu(value.status) : 'неизвестно'
}

function localTimeToIso(value: string): string | undefined {
  if (!value.trim()) return undefined
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString()
}

const keyOf = (trace: KnowledgeTrace) =>
  String(trace.identity_reference.cluster_id ?? trace.identity_reference.cluster_key ?? trace.events[0]?.id)

export function KnowledgeFlowWorkbench(props: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  return <KnowledgeFlowWorkbenchInner key={props.corpusId} {...props} />
}

const originOf = (trace: KnowledgeTrace) =>
  trace.events.find((event) => event.event_type === 'INTRODUCED') ?? trace.events[0]
/** Texts for more thoughts than this would slow the page; the rest keep their short id. */
const TITLED_TRACES = 400

function KnowledgeFlowWorkbenchInner({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  const queryClient = useQueryClient()
  const nameOf = useParticipantNames(corpusId)
  const mountedRef = useRef(true)
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  const [selectedRunId, setSelectedRunId] = useState('')
  const [selectedOutcomeRunOverride, setSelectedOutcomeRunOverride] = useState<string | null>(null)

  const [eventType, setEventType] = useState<KnowledgeEvent['event_type']>('EXPOSED')
  const [subjectScope, setSubjectScope] = useState<KnowledgeEvent['subject_scope']>(
    'PROPOSITION_MENTION',
  )
  const [subjectId, setSubjectId] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [reviewState, setReviewState] = useState<'CONFIRMED' | 'DISPUTED' | 'REJECTED' | 'ABSTAIN'>(
    'CONFIRMED',
  )
  const [exposureLevel, setExposureLevel] = useState<
    'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
  >('OBSERVED')
  const [actorId, setActorId] = useState('')
  const [sourceParticipantId, setSourceParticipantId] = useState('')
  const [recipientId, setRecipientId] = useState('')
  const [eventAt, setEventAt] = useState('')
  const [sourceRevisionId, setSourceRevisionId] = useState('')
  const [startCodepoint, setStartCodepoint] = useState('')
  const [endCodepoint, setEndCodepoint] = useState('')
  const [decisionObjectId, setDecisionObjectId] = useState('')
  const [evidenceNote, setEvidenceNote] = useState('')

  const runsQuery = useQuery({
    queryKey: ['knowledge-flow-runs', corpusId],
    queryFn: ({ signal }) => fetchKnowledgeFlowRuns(corpusId, signal),
    retry: false,
  })
  const outcomeRunsQuery = useQuery({
    queryKey: ['outcome-runs', corpusId],
    queryFn: ({ signal }) => fetchOutcomeRuns(corpusId, signal),
    retry: false,
  })
  const knowledgeQuery = useQuery({
    queryKey: ['knowledge-flow', corpusId, selectedRunId],
    queryFn: () => fetchKnowledgeFlow(corpusId, selectedRunId || undefined),
    retry: false,
  })
  const createMutation = useMutation({
    mutationFn: (vars: { corpusId: string; outcomeRunId: string; pinReturnedRun: boolean }) =>
      createKnowledgeFlowRun(vars.corpusId, {
        ...(vars.outcomeRunId ? { outcome_run_id: vars.outcomeRunId } : {}),
      }),
    onSuccess: async (data, vars) => {
      if (vars.pinReturnedRun) {
        queryClient.setQueryData(['knowledge-flow', vars.corpusId, data.run.id], data)
        if (mountedRef.current) {
          setSelectedRunId(data.run.id)
          setSelectedOutcomeRunOverride(null)
        }
        await queryClient.invalidateQueries({ queryKey: ['knowledge-flow-runs', vars.corpusId] })
        await queryClient.invalidateQueries({
          queryKey: ['knowledge-flow', vars.corpusId, ''],
          exact: true,
        })
      } else {
        queryClient.setQueryData(['knowledge-flow', vars.corpusId, ''], data)
        if (mountedRef.current) {
          setSelectedRunId('')
          setSelectedOutcomeRunOverride(null)
        }
        await queryClient.invalidateQueries({ queryKey: ['knowledge-flow-runs', vars.corpusId] })
      }
    },
  })
  const eventMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      runId: string
      selectedRunKey: string
      pinnedOutcomeRunId: string | null
      eventType: KnowledgeEvent['event_type']
      subjectScope: KnowledgeEvent['subject_scope']
      subjectId: string
      reviewer: string
      reviewState: 'CONFIRMED' | 'DISPUTED' | 'REJECTED' | 'ABSTAIN'
      exposureLevel: 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN'
      actorId: string
      sourceParticipantId: string
      recipientId: string
      eventAtText: string
      sourceRevisionId: string
      startText: string
      endText: string
      decisionObjectId: string
      evidenceNote: string
    }) => {
      if (!vars.subjectId.trim()) throw new Error('Укажите идентификатор упоминания')
      if (!vars.reviewer.trim()) throw new Error('Укажите имя проверяющего')
      const startTrim = vars.startText.trim()
      const endTrim = vars.endText.trim()
      if ((startTrim === '') !== (endTrim === '')) {
        throw new Error('Укажите и начало, и конец фрагмента')
      }
      let parsedStart: number | undefined
      let parsedEnd: number | undefined
      if (startTrim !== '' && endTrim !== '') {
        if (!/^\d+$/.test(startTrim) || !/^\d+$/.test(endTrim)) {
          throw new Error('Начало и конец фрагмента — целые числа не меньше нуля')
        }
        parsedStart = Number.parseInt(startTrim, 10)
        parsedEnd = Number.parseInt(endTrim, 10)
        if (parsedEnd <= parsedStart) {
          throw new Error('Конец фрагмента должен быть больше начала')
        }
        if (!vars.sourceRevisionId.trim()) {
          throw new Error('К фрагменту нужна версия реплики')
        }
      }

      const actor = vars.actorId.trim()
      const sourceParticipant = vars.sourceParticipantId.trim()
      const recipient = vars.recipientId.trim()
      const note = vars.evidenceNote.trim()
      const eventAtIso = localTimeToIso(vars.eventAtText)
      if (vars.eventAtText.trim() && !eventAtIso) {
        throw new Error('Укажите корректную дату и время события')
      }

      if (
        (vars.eventType === 'EXPOSED' ||
          vars.eventType === 'ACKNOWLEDGED' ||
          vars.eventType === 'REUSED' ||
          vars.eventType === 'ENDORSED') &&
        !actor
      ) {
        throw new Error('Для этого события укажите участника')
      }

      const evidence: Array<Record<string, unknown>> = []
      if (vars.eventType === 'EXPOSED') {
        if (vars.exposureLevel !== 'OBSERVED') {
          throw new Error('«Увидел» можно записать, только если это точно известно')
        }
        if (!note) {
          throw new Error('Напишите, откуда известно, что участник видел именно эту мысль')
        }
        evidence.push({
          kind: 'CONCEPT_SPECIFIC_EXPOSURE',
          concept_specific: true,
          text: note,
        })
      } else if (vars.eventType === 'ACKNOWLEDGED') {
        if (vars.reviewState === 'CONFIRMED' && !note) {
          throw new Error('Напишите, где участник прямо отметил эту мысль')
        }
        if (note) {
          evidence.push({ kind: 'EXPLICIT_ACKNOWLEDGMENT', text: note })
        }
      } else if (vars.eventType === 'ENDORSED') {
        if (vars.reviewState === 'CONFIRMED' && !note) {
          throw new Error('Напишите, где участник прямо одобрил эту мысль')
        }
        if (note) {
          evidence.push({ kind: 'EXPLICIT_ENDORSEMENT', text: note })
        }
      } else if (vars.eventType === 'TRANSMITTED') {
        if (!sourceParticipant || !recipient) {
          throw new Error('Укажите, кто передал мысль и кому')
        }
        if (sourceParticipant === recipient) {
          throw new Error('Передал и получил должны быть разные люди')
        }
        if (!note) {
          throw new Error('Напишите, откуда известно о передаче')
        }
        evidence.push({
          kind: 'TRANSMISSION_ATTRIBUTION',
          source_participant_id: sourceParticipant,
          recipient_id: recipient,
          text: note,
        })
      } else if (vars.eventType === 'INCORPORATED_INTO_DECISION') {
        if (!vars.pinnedOutcomeRunId) {
          throw new Error('Сначала свяжите этот расчёт с исходами')
        }
        if (!vars.decisionObjectId.trim()) {
          throw new Error('Укажите идентификатор решения')
        }
        if (
          !vars.sourceRevisionId.trim() ||
          parsedStart === undefined ||
          parsedEnd === undefined
        ) {
          throw new Error('Укажите версию реплики и фрагмент')
        }
        if (!eventAtIso) {
          throw new Error('Укажите, когда мысль вошла в решение: позже, чем её повторили')
        }
        if (note) {
          evidence.push({ kind: 'human_review_note', text: note })
        }
      } else if (note) {
        evidence.push({ kind: 'human_review_note', text: note })
      }

      const data = await createKnowledgeEvent(vars.corpusId, {
        run_id: vars.runId,
        event_type: vars.eventType,
        subject_scope: vars.subjectScope,
        subject_id: vars.subjectId.trim(),
        reviewer: vars.reviewer.trim(),
        review_state: vars.reviewState,
        exposure_level: vars.exposureLevel,
        ...(vars.eventType !== 'TRANSMITTED' && actor ? { actor_id: actor } : {}),
        ...(vars.eventType === 'TRANSMITTED' && sourceParticipant
          ? { source_participant_id: sourceParticipant }
          : {}),
        ...(vars.eventType === 'TRANSMITTED' && recipient ? { recipient_id: recipient } : {}),
        ...(eventAtIso ? { event_at: eventAtIso } : {}),
        ...(vars.sourceRevisionId.trim()
          ? { source_revision_id: vars.sourceRevisionId.trim() }
          : {}),
        ...(parsedStart !== undefined ? { source_start_codepoint: parsedStart } : {}),
        ...(parsedEnd !== undefined ? { source_end_codepoint: parsedEnd } : {}),
        ...(vars.eventType === 'INCORPORATED_INTO_DECISION' && vars.decisionObjectId.trim()
          ? { decision_outcome_object_id: vars.decisionObjectId.trim() }
          : {}),
        ...(evidence.length ? { evidence } : {}),
      })
      return { data, vars }
    },
    onSuccess: async ({ data, vars }) => {
      queryClient.setQueryData(['knowledge-flow', vars.corpusId, vars.selectedRunKey], data)
      if (mountedRef.current) {
        setSubjectId('')
        setActorId('')
        setSourceRevisionId('')
        setStartCodepoint('')
        setEndCodepoint('')
        setEvidenceNote('')
        setDecisionObjectId('')
        setSourceParticipantId('')
        setRecipientId('')
        setEventAt('')
      }
      await queryClient.invalidateQueries({ queryKey: ['knowledge-flow', vars.corpusId] })
    },
  })
  const data = knowledgeQuery.data
  const tracePage = usePagedItems(data?.traces ?? [], 8)
  const uptakePage = usePagedItems(data?.uptake_summaries ?? [], 8)
  const introducedIds = new Set(uptakePage.items.map((item) => item.introduced_event_id))
  const { messages, loading: textsLoading } = useRevisionMessages(corpusId, data?.run.snapshot_id, [
    ...tracePage.items.map((trace) => originOf(trace)?.source_revision_id),
    ...(data?.traces ?? [])
      .filter((trace) => trace.events.some((event) => introducedIds.has(event.id)))
      .map((trace) => originOf(trace)?.source_revision_id),
    ...(data?.traces ?? []).slice(0, TITLED_TRACES).map((trace) => originOf(trace)?.source_revision_id),
  ])
  const runs = runsQuery.data ?? []
  const outcomeRuns = outcomeRunsQuery.data ?? []
  const selectRun = (id: string) => {
    setSelectedRunId(id)
    setSelectedOutcomeRunOverride(null)
    eventMutation.reset()
  }
  const outcomeOptions = (
    <>
      <option value="">Без связи с исходами</option>
      {data?.dependencies.outcome_run_id &&
      !outcomeRuns.some((item) => item.id === data.dependencies.outcome_run_id) ? (
        <option value={data.dependencies.outcome_run_id}>
          Связан сейчас, {data.dependencies.outcome_run_id.slice(0, 8)}
        </option>
      ) : null}
      {outcomeRuns.map((item) => (
        <option key={item.id} value={item.id}>
          {item.completed_at ? dateTimeRu(item.completed_at) : `Расчёт ${item.id.slice(0, 8)}`}, снимок{' '}
          {item.snapshot_id.slice(0, 8)}
        </option>
      ))}
    </>
  )
  const outcomeRunsError = outcomeRunsQuery.error ? (
    <p className="mt-error" role="alert">
      Список исходов не загрузился: {outcomeRunsQuery.error.message}
    </p>
  ) : null

  if (knowledgeQuery.isLoading) return <MethodLoading label={LABEL}>Загружаем мысли…</MethodLoading>
  if (knowledgeQuery.error || !data)
    return (
      <MethodEmpty
        label={LABEL}
        title={selectedRunId ? 'Этот расчёт недоступен' : 'Пути мыслей ещё не искали'}
        text="Покажет, кто мог увидеть мысль и повторил ли её. Ответ на сообщение не считается доказательством, что мысль прочли."
        kind="knowledge"
        caption="Строка — мысль, столбец — участник. Чем бледнее клетка, тем слабее основание."
        action={
          <RunButton
            primary
            pending={createMutation.isPending}
            onRun={() =>
              createMutation.mutate({
                corpusId,
                outcomeRunId: selectedOutcomeRunOverride ?? '',
                pinReturnedRun: false,
              })
            }
          >
            Проследить мысли
          </RunButton>
        }
      >
        <MethodError error={createMutation.error} />
        {knowledgeQuery.error &&
        (selectedRunId || !/not found|has not been built/i.test(String(knowledgeQuery.error))) ? (
          <p className="mt-error" role="alert">
            {knowledgeQuery.error.message}
          </p>
        ) : null}
        {outcomeRunsError}
        <RunPicker
          runs={runs}
          current={null}
          selected={selectedRunId}
          onSelect={selectRun}
          error={runsQuery.error}
        />
        {outcomeRuns.length ? (
          <div className="vw-form">
            <label>
              Расчёт исходов
              <select
                value={selectedOutcomeRunOverride ?? ''}
                onChange={(event) => setSelectedOutcomeRunOverride(event.target.value)}
              >
                {outcomeOptions}
              </select>
            </label>
          </div>
        ) : null}
        <AnalysisPreflight corpusId={corpusId} runType="knowledge-flow" />
      </MethodEmpty>
    )

  /* A thought is a span of a message: the run stores where it stands, not its words */
  const wordsOf = (event: KnowledgeEvent | undefined) => {
    const message = event?.source_revision_id ? messages.get(event.source_revision_id) : undefined
    return message
      ? Array.from(message.text)
          .slice(event?.source_start_codepoint ?? 0, event?.source_end_codepoint ?? undefined)
          .join('')
      : null
  }
  const titleOf = (trace: KnowledgeTrace) =>
    excerptRu(
      wordsOf(originOf(trace)) ??
        `Мысль ${keyOf(trace).slice(0, 8)}, ${textsLoading ? 'загружаем текст…' : 'текст не загружен'}`,
      90,
    )

  const traces = data.traces
  const everyone = [
    ...new Set(
      traces.flatMap((trace) => [
        ...trace.events.flatMap((event) => (event.actor_id ? [event.actor_id] : [])),
        ...trace.opportunities_and_exposure.map((item) => item.participant_id),
      ]),
    ),
  ]
  const people = everyone.slice(0, PEOPLE_SHOWN)
  const usedCells = (Object.keys(CELLS) as Cell[]).filter((cell) =>
    traces.some((trace) => people.some((person) => cellOf(trace, person) === cell)),
  )
  const repeats = data.events.length
    ? data.events.filter((event) => event.event_type === 'REUSED').length
    : traces.flatMap((trace) => trace.events).filter((event) => event.event_type === 'REUSED').length
  const strata = (summary: (typeof data.uptake_summaries)[number], level: keyof typeof LEVELS) => {
    const row = summary.strata.find((item) => item.exposure_level === level)
    if (!row) return '—'
    return row.first_uptake ? `${intRu(row.denominator)}, повторили ${intRu(row.first_uptake)}` : intRu(row.denominator)
  }
  const traceOfSummary = (summary: (typeof data.uptake_summaries)[number]) =>
    traces.find((trace) => trace.events.some((event) => event.id === summary.introduced_event_id))
  const horizon = data.uptake_summaries[0]?.observation_horizon.censor_at
  const excluded = data.uptake_summaries.reduce(
    (total, item) => total + item.prior_uptake_excluded_actor_count,
    0,
  )
  const late = data.uptake_summaries.reduce(
    (total, item) => total + item.censoring.post_censor_reuse_excluded,
    0,
  )
  const alternatives = new Map<string, number>()
  for (const trace of traces)
    for (const kind of new Set(trace.alternatives.map((item) => String(item.kind ?? item.status))))
      alternatives.set(kind, (alternatives.get(kind) ?? 0) + 1)
  const bindings = data.consumption_manifest?.decision_incorporation_bindings ?? []
  const effectiveOutcomeRunId = selectedOutcomeRunOverride ?? data.dependencies.outcome_run_id ?? ''
  const transmitted = eventType === 'TRANSMITTED'
  const intoDecision = eventType === 'INCORPORATED_INTO_DECISION'
  const manifest = data.consumption_manifest

  return (
    <MethodPage
      label={LABEL}
      title="Потоки знаний"
      lead="Кто мог увидеть мысль и повторил ли её. Ответ на сообщение не доказывает, что мысль прочли и поняли."
    >
      <RunPicker
        runs={runs}
        current={data.run}
        selected={selectedRunId}
        onSelect={selectRun}
        error={runsQuery.error}
      />
      <MethodFigure
        title={
          <>
            {traces.length
              ? `${countRu(traces.length, 'мысль', 'мысли', 'мыслей')}, ${
                  repeats ? `повторений: ${intRu(repeats)}` : 'повторений не нашли'
                }`
              : 'Прослеживать пока нечего'}{' '}
            <MethodTip tip="knowledgeFlow" />
          </>
        }
        sub={
          traces.length
            ? 'Чем бледнее клетка, тем слабее основание думать, что человек видел мысль.'
            : 'Мысль попадает сюда, когда её точную формулировку удалось распознать или группу подтвердил человек.'
        }
        cap={
          traces.length
            ? '«Вероятно» и «возможно» — косвенные признаки присутствия, не отметки о прочтении. Мысль могла прийти и извне архива.'
            : undefined
        }
      >
        {traces.length ? (
          <>
            <ScrollArea className="ov-table-wrap" label="Кто мог увидеть каждую мысль">
              <table className="kf-grid">
                <thead>
                  <tr>
                    <th scope="col">Мысль</th>
                    {people.map((person) => (
                      <th key={person} scope="col">
                        {nameOf(person)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {tracePage.items.map((trace) => {
                    const origin = originOf(trace)
                    return (
                      <tr key={keyOf(trace)}>
                        <th scope="row">
                          <span className="mt-serif">{titleOf(trace)}</span>
                          <small>{origin ? dateRu(origin.event_at) : ''}</small>
                        </th>
                        {people.map((person) => {
                          const cell = cellOf(trace, person)
                          return (
                            <td key={person}>
                              <span className={`kf-cell ${cell}`}>
                                <span>{CELLS[cell].name}</span>
                              </span>
                            </td>
                          )
                        })}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </ScrollArea>
            <CollectionPagination label="мысли" pagination={tracePage} />
            <ul className="lab-key">
              {usedCells.map((cell) => (
                <li key={cell}>
                  <span className={`kf-cell kf-mark ${cell}`} aria-hidden="true" /> {CELLS[cell].key}
                </li>
              ))}
            </ul>
            {everyone.length > people.length ? (
              <p className="ov-note">
                Показаны {people.length} из {everyone.length} участников. Остальные есть ниже, в записях о
                каждой мысли.
              </p>
            ) : null}
          </>
        ) : null}
      </MethodFigure>

      {data.uptake_summaries.length ? (
        <MethodSection
          title={`Повторили ${countRu(repeats, 'раз', 'раза', 'раз')} из возможных`}
          sub="Сколько людей могли повторить мысль. Столбцы разной надёжности, поэтому не складываются."
        >
          <MethodTable
            head={['Мысль', 'Точно видели', 'Вероятно', 'Возможно', 'Неизвестно', 'Ещё раз']}
            numeric={[1, 2, 3, 4, 5]}
            minWidth={680}
            rows={uptakePage.items.map((summary) => {
              const trace = traceOfSummary(summary)
              return {
                key: summary.introduced_event_id,
                cells: [
                  <span className="mt-serif">
                    {trace ? titleOf(trace) : `Мысль ${summary.introduced_event_id.slice(0, 8)}`}
                  </span>,
                  strata(summary, 'OBSERVED'),
                  strata(summary, 'LIKELY'),
                  strata(summary, 'POTENTIAL'),
                  strata(summary, 'UNKNOWN'),
                  intRu(summary.strata.reduce((total, item) => total + item.repeat_uptake, 0)),
                ],
              }
            })}
          />
          <CollectionPagination label="повторы" pagination={uptakePage} />
          <p className="ov-note">
            Это описание снимка, а не мера влияния. Автор мысли не считается
            {excluded ? `, как и ${countRu(excluded, 'человек', 'человека', 'человек')}, повторившие её раньше` : ''}.
            {horizon ? ` Наблюдение заканчивается ${dateTimeRu(horizon)}.` : ''}
            {late ? ` Более поздних повторов: ${intRu(late)}, они не учтены.` : ''}
          </p>
        </MethodSection>
      ) : null}

      {traces.length ? (
        <MethodSection title="Что записано о каждой мысли" sub="События не образуют цепочку: одно не следует из другого.">
          <div className="oc-folds">
            {tracePage.items.map((trace) => (
              <Fold key={keyOf(trace)} title={titleOf(trace)}>
                <ol className="kf-events" aria-label="События мысли">
                  {trace.events.map((event) => (
                    <li key={event.id}>
                      <b>{EVENTS[event.event_type] ?? event.event_type}</b>
                      <span>
                        {[event.actor_id, event.source_participant_id, event.recipient_id]
                          .filter((id): id is string => Boolean(id))
                          .map(nameOf)
                          .join(' → ')}
                      </span>
                      <span className="ov-note">
                        {dateTimeRu(event.event_at)},{' '}
                        {(
                          REVIEW[event.review.state as keyof typeof REVIEW] ?? 'Не проверено'
                        ).toLowerCase()}
                        {event.event_type === 'REUSED' && event.exposure_level === 'UNKNOWN'
                          ? ', видел ли мысль раньше, неизвестно'
                          : ''}
                        {event.decision_outcome_object_id
                          ? `, решение ${event.decision_outcome_object_id.slice(0, 8)}`
                          : ''}
                        {event.availability && !event.availability.available_at
                          ? `. ${availabilityRu(event.availability)}`
                          : ''}
                      </span>
                      {event.source_message_id ? (
                        <button
                          type="button"
                          className="ov-link"
                          onClick={() => onOpenEvidence(event.source_message_id as string)}
                        >
                          Открыть реплику
                        </button>
                      ) : null}
                    </li>
                  ))}
                </ol>
                <h3>Кто мог её увидеть</h3>
                {trace.opportunities_and_exposure.length ? (
                  <ul className="mt-limits">
                    {trace.opportunities_and_exposure.map((item, index) => (
                      <li key={`${item.participant_id}-${item.basis}-${index}`}>
                        {nameOf(item.participant_id)}: {signRu(item)}.
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>Признаков нет.</p>
                )}
                {trace.gaps.length ? (
                  <p className="ov-note">Чего не хватает: {trace.gaps.map(reasonRu).join('; ')}.</p>
                ) : null}
              </Fold>
            ))}
          </div>
        </MethodSection>
      ) : null}

      {bindings.length ? (
        <MethodSection
          title={`Вошло в решения: ${intRu(bindings.length)}`}
          sub="Решение могли отменить позже. Здесь видно оба состояния."
        >
          <MethodTable
            head={['Решение', 'Когда мысль вошла', 'Сейчас', 'Кто повторил мысль до решения']}
            minWidth={640}
            rows={bindings.map((binding) => ({
              key: binding.knowledge_event_id,
              cells: [
                <code>{binding.outcome_object_id?.slice(0, 8) ?? 'неизвестно'}</code>,
                decisionRu(binding.decision_at_incorporation),
                decisionRu(binding.decision_current_state),
                binding.legacy_provenance_unknown
                  ? 'происхождение неизвестно'
                  : binding.supporting_uptake_event_id
                    ? `запись ${binding.supporting_uptake_event_id.slice(0, 8)}`
                    : 'нет',
              ],
            }))}
          />
        </MethodSection>
      ) : null}

      <div className="vw-two">
        <MethodSection title="Другие объяснения" rule={false}>
          {alternatives.size ? (
            <ul className="mt-limits">
              {[...alternatives].map(([kind, count]) => (
                <li key={kind}>
                  <b>{ALTERNATIVES[kind]?.[0] ?? kind}</b> {ALTERNATIVES[kind]?.[1]} Возможно для{' '}
                  {count === traces.length ? 'всех мыслей' : `${intRu(count)} из ${intRu(traces.length)}`}.
                </li>
              ))}
            </ul>
          ) : (
            <p>Другие объяснения не записаны.</p>
          )}
        </MethodSection>
        <MethodSection
          rule={false}
          title="Связать с исходами"
          sub="Чтобы увидеть, вошла ли мысль в решение, выберите расчёт исходов."
        >
          {outcomeRunsError}
          {outcomeRuns.length || data.dependencies.outcome_run_id ? (
            <>
              <div className="vw-form">
                <label>
                  Расчёт исходов
                  <select
                    value={effectiveOutcomeRunId}
                    onChange={(event) => setSelectedOutcomeRunOverride(event.target.value)}
                  >
                    {outcomeOptions}
                  </select>
                </label>
              </div>
              <div className="vw-acts">
                <button
                  type="button"
                  className="vw-btn"
                  disabled={createMutation.isPending}
                  onClick={() =>
                    createMutation.mutate({
                      corpusId,
                      outcomeRunId: effectiveOutcomeRunId,
                      pinReturnedRun: true,
                    })
                  }
                >
                  {createMutation.isPending ? 'Пересобираем…' : 'Пересобрать'}
                </button>
              </div>
              {createMutation.error ? (
                <p className="mt-error" role="alert">
                  Пересобрать не удалось: {createMutation.error.message}
                </p>
              ) : null}
            </>
          ) : (
            <p>Исходы ещё не собирали. Сделайте это на экране «Исходы».</p>
          )}
        </MethodSection>
      </div>

      <div className="oc-folds">
        <Fold title="Записать событие вручную">
          <p>
            Если вы точно знаете, что человек увидел, повторил или одобрил мысль, запишите это со ссылкой
            на реплику.
          </p>
          <div className="vw-form mt-form">
            <label>
              Событие
              <select
                value={eventType}
                onChange={(event) => {
                  const next = event.target.value as KnowledgeEvent['event_type']
                  setEventType(next)
                  setExposureLevel(next === 'EXPOSED' ? 'OBSERVED' : 'UNKNOWN')
                }}
              >
                {(data.event_types ?? (Object.keys(EVENTS) as KnowledgeEvent['event_type'][])).map(
                  (kind) => (
                    <option key={kind} value={kind}>
                      {EVENTS[kind] ?? kind}
                    </option>
                  ),
                )}
              </select>
            </label>
            {traces.length ? (
              <label>
                Подставить мысль
                <select
                  value=""
                  onChange={(event) => {
                    const trace = traces.find((item) => keyOf(item) === event.target.value)
                    const origin = trace ? originOf(trace) : undefined
                    if (!origin) return
                    setSubjectScope(origin.subject_scope)
                    setSubjectId(origin.subject_id)
                  }}
                >
                  <option value="">Выберите из списка</option>
                  {traces.map((trace) => (
                    <option key={keyOf(trace)} value={keyOf(trace)}>
                      {titleOf(trace)}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <label>
              Вид упоминания
              <select
                value={subjectScope}
                onChange={(event) =>
                  setSubjectScope(event.target.value as KnowledgeEvent['subject_scope'])
                }
              >
                <option value="PROPOSITION_MENTION">Утверждение</option>
                <option value="CONCEPT_MENTION">Понятие</option>
              </select>
            </label>
            <label>
              Идентификатор упоминания
              <input
                className="vw-in"
                value={subjectId}
                onChange={(event) => setSubjectId(event.target.value)}
              />
            </label>
            {transmitted ? (
              <>
                <label>
                  Кто передал
                  <input
                    className="vw-in"
                    list="kf-people"
                    value={sourceParticipantId}
                    onChange={(event) => setSourceParticipantId(event.target.value)}
                  />
                </label>
                <label>
                  Кому
                  <input
                    className="vw-in"
                    list="kf-people"
                    value={recipientId}
                    onChange={(event) => setRecipientId(event.target.value)}
                  />
                </label>
              </>
            ) : (
              <label>
                Участник
                <input
                  className="vw-in"
                  list="kf-people"
                  value={actorId}
                  placeholder={intoDecision || eventType === 'INTRODUCED' ? 'Можно не указывать' : undefined}
                  onChange={(event) => setActorId(event.target.value)}
                />
              </label>
            )}
            <label>
              Видел ли мысль раньше
              <select
                value={exposureLevel}
                onChange={(event) => setExposureLevel(event.target.value as keyof typeof LEVELS)}
              >
                {Object.entries(LEVELS).map(([code, name]) => (
                  <option key={code} value={code}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Когда
              <input
                className="vw-in"
                type="datetime-local"
                value={eventAt}
                onChange={(event) => setEventAt(event.target.value)}
              />
            </label>
            <label>
              Идентификатор версии реплики
              <input
                className="vw-in"
                value={sourceRevisionId}
                placeholder={intoDecision ? undefined : 'Можно не указывать'}
                onChange={(event) => setSourceRevisionId(event.target.value)}
              />
            </label>
            <label>
              Начало фрагмента
              <input
                className="vw-in"
                type="number"
                min={0}
                value={startCodepoint}
                onChange={(event) => setStartCodepoint(event.target.value)}
              />
            </label>
            <label>
              Конец фрагмента
              <input
                className="vw-in"
                type="number"
                min={1}
                value={endCodepoint}
                onChange={(event) => setEndCodepoint(event.target.value)}
              />
            </label>
            {intoDecision ? (
              <label>
                Идентификатор решения
                <input
                  className="vw-in"
                  value={decisionObjectId}
                  onChange={(event) => setDecisionObjectId(event.target.value)}
                />
              </label>
            ) : null}
            <label>
              Проверяющий
              <input
                className="vw-in"
                value={reviewer}
                placeholder="Имя"
                onChange={(event) => setReviewer(event.target.value)}
              />
            </label>
            <label>
              Статус
              <select
                value={reviewState}
                onChange={(event) => setReviewState(event.target.value as keyof typeof REVIEW)}
              >
                {Object.entries(REVIEW).map(([code, name]) => (
                  <option key={code} value={code}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Обоснование
              <textarea
                className="vw-in"
                value={evidenceNote}
                onChange={(event) => setEvidenceNote(event.target.value)}
              />
            </label>
          </div>
          <datalist id="kf-people">
            {everyone.map((id) => (
              <option key={id} value={id}>
                {nameOf(id)}
              </option>
            ))}
          </datalist>
          {intoDecision ? (
            <p className="ov-note">
              Нужны решение, которое приняли и не отменили, и более ранний повтор этой мысли.
            </p>
          ) : null}
          <div className="vw-acts">
            <button
              type="button"
              className="vw-btn primary"
              disabled={eventMutation.isPending || !subjectId.trim() || !reviewer.trim()}
              onClick={() =>
                eventMutation.mutate({
                  corpusId,
                  runId: data.run.id,
                  selectedRunKey: selectedRunId,
                  pinnedOutcomeRunId: data.dependencies.outcome_run_id,
                  eventType,
                  subjectScope,
                  subjectId,
                  reviewer,
                  reviewState,
                  exposureLevel,
                  actorId,
                  sourceParticipantId,
                  recipientId,
                  eventAtText: eventAt,
                  sourceRevisionId,
                  startText: startCodepoint,
                  endText: endCodepoint,
                  decisionObjectId,
                  evidenceNote,
                })
              }
            >
              {eventMutation.isPending ? 'Сохраняем…' : 'Сохранить событие'}
            </button>
            {subjectId.trim() && reviewer.trim() ? null : (
              <span className="ov-note">Нужны мысль и имя проверяющего.</span>
            )}
          </div>
          {eventMutation.error ? (
            <p className="mt-error" role="alert">
              Событие не сохранено: {eventMutation.error.message}
            </p>
          ) : null}
        </Fold>
      </div>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.run.completed_at}
        limits={[
          'Отметка о получении не означает одобрения.',
          'Порядок во времени не доказывает, что мысль передали.',
          'Первое появление в архиве не значит, что мысль родилась здесь.',
          hindsightRu(data.temporal_scope),
        ]}
        tech={[
          ['Метод', data.analysis_version],
          ['Идентичность', data.dependencies.semantic_identity_state_hash.slice(0, 12)],
          ['Возможности ответить', data.dependencies.opportunity_set_hash.slice(0, 12)],
          ['Исходы', data.dependencies.outcome_run_id?.slice(0, 12) ?? 'не связаны'],
          [
            'Данные на момент события',
            `${data.temporal_scope?.availability_status ?? 'UNKNOWN'}${data.temporal_scope?.retrospective_future_bracket_proxies_present ? ', есть признаки из будущего' : ''}`,
          ],
          ['Кто учтён', data.uptake_summaries[0]?.population_definition ?? '—'],
          [
            'Состояние',
            manifest
              ? `${manifest.content_hash.slice(0, 12)}, ${countRu(manifest.event_count, 'событие', 'события', 'событий')}`
              : '—',
          ],
        ]}
      />
    </MethodPage>
  )
}
