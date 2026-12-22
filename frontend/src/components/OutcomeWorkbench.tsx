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
import type { OutcomeObject } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { CollectionPagination } from './CollectionPagination'
import { usePagedItems } from './pagedCollection'
import { MethodTip } from './MethodTip'
import { SourceEvidenceButton } from './SourceEvidenceButton'

function formatTime(value: string) {
  return new Date(value).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' })
}

function endpointLabel(item: OutcomeObject) {
  const endpoint = item.endpoint
  const text = endpoint.text
  if (typeof text === 'string' && text) return text
  const kind = endpoint.kind
  return typeof kind === 'string' ? kind : item.source.exact_text
}

function localTimeToIso(value: string) {
  if (!value) return undefined
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString()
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
  const [goalBasis, setGoalBasis] = useState<'HUMAN_DECLARED' | 'PROVISIONALLY_INFERRED'>(
    'HUMAN_DECLARED',
  )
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
  const objectPage = usePagedItems(artifact?.objects ?? [])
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
      if (!vars.status) throw new Error('Select an outcome and status')
      const occurredAt = localTimeToIso(vars.eventTimeText)
      const confirmingCandidate = vars.status === vars.outcomeObject.candidate_status
      if (!confirmingCandidate && !occurredAt) {
        throw new Error('A transition needs an explicitly entered event time')
      }
      if (!confirmingCandidate && vars.eventEvidenceText.trim() === '') {
        throw new Error('A transition needs explicit review evidence')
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
      basis: 'HUMAN_DECLARED' | 'PROVISIONALLY_INFERRED'
      reviewerName: string
    }) => {
      if (vars.basis === 'PROVISIONALLY_INFERRED') {
        throw new Error('Provisional inferred goals require producer evidence and are API-only')
      }
      await appendEpisodeGoal(vars.episodeId, {
        goal: vars.goalValue,
        action: vars.action,
        basis: vars.basis,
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
      if (!vars.revisionId.trim()) throw new Error('Укажите source_revision_id')
      if (!vars.reviewerName.trim()) throw new Error('Укажите имя ревьюера')
      if (vars.objectType !== 'QUESTION' && !vars.propositionId.trim()) {
        throw new Error('Для не-QUESTION объекта исхода требуется proposition_id')
      }
      if (!/^\d+$/.test(startTrim) || !/^\d+$/.test(endTrim)) {
        throw new Error('Укажите корректный диапазон кодовых точек (end > start >= 0)')
      }
      const start = Number.parseInt(startTrim, 10)
      const end = Number.parseInt(endTrim, 10)
      if (start < 0 || end <= start) {
        throw new Error('Укажите корректный диапазон кодовых точек (end > start >= 0)')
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

  const availableRuns = runsQuery.data ?? []

  if (outcomeQuery.isLoading) {
    return <main className="outcome-workbench"><p>Загружаем outcome history…</p></main>
  }

  if (outcomeQuery.error || !artifact) {
    const showEmptyRunSelector = availableRuns.length > 0 || Boolean(selectedRunId)
    const missingSelectedInList = Boolean(
      selectedRunId && !availableRuns.some((item) => item.id === selectedRunId),
    )
    return (
      <main className="outcome-workbench outcome-empty hx-method-page">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Исходы и цели эпизодов</h1>
            <p>
              {selectedRunId
                ? 'Выбранный исторический запуск недоступен.'
                : 'Запуска ещё нет. Детерминированные правила создают только кандидатов; terminal outcome state появляется только после явного review evidence.'}
            </p>
            <button
              className="primary-btn"
              disabled={buildMutation.isPending}
              onClick={() => buildMutation.mutate({ corpusId })}
              type="button"
            >
              {buildMutation.isPending ? 'Строим…' : 'Построить outcome candidates'}
            </button>
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="outcomes" />
            <figcaption>Каждая строка — путь одного вопроса, предложения или решения.</figcaption>
          </figure>
        </div>
        <div className="hx-method-body">
          {outcomeQuery.error &&
          (selectedRunId || !/not found|has not been built/i.test(String(outcomeQuery.error))) ? (
            <p role="alert">{String(outcomeQuery.error)}</p>
          ) : null}
          {runsQuery.error ? <p role="alert">{String(runsQuery.error)}</p> : null}
          {showEmptyRunSelector ? (
            <label>
              Запуск outcome-events
              <select
                aria-label="Запуск outcome-events"
                value={selectedRunId}
                onChange={(event) => {
                  const nextRunId = event.target.value
                  setSelectedRunId(nextRunId)
                  setSelectedObjectState({ runId: nextRunId, objectId: '' })
                }}
              >
                <option value="">Последний снимок (не построен)</option>
                {missingSelectedInList ? (
                  <option value={selectedRunId}>{selectedRunId.slice(0, 8)} · выбран</option>
                ) : null}
                {availableRuns.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.id.slice(0, 8)} · снимок {item.snapshot_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {selectedRunId ? (
            <button
              type="button"
              onClick={() => {
                setSelectedRunId('')
                setSelectedObjectState({ runId: '', objectId: '' })
              }}
            >
              Вернуться к последнему запуску
            </button>
          ) : null}
          <AnalysisPreflight corpusId={corpusId} runType="outcome-events" />
          {buildMutation.error ? <p role="alert">{String(buildMutation.error)}</p> : null}
        </div>
      </main>
    )
  }

  const activeGoals = selectedObject
    ? artifact.active_episode_goals[selectedObject.episode_id] ?? {
        human_declared: [],
        provisionally_inferred: [],
      }
    : { human_declared: [], provisionally_inferred: [] }
  const validityReasons = artifact.validity_report.unavailable_reasons ?? []
  const currentRunMissingFromList = !availableRuns.some((item) => item.id === artifact.run.id)
  const showActiveRunSelector =
    availableRuns.length > 1 ||
    (availableRuns.length >= 1 && currentRunMissingFromList) ||
    Boolean(selectedRunId)

  const confirmedCount = artifact.objects.filter((o) => Boolean(o.accepted_status)).length
  const candidateOnlyCount = artifact.objects.length - confirmedCount

  return (
    <main className="outcome-workbench hx-method-page">
      <MethodPageHeader
        title="Исходы и цели эпизодов"
        lead="Candidate state и accepted state показаны отдельно. Reply, silence, ANSWERS/ACCEPTS и topic change не закрывают вопрос, предложение или commitment автоматически."
        statusBadge={<span className="hx-chip">DOM-03 · {artifact.analysis_version}</span>}
        actions={<MethodTip tip="outcomes" />}
      />

      <div className="hx-method-body" style={{ paddingBottom: 0 }}>
        <section className="hx-fig" aria-label="Сводка кандидатов и подтверждённых исходов">
          <header className="hx-fig-head">
            <h3>
              {artifact.objects.length} кандидатов, подтверждено человеком: {confirmedCount}
            </h3>
            <p className="hx-fig-sub">
              Контур — найдено правилами. Заливка появляется только после явной проверки со ссылкой
              на реплику.
            </p>
          </header>
          <div className="hx-people-grid-2" style={{ alignItems: 'center' }}>
            <div className="hx-units md" aria-hidden="true">
              {Array.from({ length: Math.min(confirmedCount, 40) }).map((_, i) => (
                <i key={`c-${i}`} className="hx-u-accent" />
              ))}
              {Array.from({ length: Math.min(candidateOnlyCount, 40) }).map((_, i) => (
                <i key={`u-${i}`} className="hx-u-hollow" />
              ))}
            </div>
            <ul className="hx-ineq-list">
              <li>
                <b>Ответили</b> <span aria-hidden="true">≠</span> <span>решено</span>
              </li>
              <li>
                <b>Замолчали</b> <span aria-hidden="true">≠</span> <span>согласились</span>
              </li>
              <li>
                <b>Сменили тему</b> <span aria-hidden="true">≠</span> <span>закрыли вопрос</span>
              </li>
            </ul>
          </div>
        </section>
      </div>

      <section className="outcome-contract" aria-label="Outcome contract">
        <strong>Evidence boundary</strong>
        <span>segmentation {artifact.dependencies.segmentation_run_id.slice(0, 8)}…</span>
        <span>identity {artifact.dependencies.semantic_identity_state_hash.slice(0, 12)}…</span>
        <span>objects {artifact.objects.length}</span>
        <span>accepted only by explicit review</span>
        {artifact.state_ordering_policy ? (
          <span>ordering: {artifact.state_ordering_policy}</span>
        ) : null}
        {artifact.temporal_scope ? (
          <span>
            availability: {artifact.temporal_scope.availability_status ?? 'UNKNOWN'} ·{' '}
            {artifact.temporal_scope.predictive_eligible ? 'predictive' : 'retrospective only'}
            {artifact.temporal_scope.unknown_reasons?.length
              ? ` (${artifact.temporal_scope.unknown_reasons.join(', ')})`
              : ''}
          </span>
        ) : null}
        {artifact.consumption_manifest ? (
          <span>
            state hash: {artifact.consumption_manifest.content_hash.slice(0, 12)}… (
            {artifact.consumption_manifest.event_count} events ·{' '}
            {artifact.consumption_manifest.episode_goal_count} goals)
          </span>
        ) : null}
        {runsQuery.error ? <p role="alert">{String(runsQuery.error)}</p> : null}
        {showActiveRunSelector ? (
          <>
            <label>
              Запуск outcome-events
              <select
                aria-label="Запуск outcome-events"
                value={selectedRunId || artifact.run.id}
                onChange={(event) => {
                  const nextRunId = event.target.value
                  setSelectedRunId(nextRunId)
                  setSelectedObjectState({ runId: nextRunId, objectId: '' })
                  createObjectMutation.reset()
                }}
              >
                {currentRunMissingFromList ? (
                  <option value={artifact.run.id}>
                    {artifact.run.id.slice(0, 8)} · снимок {artifact.run.snapshot_id.slice(0, 8)} · текущий
                  </option>
                ) : null}
                {availableRuns.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.id.slice(0, 8)} · снимок {item.snapshot_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            {selectedRunId ? (
              <button
                type="button"
                onClick={() => {
                  setSelectedRunId('')
                  setSelectedObjectState({ runId: '', objectId: '' })
                  createObjectMutation.reset()
                }}
              >
                К последнему снимку
              </button>
            ) : null}
          </>
        ) : null}
      </section>

      <div className="outcome-grid">
        <section aria-label="Outcome objects">
          <div className="outcome-section-title">
            <div><span>SOURCE-LINKED OBJECTS</span><h2>Questions / proposals / decisions</h2></div>
            <small>{artifact.objects.length} objects</small>
          </div>
          <div className="outcome-list">
            {objectPage.items.map((item) => (
              <button
                className={item.id === selectedObject?.id ? 'selected' : ''}
                key={item.id}
                onClick={() => {
                  setSelectedObjectState({ runId: selectedRunId, objectId: item.id })
                  setEventStatus('')
                  setEventTime('')
                }}
                type="button"
              >
                <strong>{item.object_type}</strong>
                <span>{item.source.exact_text}</span>
                <small>
                  candidate {item.candidate_status ?? 'none'} · accepted {item.accepted_status ?? 'none'} ·{' '}
                  observation {item.reviewed_outcome_observation.state}
                  {item.reviewed_outcome_observation.state === 'CONFLICTED' &&
                  item.reviewed_outcome_observation.tied_latest_confirmed_statuses?.length
                    ? ` (${item.reviewed_outcome_observation.tied_latest_confirmed_statuses.join(' / ')})`
                    : ''}
                  {item.availability ? ` · availability ${item.availability.availability_status}` : ''}
                </small>
              </button>
            ))}
          </div>
          <CollectionPagination label="outcome objects" pagination={objectPage} />
        </section>

        <section aria-label="Outcome event history">
          <div className="outcome-section-title">
            <div><span>APPEND-ONLY HISTORY</span><h2>{selectedObject?.object_type ?? 'Outcome'}</h2></div>
            <small>{selectedObject?.events.length ?? 0} events</small>
          </div>
          {selectedObject ? (
            <>
              <div className="outcome-endpoint">
                <strong>{endpointLabel(selectedObject)}</strong>
                <span>episode {selectedObject.episode_id.slice(0, 8)}…</span>
                <small>{selectedObject.discovery_basis} · exact source hash {selectedObject.source.exact_text_hash.slice(0, 12)}…</small>
                {selectedObject.availability ? (
                  <small>
                    object availability {selectedObject.availability.availability_status}
                    {selectedObject.availability.available_at
                      ? ` · ${formatTime(selectedObject.availability.available_at)}`
                      : selectedObject.availability.reason
                        ? ` · ${selectedObject.availability.reason}`
                        : ''}
                  </small>
                ) : null}
                {selectedObject.reviewed_outcome_observation.state === 'CONFLICTED' ? (
                  <p role="status">
                    CONFLICTED: совпадающая временная метка подтверждённых статусов (
                    {(selectedObject.reviewed_outcome_observation.tied_latest_confirmed_statuses ?? []).join(' / ')}
                    )
                    {selectedObject.reviewed_outcome_observation.tied_latest_confirmed_event_ids?.length
                      ? ` · events: ${selectedObject.reviewed_outcome_observation.tied_latest_confirmed_event_ids.join(', ')}`
                      : ''}
                  </p>
                ) : null}
                <SourceEvidenceButton
                  messageId={selectedObject.source.message_id}
                  revisionId={selectedObject.source.revision_id}
                  onOpenEvidence={onOpenEvidence}
                />
              </div>
              <div className="outcome-history">
                {eventPage.items.map((event) => (
                  <article key={event.id}>
                    <strong>#{event.sequence} · {event.status}</strong>
                    <span>
                      {event.review.state ?? 'UNKNOWN'} · occurred {formatTime(event.occurred_at)} ·{' '}
                      observed {formatTime(event.observed_at)}
                    </span>
                    <small>{event.producer}</small>
                    {event.availability ? (
                      <small>
                        availability {event.availability.availability_status}
                        {event.availability.available_at
                          ? ` · ${formatTime(event.availability.available_at)}`
                          : event.availability.reason
                            ? ` · ${event.availability.reason}`
                            : ''}
                      </small>
                    ) : null}
                    <small>
                      {event.source_revision_id
                        ? `source revision ${event.source_revision_id.slice(0, 8)}…`
                        : `explicit evidence items ${event.evidence.length}`}
                    </small>
                    {event.evidence.length ? (
                      <small>evidence: {JSON.stringify(event.evidence)}</small>
                    ) : null}
                    {event.alternatives.length ? (
                      <small>alternatives: {JSON.stringify(event.alternatives)}</small>
                    ) : null}
                    {event.source_message_id ? (
                      <SourceEvidenceButton
                        messageId={event.source_message_id}
                        revisionId={event.source_revision_id}
                        onOpenEvidence={onOpenEvidence}
                      />
                    ) : null}
                  </article>
                ))}
              </div>
              <CollectionPagination label="outcome event history" pagination={eventPage} />
            </>
          ) : null}
        </section>
      </div>

      {selectedObject ? (
        <section aria-label="Human outcome review" className="outcome-review">
          <div className="outcome-section-title">
            <div><span>HUMAN REVIEW</span><h2>Append evidence-bearing state</h2></div>
          </div>
          <div className="outcome-controls">
            <label>
              Reviewer
              <input value={reviewer} onChange={(event) => setReviewer(event.target.value)} />
            </label>
            <label>
              Status
              <select value={effectiveStatus} onChange={(event) => setEventStatus(event.target.value)}>
                {allowedStatuses.map((status) => <option key={status}>{status}</option>)}
              </select>
            </label>
            <label>
              Transition event time (explicit when status changes)
              <input
                aria-label="Outcome event time"
                type="datetime-local"
                value={eventTime}
                onChange={(event) => setEventTime(event.target.value)}
              />
            </label>
            <label>
              Evidence note (required when status changes)
              <textarea
                aria-label="Outcome event evidence"
                value={eventEvidence}
                onChange={(event) => setEventEvidence(event.target.value)}
              />
            </label>
            <button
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
              type="button"
            >
              Append reviewed event
            </button>
          </div>
          {eventMutation.error ? <p>{String(eventMutation.error)}</p> : null}
        </section>
      ) : null}

      {selectedObject ? (
        <section aria-label="Episode goals" className="outcome-goals">
          <div className="outcome-section-title">
            <div><span>EPISODE GOALS</span><h2>Multiple goals and changes</h2></div>
          </div>
          <div className="outcome-goal-state">
            <span>human: {activeGoals.human_declared.join(', ') || 'none'}</span>
            <span>provisional: {activeGoals.provisionally_inferred.join(', ') || 'none'}</span>
          </div>
          <div className="outcome-controls">
            <label>
              Goal
              <select value={goal} onChange={(event) => setGoal(event.target.value)}>
                {artifact.episode_goal_vocabulary.map((value) => <option key={value}>{value}</option>)}
              </select>
            </label>
            <label>
              Change
              <select value={goalAction} onChange={(event) => setGoalAction(event.target.value as 'ADD' | 'END')}>
                <option value="ADD">ADD</option>
                <option value="END">END</option>
              </select>
            </label>
            <label>
              Basis
              <select
                value={goalBasis}
                onChange={(event) => setGoalBasis(event.target.value as typeof goalBasis)}
              >
                <option value="HUMAN_DECLARED">HUMAN_DECLARED</option>
                <option value="PROVISIONALLY_INFERRED">PROVISIONALLY_INFERRED</option>
              </select>
            </label>
            <button
              disabled={goalMutation.isPending || reviewer.trim() === '' || goalBasis !== 'HUMAN_DECLARED'}
              onClick={() =>
                goalMutation.mutate({
                  corpusId,
                  episodeId: selectedObject.episode_id,
                  goalValue: goal,
                  action: goalAction,
                  basis: goalBasis,
                  reviewerName: reviewer,
                })
              }
              type="button"
            >
              Append goal change
            </button>
          </div>
          <div className="outcome-history">
            {episodeGoalPage.items.map((item) => (
                <article key={item.id}>
                  <strong>#{item.sequence} · {item.action} {item.goal}</strong>
                  <span>{item.basis}</span>
                  <small>{formatTime(item.occurred_at)}</small>
                  {item.availability ? (
                    <small>
                      availability {item.availability.availability_status}
                      {item.availability.available_at
                        ? ` · ${formatTime(item.availability.available_at)}`
                        : item.availability.reason
                          ? ` · ${item.availability.reason}`
                          : ''}
                    </small>
                  ) : null}
                </article>
              ))}
          </div>
          <CollectionPagination label="episode goal history" pagination={episodeGoalPage} />
        </section>
      ) : null}

      <section aria-label="Создать объект исхода" className="outcome-review">
        <div className="outcome-section-title">
          <div>
            <span>MANUAL OUTCOME OBJECT</span>
            <h2>Создать решение или объект исхода (Decision)</h2>
          </div>
        </div>
        <div className="outcome-controls">
          <label>
            Тип объекта исхода
            <select
              aria-label="Тип объекта исхода"
              value={manualObjectType}
              onChange={(event) => {
                const nextType = event.target.value as OutcomeObject['object_type']
                setManualObjectType(nextType)
                const nextStatuses = artifact.outcome_vocabulary[nextType] ?? []
                if (nextStatuses[0]) setManualInitialStatus(nextStatuses[0])
              }}
            >
              {Object.keys(artifact.outcome_vocabulary).map((kind) => (
                <option key={kind} value={kind}>
                  {kind}
                </option>
              ))}
            </select>
          </label>
          <label>
            Начальный статус объекта
            <select
              aria-label="Начальный статус объекта"
              value={
                (artifact.outcome_vocabulary[manualObjectType] ?? []).includes(manualInitialStatus)
                  ? manualInitialStatus
                  : (artifact.outcome_vocabulary[manualObjectType]?.[0] ?? '')
              }
              onChange={(event) => setManualInitialStatus(event.target.value)}
            >
              {(artifact.outcome_vocabulary[manualObjectType] ?? []).map((st) => (
                <option key={st} value={st}>
                  {st}
                </option>
              ))}
            </select>
          </label>
          <label>
            Ревьюер объекта
            <input
              aria-label="Ревьюер объекта"
              value={manualReviewer}
              placeholder={reviewer || 'Имя ревьюера'}
              onChange={(event) => setManualReviewer(event.target.value)}
            />
          </label>
          <label>
            ID исходной ревизии (source_revision_id)
            <input
              aria-label="ID исходной ревизии"
              value={manualRevisionId}
              onChange={(event) => setManualRevisionId(event.target.value)}
              placeholder="UUID MessageRevision в снимке"
            />
          </label>
          <label>
            Начало спана (start_codepoint)
            <input
              aria-label="Начало спана"
              type="number"
              min={0}
              value={manualStart}
              onChange={(event) => setManualStart(event.target.value)}
            />
          </label>
          <label>
            Конец спана (end_codepoint)
            <input
              aria-label="Конец спана"
              type="number"
              min={1}
              value={manualEnd}
              onChange={(event) => setManualEnd(event.target.value)}
            />
          </label>
          <label>
            {manualObjectType === 'QUESTION'
              ? 'ID пропозиции (опционально для QUESTION)'
              : 'ID пропозиции (обязательно для не-QUESTION)'}
            <input
              aria-label="ID пропозиции объекта"
              value={manualPropositionId}
              onChange={(event) => setManualPropositionId(event.target.value)}
            />
          </label>
          <label>
            Обоснование создания объекта
            <textarea
              aria-label="Обоснование создания объекта"
              value={manualEvidence}
              onChange={(event) => setManualEvidence(event.target.value)}
            />
          </label>
          <button
            type="button"
            disabled={
              createObjectMutation.isPending ||
              !(manualReviewer.trim() || reviewer.trim()) ||
              !manualRevisionId.trim()
            }
            onClick={() => {
              const allowedManualStatuses = artifact.outcome_vocabulary[manualObjectType] ?? ['reached']
              const status = allowedManualStatuses.includes(manualInitialStatus)
                ? manualInitialStatus
                : allowedManualStatuses[0]
              createObjectMutation.mutate({
                corpusId,
                runId: artifact.run.id,
                selectedRunKey: selectedRunId,
                objectType: manualObjectType,
                initialStatus: status,
                revisionId: manualRevisionId,
                startText: manualStart,
                endText: manualEnd,
                reviewerName: manualReviewer.trim() || reviewer.trim(),
                propositionId: manualPropositionId,
                evidenceText: manualEvidence,
              })
            }}
          >
            {createObjectMutation.isPending ? 'Создаём…' : 'Создать объект исхода'}
          </button>
        </div>
        {createObjectMutation.error ? (
          <p role="alert">{String(createObjectMutation.error)}</p>
        ) : null}
      </section>

      <section className="outcome-validity" aria-label="Scientific validity boundary">
        <strong>Scientific validity: {artifact.validity_report.scientific_validity ?? 'unassessed'}</strong>
        <span>promotion: {artifact.validity_report.promotion_disposition ?? 'provisional'}</span>
        {validityReasons.map((reason) => <small key={reason}>{reason}</small>)}
      </section>

      <ArtifactDetails value={artifact} />
    </main>
  )
}
