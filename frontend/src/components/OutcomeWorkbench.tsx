import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  appendEpisodeGoal,
  appendOutcomeEvent,
  createOutcomeObject,
  createOutcomeRun,
  fetchOutcomeRuns,
  fetchOutcomes,
} from '../api/client'
import type { OutcomeEvent, OutcomeObject } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { usePagedItems } from './pagedCollection'
import { RunPicker, SourceQuote } from './ui/DomainKit'
import { countRu, dateTimeRu, intRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
  MethodError,
  MethodFigure,
  MethodLoading,
  MethodPage,
  MethodTrust,
  RunButton,
} from './ui/MethodFrame'
import { availabilityRu, hindsightRu, OUTCOME_KINDS, outcomeStateRu } from './ui/methodLabels'
import { revealCard } from './ui/revealCard'

const LABEL = 'Исходы'
const SQUARES_SHOWN = 120

const GOALS: Record<string, string> = {
  brainstorming: 'Придумать варианты',
  decision: 'Принять решение',
  learning: 'Разобраться',
  negotiation: 'Договориться',
  planning: 'Спланировать',
  social_bonding: 'Пообщаться',
  support: 'Поддержать',
  technical_debugging: 'Найти ошибку',
}
const REVIEW: Record<string, string> = {
  PROVISIONAL: 'не проверено',
  CONFIRMED: 'подтверждено',
  DISPUTED: 'спорно',
  REJECTED: 'отклонено',
  ABSTAIN: 'воздержались',
}
const goalRu = (code: string) => GOALS[code] ?? code
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

function localTimeToIso(value: string) {
  if (!value) return undefined
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString()
}

/** What is known about one outcome, in a few words. */
function stateOf(item: OutcomeObject): string {
  const seen = item.reviewed_outcome_observation
  if (seen.state === 'CONFLICTED')
    return `записи спорят: ${(seen.tied_latest_confirmed_statuses ?? []).map(outcomeStateRu).join(' или ')}`
  return item.accepted_status
    ? `${outcomeStateRu(item.accepted_status)}, подтверждено`
    : `${outcomeStateRu(item.candidate_status)}, не проверено`
}

const evidenceText = (item: Record<string, unknown>) =>
  typeof item.text === 'string' ? item.text : String(item.kind ?? item.object_type ?? 'без описания')

function Entry({
  event,
  onOpenEvidence,
}: {
  event: OutcomeEvent
  onOpenEvidence: (messageId: string) => void
}) {
  const byRule = event.review.state === 'PROVISIONAL'
  return (
    <li>
      <span className={`oc-n${event.review.state === 'CONFIRMED' ? ' done' : ''}`}>{event.sequence}</span>
      <div>
        <b>{capital(outcomeStateRu(event.status))}</b>
        <span className="ov-note">
          {' '}
          {REVIEW[event.review.state ?? ''] ?? event.review.state ?? 'проверка неизвестна'}
        </span>
        <p className="ov-note">
          {dateTimeRu(event.occurred_at)}.{' '}
          {byRule ? 'Найдено правилом.' : `Записал человек${event.review.reviewer ? `: ${event.review.reviewer}` : ''}.`}{' '}
          Добавлено {dateTimeRu(event.observed_at)}.
          {event.availability && !event.availability.available_at
            ? ` ${availabilityRu(event.availability)}.`
            : ''}
        </p>
        {event.evidence.length && !byRule ? (
          <p>Основание: {event.evidence.map(evidenceText).join('; ')}</p>
        ) : null}
        {event.alternatives.length ? (
          <p>
            Другие варианты:{' '}
            {event.alternatives
              .map((item) =>
                typeof item.status === 'string' ? outcomeStateRu(item.status) : evidenceText(item),
              )
              .join(', ')}
          </p>
        ) : null}
        {event.source_message_id && !byRule ? (
          <button
            type="button"
            className="ov-link"
            onClick={() => onOpenEvidence(event.source_message_id as string)}
          >
            Открыть реплику
          </button>
        ) : null}
      </div>
    </li>
  )
}

