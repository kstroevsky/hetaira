import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'

import {
  appendEpisodeGoal,
  appendOutcomeEvent,
  createOutcomeRun,
  fetchOutcomes,
} from '../api/client'
import type { OutcomeObject } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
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

export function OutcomeWorkbench({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  const queryClient = useQueryClient()
  const [selectedObjectId, setSelectedObjectId] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [eventStatus, setEventStatus] = useState('')
  const [eventTime, setEventTime] = useState('')
  const [eventEvidence, setEventEvidence] = useState('')
  const [goal, setGoal] = useState('planning')
  const [goalAction, setGoalAction] = useState<'ADD' | 'END'>('ADD')
  const [goalBasis, setGoalBasis] = useState<'HUMAN_DECLARED' | 'PROVISIONALLY_INFERRED'>(
    'HUMAN_DECLARED',
  )

  const outcomeQuery = useQuery({
    queryKey: ['outcomes', corpusId],
    queryFn: () => fetchOutcomes(corpusId),
    retry: false,
  })
  const buildMutation = useMutation({
    mutationFn: () => createOutcomeRun(corpusId),
    onSuccess: (data) => queryClient.setQueryData(['outcomes', corpusId], data),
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

  useEffect(() => {
    if (artifact?.objects.length && !selectedObjectId) {
      setSelectedObjectId(artifact.objects[0].id)
    }
  }, [artifact?.objects, selectedObjectId])

  const eventMutation = useMutation({
    mutationFn: async () => {
      if (!selectedObject || !effectiveStatus) throw new Error('Select an outcome and status')
      const occurredAt = localTimeToIso(eventTime)
      const confirmingCandidate = effectiveStatus === selectedObject.candidate_status
      if (!confirmingCandidate && !occurredAt) {
        throw new Error('A transition needs an explicitly entered event time')
      }
      if (!confirmingCandidate && eventEvidence.trim() === '') {
        throw new Error('A transition needs explicit review evidence')
      }
      return appendOutcomeEvent(selectedObject.id, {
        status: effectiveStatus,
        reviewer: reviewer.trim(),
        ...(eventEvidence.trim()
          ? { evidence: [{ kind: 'human_review_note', text: eventEvidence.trim() }] }
          : {}),
        ...(occurredAt
          ? { occurred_at: occurredAt }
          : { source_revision_id: selectedObject.source.revision_id }),
      })
    },
    onSuccess: async () => {
      setEventTime('')
      setEventEvidence('')
      await queryClient.invalidateQueries({ queryKey: ['outcomes', corpusId] })
    },
  })

  const goalMutation = useMutation({
    mutationFn: async () => {
      if (!selectedObject) throw new Error('Select an episode through an outcome object')
      if (goalBasis === 'PROVISIONALLY_INFERRED') {
        throw new Error('Provisional inferred goals require producer evidence and are API-only')
      }
      return appendEpisodeGoal(selectedObject.episode_id, {
        goal,
        action: goalAction,
        basis: goalBasis,
        reviewer: reviewer.trim(),
      })
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['outcomes', corpusId] })
    },
  })

  if (outcomeQuery.isLoading) {
    return <main className="outcome-workbench"><p>Загружаем outcome history…</p></main>
  }

  if (outcomeQuery.error || !artifact) {
    return (
      <main className="outcome-workbench outcome-empty">
        <header>
          <div>
            <span>DOM-03 · EXPLICIT OUTCOMES</span>
            <h1>Исходы и цели эпизодов</h1>
            <p>
              Запуска ещё нет. Детерминированные правила создают только кандидатов; terminal
              outcome state появляется только после явного review evidence.
            </p>
          </div>
          <MethodTip tip="outcomes" />
        </header>
        <AnalysisPreflight corpusId={corpusId} runType="outcome-events" />
        <button disabled={buildMutation.isPending} onClick={() => buildMutation.mutate()} type="button">
          {buildMutation.isPending ? 'Строим…' : 'Построить outcome candidates'}
        </button>
        {buildMutation.error ? <p>{String(buildMutation.error)}</p> : null}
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

  return (
    <main className="outcome-workbench">
      <header>
        <div>
          <span>DOM-03 · {artifact.analysis_version}</span>
          <h1>Исходы и цели эпизодов</h1>
          <p>
            Candidate state и accepted state показаны отдельно. Reply, silence, ANSWERS/ACCEPTS и
            topic change не закрывают вопрос, предложение или commitment автоматически.
          </p>
        </div>
        <MethodTip tip="outcomes" />
      </header>

      <section className="outcome-contract" aria-label="Outcome contract">
        <strong>Evidence boundary</strong>
        <span>segmentation {artifact.dependencies.segmentation_run_id.slice(0, 8)}…</span>
        <span>identity {artifact.dependencies.semantic_identity_state_hash.slice(0, 12)}…</span>
        <span>objects {artifact.objects.length}</span>
        <span>accepted only by explicit review</span>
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
                  setSelectedObjectId(item.id)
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
              onClick={() => eventMutation.mutate()}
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
              onClick={() => goalMutation.mutate()}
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
                </article>
              ))}
          </div>
          <CollectionPagination label="episode goal history" pagination={episodeGoalPage} />
        </section>
      ) : null}

      <section className="outcome-validity" aria-label="Scientific validity boundary">
        <strong>Scientific validity: {artifact.validity_report.scientific_validity ?? 'unassessed'}</strong>
        <span>promotion: {artifact.validity_report.promotion_disposition ?? 'provisional'}</span>
        {validityReasons.map((reason) => <small key={reason}>{reason}</small>)}
      </section>

      <ArtifactDetails value={artifact} />
    </main>
  )
}