export function OutcomeWorkbench(props: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  return <OutcomeWorkbenchInner key={props.corpusId} {...props} />
}

function OutcomeWorkbenchInner({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  const queryClient = useQueryClient()
  const mountedRef = useRef(true)
  const cardRef = useRef<HTMLElement>(null)
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  const [selectedRunId, setSelectedRunId] = useState('')
  const [selectedObjectState, setSelectedObjectState] = useState<{
    runId: string
    objectId: string
  }>({ runId: '', objectId: '' })
  const selectedObjectId =
    selectedObjectState.runId === selectedRunId ? selectedObjectState.objectId : ''
  const [reviewer, setReviewer] = useState('')
  const [eventStatus, setEventStatus] = useState('')
  const [eventTime, setEventTime] = useState('')
  const [eventEvidence, setEventEvidence] = useState('')
  const [goal, setGoal] = useState('planning')
  const [goalAction, setGoalAction] = useState<'ADD' | 'END'>('ADD')
  const [manualObjectType, setManualObjectType] = useState<OutcomeObject['object_type']>('DECISION')
  const [manualReviewer, setManualReviewer] = useState('')
  const [manualRevisionId, setManualRevisionId] = useState('')
  const [manualStart, setManualStart] = useState('0')
  const [manualEnd, setManualEnd] = useState('10')
  const [manualInitialStatus, setManualInitialStatus] = useState('reached')
  const [manualPropositionId, setManualPropositionId] = useState('')
  const [manualEvidence, setManualEvidence] = useState('')

  const runsQuery = useQuery({
    queryKey: ['outcome-runs', corpusId],
    queryFn: ({ signal }) => fetchOutcomeRuns(corpusId, signal),
    retry: false,
  })
  const outcomeQuery = useQuery({
    queryKey: ['outcomes', corpusId, selectedRunId],
    queryFn: () => fetchOutcomes(corpusId, selectedRunId || undefined),
    retry: false,
  })
  const buildMutation = useMutation({
    mutationFn: (vars: { corpusId: string }) => createOutcomeRun(vars.corpusId),
    onSuccess: async (data, vars) => {
      queryClient.setQueryData(['outcomes', vars.corpusId, ''], data)
      if (mountedRef.current) {
        setSelectedRunId('')
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['outcome-runs', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['knowledge-flow', vars.corpusId] }),
      ])
    },
  })

  const artifact = outcomeQuery.data
  const selectedObject = useMemo(
    () => artifact?.objects.find((item) => item.id === selectedObjectId) ?? artifact?.objects[0],
    [artifact?.objects, selectedObjectId],
  )
  const allowedStatuses = selectedObject
    ? artifact?.outcome_vocabulary[selectedObject.object_type] ?? []
    : []
  const effectiveStatus = allowedStatuses.includes(eventStatus)
    ? eventStatus
    : allowedStatuses[0] ?? ''
  const selectedEpisodeGoals = useMemo(
    () => artifact?.episode_goals.filter((item) => item.episode_id === selectedObject?.episode_id) ?? [],
    [artifact?.episode_goals, selectedObject?.episode_id],
  )
  const objectPage = usePagedItems(artifact?.objects ?? [], 10)
  const eventPage = usePagedItems(selectedObject?.events ?? [])
  const episodeGoalPage = usePagedItems(selectedEpisodeGoals)

  const eventMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      outcomeObject: OutcomeObject
      status: string
      reviewerName: string
      eventTimeText: string
      eventEvidenceText: string
    }) => {
      if (!vars.status) throw new Error('Выберите исход и состояние')
      const occurredAt = localTimeToIso(vars.eventTimeText)
      const confirmingCandidate = vars.status === vars.outcomeObject.candidate_status
      if (!confirmingCandidate && !occurredAt) {
        throw new Error('Для смены состояния укажите, когда это произошло')
      }
      if (!confirmingCandidate && vars.eventEvidenceText.trim() === '') {
        throw new Error('Для смены состояния укажите, на что вы опираетесь')
      }
      await appendOutcomeEvent(vars.outcomeObject.id, {
        status: vars.status,
        reviewer: vars.reviewerName.trim(),
        ...(vars.eventEvidenceText.trim()
          ? { evidence: [{ kind: 'human_review_note', text: vars.eventEvidenceText.trim() }] }
          : {}),
        ...(occurredAt
          ? { occurred_at: occurredAt }
          : { source_revision_id: vars.outcomeObject.source.revision_id }),
      })
      return vars
    },
    onSuccess: async (vars) => {
      if (mountedRef.current) {
        setEventTime('')
        setEventEvidence('')
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['outcomes', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['knowledge-flow', vars.corpusId] }),
      ])
    },
  })

  const goalMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      episodeId: string
      goalValue: string
      action: 'ADD' | 'END'
      reviewerName: string
    }) => {
      await appendEpisodeGoal(vars.episodeId, {
        goal: vars.goalValue,
        action: vars.action,
        basis: 'HUMAN_DECLARED',
        reviewer: vars.reviewerName.trim(),
      })
      return vars
    },
    onSuccess: async (vars) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['outcomes', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['knowledge-flow', vars.corpusId] }),
      ])
    },
  })

  const createObjectMutation = useMutation({
    mutationFn: async (vars: {
      corpusId: string
      runId: string
      selectedRunKey: string
      objectType: OutcomeObject['object_type']
      initialStatus: string
      revisionId: string
      startText: string
      endText: string
      reviewerName: string
      propositionId: string
      evidenceText: string
    }) => {
      const startTrim = vars.startText.trim()
      const endTrim = vars.endText.trim()
      if (!vars.revisionId.trim()) throw new Error('Укажите версию реплики')
      if (!vars.reviewerName.trim()) throw new Error('Укажите, кто записывает')
      if (vars.objectType !== 'QUESTION' && !vars.propositionId.trim()) {
        throw new Error('Для всего, кроме вопроса, укажите идентификатор утверждения')
      }
      if (!/^\d+$/.test(startTrim) || !/^\d+$/.test(endTrim)) {
        throw new Error('Конец фрагмента должен быть больше начала, начало не меньше нуля')
      }
      const start = Number.parseInt(startTrim, 10)
      const end = Number.parseInt(endTrim, 10)
      if (start < 0 || end <= start) {
        throw new Error('Конец фрагмента должен быть больше начала, начало не меньше нуля')
      }
      const data = await createOutcomeObject(vars.corpusId, {
        run_id: vars.runId,
        object_type: vars.objectType,
        source_revision_id: vars.revisionId.trim(),
        start_codepoint: start,
        end_codepoint: end,
        initial_status: vars.initialStatus,
        reviewer: vars.reviewerName.trim(),
        ...(vars.propositionId.trim() ? { proposition_id: vars.propositionId.trim() } : {}),
        ...(vars.evidenceText.trim()
          ? { evidence: [{ kind: 'human_review_note', text: vars.evidenceText.trim() }] }
          : {}),
      })
      return { data, vars }
    },
    onSuccess: async ({ data, vars }) => {
      queryClient.setQueryData(['outcomes', vars.corpusId, vars.selectedRunKey], data)
      if (mountedRef.current) {
        setManualRevisionId('')
        setManualPropositionId('')
        setManualEvidence('')
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['outcomes', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['knowledge-flow', vars.corpusId] }),
      ])
    },
  })

  const runs = runsQuery.data ?? []
  const selectRun = (id: string) => {
    setSelectedRunId(id)
    setSelectedObjectState({ runId: id, objectId: '' })
    createObjectMutation.reset()
  }

  if (outcomeQuery.isLoading) return <MethodLoading label={LABEL}>Загружаем исходы…</MethodLoading>
  if (outcomeQuery.error || !artifact)
    return (
      <MethodEmpty
        label={LABEL}
        title={selectedRunId ? 'Этот расчёт недоступен' : 'Исходы ещё не собирали'}
        text="Найдёт вопросы, предложения и споры. Закрыть их сможет только человек, со ссылкой на реплику."
        kind="outcomes"
        caption="Каждая строка — путь одного вопроса, предложения или решения."
        action={
          <RunButton
            primary
            pending={buildMutation.isPending}
            onRun={() => buildMutation.mutate({ corpusId })}
          >
            Найти кандидатов
          </RunButton>
        }
      >
        <MethodError error={buildMutation.error} />
        {outcomeQuery.error &&
        (selectedRunId || !/not found|has not been built/i.test(String(outcomeQuery.error))) ? (
          <p className="mt-error" role="alert">
            {outcomeQuery.error.message}
          </p>
        ) : null}
        <RunPicker
          runs={runs}
          current={null}
          selected={selectedRunId}
          onSelect={selectRun}
          error={runsQuery.error}
        />
        <AnalysisPreflight corpusId={corpusId} runType="outcome-events" />
      </MethodEmpty>
    )

  const objects = artifact.objects
  const confirmed = objects.filter((item) => item.accepted_status).length
  const squares = Math.min(objects.length, SQUARES_SHOWN)
  const filled = objects.length ? Math.round((confirmed / objects.length) * squares) : 0
  const nameOf = (id: string) =>
    artifact.participants.find((item) => item.id === id)?.display_name
  const author = selectedObject?.participants.find((item) => item.role === 'AUTHOR')
  const observation = selectedObject?.reviewed_outcome_observation
  const isChange = Boolean(selectedObject) && effectiveStatus !== selectedObject?.candidate_status
  const activeGoals = (selectedObject && artifact.active_episode_goals[selectedObject.episode_id]) || {
    human_declared: [],
    provisionally_inferred: [],
  }
  const goalCount = activeGoals.human_declared.length + activeGoals.provisionally_inferred.length
  const manualStates = artifact.outcome_vocabulary[manualObjectType] ?? []
  const manualState = manualStates.includes(manualInitialStatus)
    ? manualInitialStatus
    : (manualStates[0] ?? 'reached')
  const recorder = manualReviewer.trim() || reviewer.trim()
  const manifest = artifact.consumption_manifest

  return (
    <MethodPage
      label={LABEL}
      title="Исходы"
      lead="Чем закончились вопросы, предложения и споры. Закрыть их может только человек, со ссылкой на реплику."
    >
      <RunPicker
        runs={runs}
        current={artifact.run}
        selected={selectedRunId}
        onSelect={selectRun}
        error={runsQuery.error}
      />
      <MethodFigure
        title={
          <>
            {objects.length
              ? `${countRu(objects.length, 'кандидат', 'кандидата', 'кандидатов')}, ${
                  confirmed ? `подтверждено ${intRu(confirmed)}` : 'ни одного подтверждённого исхода'
                }`
              : 'Правила не нашли ни одного кандидата'}{' '}
            <MethodTip tip="outcomes" />
          </>
        }
      >
        <div className="vw-two">
          <div>
            <div className="lab-units" aria-hidden="true">
              {Array.from({ length: squares }, (_, index) => (
                <i key={index} className={index < filled ? 'accent' : 'empty'} />
              ))}
            </div>
            <p className="ov-note oc-key">
              Контур — найдено правилами. Заливка — подтвердил человек.
              {objects.length > squares ? ` Один квадрат — примерно ${intRu(objects.length / squares)}.` : ''}
            </p>
          </div>
          <ul className="oc-not">
            {(
              [
                ['Ответили', 'решено'],
                ['Замолчали', 'согласились'],
                ['Сменили тему', 'закрыли вопрос'],
              ] as const
            ).map(([left, right]) => (
              <li key={left}>
                <b>{left}</b>
                <svg width="34" height="22" viewBox="0 0 34 22" role="img" aria-label="не значит">
                  <path
                    d="M4 7h26M4 15h26M24 1 10 21"
                    stroke="currentColor"
                    strokeWidth="2.5"
                    strokeLinecap="round"
                  />
                </svg>
                <span>{right}</span>
              </li>
            ))}
          </ul>
        </div>
      </MethodFigure>

      {selectedObject && observation ? (
        <div className="vw-two id-two">
          <section className="ov-sec" aria-label="Кандидаты">
            <h2>Кандидаты</h2>
            <div className="vw-picks">
              {objectPage.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-current={item.id === selectedObject.id}
                  onClick={() => {
                    setSelectedObjectState({ runId: selectedRunId, objectId: item.id })
                    setEventStatus('')
                    setEventTime('')
                    eventMutation.reset()
                    revealCard(cardRef.current)
                  }}
                >
                  <span className="vw-pick-text oc-pick">
                    <b>{OUTCOME_KINDS[item.object_type] ?? item.object_type}</b>
                    <span>{item.source.exact_text}</span>
                    <small>{stateOf(item)}</small>
                  </span>
                </button>
              ))}
            </div>
            <CollectionPagination label="кандидаты" pagination={objectPage} />
          </section>

          <section className="hx-fig" aria-label="Выбранный исход" ref={cardRef}>
            <div className="vw-chips">
              <span className="vw-chip acc">
                {OUTCOME_KINDS[selectedObject.object_type] ?? selectedObject.object_type}
              </span>
              <span className={`vw-chip${selectedObject.accepted_status ? ' ok' : ' dash'}`}>
                {capital(stateOf(selectedObject))}
              </span>
            </div>
            <SourceQuote
              name={author ? nameOf(author.participant_id) : undefined}
              at={selectedObject.events.find((event) => event.source_message_id)?.occurred_at}
              text={selectedObject.source.exact_text}
              messageId={selectedObject.source.message_id}
              onOpenEvidence={onOpenEvidence}
            />
            {observation.state === 'CONFLICTED' ? (
              <p role="status">
                <span className="vw-chip warn">Записи спорят</span> На одно и то же время
                подтверждены разные состояния:{' '}
                {(observation.tied_latest_confirmed_statuses ?? []).map(outcomeStateRu).join(' и ')}.
                Чтобы снять спор, добавьте более позднюю запись.
              </p>
            ) : null}
            {selectedObject.availability && !selectedObject.availability.available_at ? (
              <p className="ov-note">{availabilityRu(selectedObject.availability)}.</p>
            ) : null}
            <h3>Записи только добавляются</h3>
            <ol className="oc-log" aria-label="История исхода">
              {eventPage.items.map((event) => (
                <Entry key={event.id} event={event} onOpenEvidence={onOpenEvidence} />
              ))}
              <li>
                <span className="oc-n add" aria-hidden="true">
                  +
                </span>
                <section className="oc-add" aria-label="Проверка человеком">
                  <b>Добавить проверенное состояние</b>
                  <div className="vw-form mt-form">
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
                      Состояние
                      <select
                        value={effectiveStatus}
                        onChange={(event) => setEventStatus(event.target.value)}
                      >
                        {allowedStatuses.map((status) => (
                          <option key={status} value={status}>
                            {capital(outcomeStateRu(status))}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Когда это произошло
                      <input
                        className="vw-in"
                        type="datetime-local"
                        value={eventTime}
                        onChange={(event) => setEventTime(event.target.value)}
                      />
                    </label>
                    <label>
                      На что опираетесь
                      <input
                        className="vw-in"
                        value={eventEvidence}
                        placeholder="Реплика и пояснение"
                        onChange={(event) => setEventEvidence(event.target.value)}
                      />
                    </label>
                  </div>
                  <div className="vw-acts">
                    <button
                      type="button"
                      className="vw-btn primary"
                      disabled={eventMutation.isPending || reviewer.trim() === ''}
                      onClick={() =>
                        eventMutation.mutate({
                          corpusId,
                          outcomeObject: selectedObject,
                          status: effectiveStatus,
                          reviewerName: reviewer,
                          eventTimeText: eventTime,
                          eventEvidenceText: eventEvidence,
                        })
                      }
                    >
                      {eventMutation.isPending ? 'Сохраняем…' : 'Добавить запись'}
                    </button>
                  </div>
                  <p className="ov-note">
                    {reviewer.trim() ? null : 'Укажите имя проверяющего. '}
                    {isChange
                      ? 'Для смены состояния нужны время и основание.'
                      : 'Вы подтверждаете то, что нашло правило: время и основание можно не указывать.'}
                  </p>
                  {eventMutation.error ? (
                    <p className="mt-error" role="alert">
                      Запись не добавлена: {eventMutation.error.message}
                    </p>
                  ) : null}
                </section>
              </li>
            </ol>
            <CollectionPagination label="записи исхода" pagination={eventPage} />
          </section>
        </div>
      ) : null}

      <div className="oc-folds">
        {selectedObject ? (
          <Fold title={`Цели этой части разговора: ${goalCount || 'не объявлены'}`}>
            <p>
              Объявил человек: {activeGoals.human_declared.map(goalRu).join(', ') || 'нет'}. Предположила
              программа: {activeGoals.provisionally_inferred.map(goalRu).join(', ') || 'нет'}.
            </p>
            <div className="vw-form mt-form">
              <label>
                Цель
                <select value={goal} onChange={(event) => setGoal(event.target.value)}>
                  {artifact.episode_goal_vocabulary.map((value) => (
                    <option key={value} value={value}>
                      {goalRu(value)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Изменение
                <select
                  value={goalAction}
                  onChange={(event) => setGoalAction(event.target.value as 'ADD' | 'END')}
                >
                  <option value="ADD">Добавить</option>
                  <option value="END">Снять</option>
                </select>
              </label>
              <label>
                Кто объявляет цель
                <input
                  className="vw-in"
                  value={reviewer}
                  placeholder="Имя"
                  onChange={(event) => setReviewer(event.target.value)}
                />
              </label>
            </div>
            <div className="vw-acts">
              <button
                type="button"
                className="vw-btn"
                disabled={goalMutation.isPending || reviewer.trim() === ''}
                onClick={() =>
                  goalMutation.mutate({
                    corpusId,
                    episodeId: selectedObject.episode_id,
                    goalValue: goal,
                    action: goalAction,
                    reviewerName: reviewer,
                  })
                }
              >
                {goalMutation.isPending ? 'Сохраняем…' : 'Записать цель'}
              </button>
              {reviewer.trim() ? null : <span className="ov-note">Укажите имя.</span>}
            </div>
            {goalMutation.error ? (
              <p className="mt-error" role="alert">
                Цель не записана: {goalMutation.error.message}
              </p>
            ) : null}
            {episodeGoalPage.total ? (
              <ol className="oc-log" aria-label="История целей">
                {episodeGoalPage.items.map((item) => (
                  <li key={item.id}>
                    <span className={`oc-n${item.basis === 'HUMAN_DECLARED' ? ' done' : ''}`}>
                      {item.sequence}
                    </span>
                    <div>
                      <b>
                        {item.action === 'END' ? 'Снята' : 'Добавлена'}: {goalRu(item.goal).toLowerCase()}
                      </b>
                      <p className="ov-note">
                        {dateTimeRu(item.occurred_at)}.{' '}
                        {item.basis === 'HUMAN_DECLARED' ? 'Объявил человек.' : 'Предположила программа.'}
                        {item.availability ? ` ${availabilityRu(item.availability)}.` : ''}
                      </p>
                    </div>
                  </li>
                ))}
              </ol>
            ) : null}
            <CollectionPagination label="цели" pagination={episodeGoalPage} />
          </Fold>
        ) : null}

        <Fold title="Записать исход вручную">
          <p>Если правило пропустило решение или вопрос, укажите реплику, где он прозвучал.</p>
          {selectedObject ? (
            <button
              type="button"
              className="ov-link"
              onClick={() => {
                const { proposition_id: propositionId } = selectedObject.endpoint
                setManualRevisionId(selectedObject.source.revision_id)
                setManualStart(String(selectedObject.source.start_codepoint))
                setManualEnd(String(selectedObject.source.end_codepoint))
                setManualPropositionId(typeof propositionId === 'string' ? propositionId : '')
              }}
            >
              Взять реплику выбранного кандидата
            </button>
          ) : null}
          <div className="vw-form mt-form">
            <label>
              Что это
              <select
                value={manualObjectType}
                onChange={(event) => {
                  const next = event.target.value as OutcomeObject['object_type']
                  setManualObjectType(next)
                  setManualInitialStatus(artifact.outcome_vocabulary[next]?.[0] ?? '')
                }}
              >
                {Object.keys(artifact.outcome_vocabulary).map((kind) => (
                  <option key={kind} value={kind}>
                    {OUTCOME_KINDS[kind] ?? kind}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Начальное состояние
              <select value={manualState} onChange={(event) => setManualInitialStatus(event.target.value)}>
                {manualStates.map((status) => (
                  <option key={status} value={status}>
                    {capital(outcomeStateRu(status))}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Кто записывает
              <input
                className="vw-in"
                value={manualReviewer}
                placeholder={reviewer || 'Имя'}
                onChange={(event) => setManualReviewer(event.target.value)}
              />
            </label>
            <label>
              Идентификатор версии реплики
              <input
                className="vw-in"
                value={manualRevisionId}
                onChange={(event) => setManualRevisionId(event.target.value)}
              />
            </label>
            <label>
              Начало фрагмента
              <input
                className="vw-in"
                type="number"
                min={0}
                value={manualStart}
                onChange={(event) => setManualStart(event.target.value)}
              />
            </label>
            <label>
              Конец фрагмента
              <input
                className="vw-in"
                type="number"
                min={1}
                value={manualEnd}
                onChange={(event) => setManualEnd(event.target.value)}
              />
            </label>
            <label>
              Идентификатор утверждения{manualObjectType === 'QUESTION' ? ' (можно не указывать)' : ''}
              <input
                className="vw-in"
                value={manualPropositionId}
                onChange={(event) => setManualPropositionId(event.target.value)}
              />
            </label>
            <label>
              Обоснование
              <textarea
                className="vw-in"
                value={manualEvidence}
                onChange={(event) => setManualEvidence(event.target.value)}
              />
            </label>
          </div>
          <div className="vw-acts">
            <button
              type="button"
              className="vw-btn primary"
              disabled={createObjectMutation.isPending || !recorder || !manualRevisionId.trim()}
              onClick={() =>
                createObjectMutation.mutate({
                  corpusId,
                  runId: artifact.run.id,
                  selectedRunKey: selectedRunId,
                  objectType: manualObjectType,
                  initialStatus: manualState,
                  revisionId: manualRevisionId,
                  startText: manualStart,
                  endText: manualEnd,
                  reviewerName: recorder,
                  propositionId: manualPropositionId,
                  evidenceText: manualEvidence,
                })
              }
            >
              {createObjectMutation.isPending ? 'Создаём…' : 'Создать запись'}
            </button>
            {recorder && manualRevisionId.trim() ? null : (
              <span className="ov-note">Нужны имя и версия реплики.</span>
            )}
          </div>
          {createObjectMutation.error ? (
            <p className="mt-error" role="alert">
              Запись не создана: {createObjectMutation.error.message}
            </p>
          ) : null}
        </Fold>
      </div>

      <MethodTrust
        value={artifact}
        report={artifact.validity_report}
        completedAt={artifact.run.completed_at}
        limits={[
          'Правила находят только кандидатов.',
          'Исходы не проверены независимо.',
          hindsightRu(artifact.temporal_scope),
          'Если записи сделаны на одно и то же время, порядок считается спорным.',
        ]}
        tech={[
          ['Метод', artifact.analysis_version],
          ['Сегментация', artifact.dependencies.segmentation_run_id.slice(0, 8)],
          ['Идентичность', artifact.dependencies.semantic_identity_state_hash.slice(0, 12)],
          ['Порядок записей', artifact.state_ordering_policy ?? '—'],
          ['Данные на момент события', artifact.temporal_scope?.availability_status ?? 'UNKNOWN'],
          [
            'Состояние',
            manifest
              ? `${manifest.content_hash.slice(0, 12)}, ${countRu(manifest.event_count, 'запись', 'записи', 'записей')}, ${countRu(manifest.episode_goal_count, 'цель', 'цели', 'целей')}`
              : '—',
          ],
        ]}
      />
    </MethodPage>
  )
}
