import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import {
  createKnowledgeEvent,
  createKnowledgeFlowRun,
  fetchKnowledgeFlow,
  fetchKnowledgeFlowRuns,
  fetchOutcomeRuns,
} from '../api/client'
import type {
  KnowledgeEvent,
  KnowledgeExposureEvidence,
  KnowledgeTrace,
  KnowledgeUptakeSummary,
} from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { InteractiveHeatmapGrid } from './charts/D3ScientificCharts'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { CollectionPagination } from './CollectionPagination'
import { usePagedItems } from './pagedCollection'
import { MethodTip } from './MethodTip'
import { SourceEvidenceButton } from './SourceEvidenceButton'

function short(value: unknown, length = 12) {
  return typeof value === 'string' && value.length > length ? `${value.slice(0, length)}…` : String(value ?? '—')
}

function localTimeToIso(value: string): string | undefined {
  if (!value.trim()) return undefined
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString()
}

function identityLabel(reference: Record<string, unknown>) {
  const scope = String(reference.scope ?? 'IDENTITY')
  const version = reference.cluster_version ?? '—'
  const key = reference.cluster_key ?? reference.cluster_id ?? 'unresolved'
  return `${scope} · v${version} · ${short(key)}`
}

function alternativeLabel(value: Record<string, unknown>) {
  const kind = String(value.kind ?? value.status ?? 'alternative')
  const status = value.status ? ` · ${String(value.status)}` : ''
  const participant = value.participant_id ? ` · participant ${short(value.participant_id, 8)}` : ''
  const message = value.message_id ? ` · message ${short(value.message_id, 8)}` : ''
  return `${kind}${status}${participant}${message}`
}

function exposureLabel(item: KnowledgeExposureEvidence) {
  if (item.basis === 'SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY') {
    return 'OBSERVED message interaction · concept exposure UNKNOWN'
  }
  const bracketTag = item.retrospective_proxy_uses_future_bracket
    ? ' [retrospective future-bracket]'
    : ''
  return `${item.concept_exposure_level} concept-exposure proxy · ${item.basis}${bracketTag}`
}

function TraceCard({
  trace,
  onOpenEvidence,
}: {
  trace: KnowledgeTrace
  onOpenEvidence: (messageId: string) => void
}) {
  return (
    <article className="knowledge-trace">
      <header>
        <strong>{identityLabel(trace.identity_reference)}</strong>
        <small>{trace.events.length} events</small>
      </header>
      <div className="knowledge-event-chain" aria-label="Knowledge event chain">
        {trace.events.map((event) => (
          <div key={event.id}>
            <b>{event.event_type}</b>
            <span>{event.exposure_level}</span>
            <small>
              {event.review.state ? String(event.review.state) : 'unreviewed'} ·{' '}
              {new Date(event.event_at).toLocaleString('ru-RU')}
            </small>
            <small>
              {event.actor_id ? `actor ${short(event.actor_id, 8)} · ` : ''}
              {event.source_participant_id ? `source ${short(event.source_participant_id, 8)} · ` : ''}
              {event.recipient_id ? `recipient ${short(event.recipient_id, 8)} · ` : ''}
              source message {short(event.source_message_id, 8)}
              {event.decision_outcome_object_id
                ? ` · decision ${short(event.decision_outcome_object_id, 8)}`
                : ''}
            </small>
            {event.availability ? (
              <small>
                availability {event.availability.availability_status}
                {event.availability.available_at
                  ? ` · ${new Date(event.availability.available_at).toLocaleString('ru-RU')}`
                  : event.availability.reason
                    ? ` · ${event.availability.reason}`
                    : ''}
              </small>
            ) : null}
            {event.source_message_id ? (
              <SourceEvidenceButton
                messageId={event.source_message_id}
                revisionId={event.source_revision_id}
                onOpenEvidence={onOpenEvidence}
              />
            ) : null}
          </div>
        ))}
      </div>
      <section>
        <strong>Opportunity / exposure evidence</strong>
        {trace.opportunities_and_exposure.length ? (
          trace.opportunities_and_exposure.map((item, index) => (
            <div key={`${item.participant_id}-${item.basis}-${index}`}>
              <p>
                <span>{exposureLabel(item)}</span>
                <small>participant {short(item.participant_id, 8)} · concept read {item.concept_read_status}</small>
              </p>
              <SourceEvidenceButton
                messageId={item.source_message_id}
                onOpenEvidence={onOpenEvidence}
              />
            </div>
          ))
        ) : (
          <p><span>UNKNOWN exposure</span><small>no evidenced opportunity or exposure proxy</small></p>
        )}
      </section>
      <section className="knowledge-gaps">
        <strong>Evidence limitations</strong>
        <p>{trace.gaps.length ? trace.gaps.join(' · ') : 'none identified for recorded events'}</p>
      </section>
      <section>
        <strong>Competing explanations / sources</strong>
        <p>
          {trace.alternatives.length
            ? trace.alternatives.map(alternativeLabel).join(' · ')
            : 'none recorded'}
        </p>
      </section>
    </article>
  )
}

function UptakeCard({ summary }: { summary: KnowledgeUptakeSummary }) {
  return (
    <article className="knowledge-uptake-card">
      <header>
        <strong>{identityLabel(summary.identity_reference)}</strong>
        <small>uptake event: {summary.uptake_event}</small>
      </header>
      <div className="knowledge-strata">
        {summary.strata.map((stratum) => (
          <div key={stratum.exposure_level}>
            <b>{stratum.exposure_level}</b>
            <span>denominator {stratum.denominator}</span>
            <span>first {stratum.first_uptake}</span>
            <span>repeat {stratum.repeat_uptake}</span>
            <small>
              {stratum.first_uptake_rate === null
                ? 'rate unavailable'
                : `descriptive rate ${stratum.first_uptake_rate.toFixed(3)}`}
            </small>
          </div>
        ))}
      </div>
      <p>{summary.population_definition}</p>
      <small>
        uptake horizon {summary.observation_horizon.start_at ?? 'unknown'} →{' '}
        {summary.observation_horizon.censor_at ?? 'unknown'} · window{' '}
        {short(summary.observation_horizon.observation_window_id, 10)} · censoring {summary.censoring.policy}
      </small>
      <small>{summary.prior_uptake_exclusion}</small>
      <small>
        excluded prior actors {summary.prior_uptake_excluded_actor_count} · post-censor reuse{' '}
        {summary.censoring.post_censor_reuse_excluded}
      </small>
      <small>descriptive observed reuse rate · not an influence probability</small>
    </article>
  )
}

export function KnowledgeFlowWorkbench(props: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  return <KnowledgeFlowWorkbenchInner key={props.corpusId} {...props} />
}

function KnowledgeFlowWorkbenchInner({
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
      if (!vars.subjectId.trim()) throw new Error('Укажите subject_id')
      if (!vars.reviewer.trim()) throw new Error('Укажите имя ревьюера')
      const startTrim = vars.startText.trim()
      const endTrim = vars.endText.trim()
      if ((startTrim === '') !== (endTrim === '')) {
        throw new Error('Начало и конец спана должны быть указаны вместе')
      }
      let parsedStart: number | undefined
      let parsedEnd: number | undefined
      if (startTrim !== '' && endTrim !== '') {
        if (!/^\d+$/.test(startTrim) || !/^\d+$/.test(endTrim)) {
          throw new Error('Кодовые точки должны быть неотрицательными целыми числами')
        }
        parsedStart = Number.parseInt(startTrim, 10)
        parsedEnd = Number.parseInt(endTrim, 10)
        if (parsedEnd <= parsedStart) {
          throw new Error('Конец спана должен быть больше начала')
        }
        if (!vars.sourceRevisionId.trim()) {
          throw new Error('Для указания диапазона кодовых точек требуется source_revision_id')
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
        throw new Error(`Событие ${vars.eventType} требует actor_id`)
      }

      const evidence: Array<Record<string, unknown>> = []
      if (vars.eventType === 'EXPOSED') {
        if (vars.exposureLevel !== 'OBSERVED') {
          throw new Error('Событие EXPOSED требует exposure_level = OBSERVED')
        }
        if (!note) {
          throw new Error('Событие EXPOSED требует концепт-специфичное обоснование (CONCEPT_SPECIFIC_EXPOSURE)')
        }
        evidence.push({
          kind: 'CONCEPT_SPECIFIC_EXPOSURE',
          concept_specific: true,
          text: note,
        })
      } else if (vars.eventType === 'ACKNOWLEDGED') {
        if (vars.reviewState === 'CONFIRMED' && !note) {
          throw new Error('Подтверждённое событие ACKNOWLEDGED требует явное обоснование (EXPLICIT_ACKNOWLEDGMENT)')
        }
        if (note) {
          evidence.push({ kind: 'EXPLICIT_ACKNOWLEDGMENT', text: note })
        }
      } else if (vars.eventType === 'ENDORSED') {
        if (vars.reviewState === 'CONFIRMED' && !note) {
          throw new Error('Подтверждённое событие ENDORSED требует явное обоснование (EXPLICIT_ENDORSEMENT)')
        }
        if (note) {
          evidence.push({ kind: 'EXPLICIT_ENDORSEMENT', text: note })
        }
      } else if (vars.eventType === 'TRANSMITTED') {
        if (!sourceParticipant || !recipient) {
          throw new Error('Событие TRANSMITTED требует source_participant_id и recipient_id')
        }
        if (sourceParticipant === recipient) {
          throw new Error('Источник и получатель для TRANSMITTED должны различаться')
        }
        if (!note) {
          throw new Error('Событие TRANSMITTED требует обоснование передачи (TRANSMISSION_ATTRIBUTION)')
        }
        evidence.push({
          kind: 'TRANSMISSION_ATTRIBUTION',
          source_participant_id: sourceParticipant,
          recipient_id: recipient,
          text: note,
        })
      } else if (vars.eventType === 'INCORPORATED_INTO_DECISION') {
        if (!vars.pinnedOutcomeRunId) {
          throw new Error('Для INCORPORATED_INTO_DECISION запуск должен быть привязан к outcome run')
        }
        if (!vars.decisionObjectId.trim()) {
          throw new Error('Событие INCORPORATED_INTO_DECISION требует decision_outcome_object_id')
        }
        if (
          !vars.sourceRevisionId.trim() ||
          parsedStart === undefined ||
          parsedEnd === undefined
        ) {
          throw new Error('Для INCORPORATED_INTO_DECISION требуются source_revision_id и диапазон спана')
        }
        if (!eventAtIso) {
          throw new Error('Для INCORPORATED_INTO_DECISION требуется явное время события (event_at) позже поддерживающего uptake')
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
  const tracePage = usePagedItems(knowledgeQuery.data?.traces ?? [])
  const uptakePage = usePagedItems(knowledgeQuery.data?.uptake_summaries ?? [])
  const availableRuns = runsQuery.data ?? []

  if (knowledgeQuery.isLoading) {
    return <main className="knowledge-workbench"><p>Загружаем knowledge-flow evidence…</p></main>
  }

  if (knowledgeQuery.error || !knowledgeQuery.data) {
    const emptyOutcomeRunId = selectedOutcomeRunOverride ?? ''
    const showEmptyRunSelector = availableRuns.length > 0 || Boolean(selectedRunId)
    const missingSelectedInList = Boolean(
      selectedRunId && !availableRuns.some((item) => item.id === selectedRunId),
    )
    return (
      <main className="knowledge-workbench knowledge-empty hx-method-page">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Потоки знаний и exposure</h1>
            <p>
              {selectedRunId
                ? 'Выбранный исторический запуск недоступен.'
                : 'Запуск ещё не создан. Он закрепляет semantic identity, segmentation и opportunity provenance; reply-связи не превращаются в read receipts.'}
            </p>
            {outcomeRunsQuery.data && outcomeRunsQuery.data.length > 0 ? (
              <label>
                Связанный outcome run (опционально)
                <select
                  aria-label="Связанный outcome run"
                  value={emptyOutcomeRunId}
                  onChange={(event) => setSelectedOutcomeRunOverride(event.target.value)}
                >
                  <option value="">Без привязки outcome run</option>
                  {(outcomeRunsQuery.data ?? []).map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.id.slice(0, 8)} · снимок {item.snapshot_id.slice(0, 8)}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <button
              className="primary-btn"
              disabled={createMutation.isPending}
              onClick={() =>
                createMutation.mutate({
                  corpusId,
                  outcomeRunId: emptyOutcomeRunId,
                  pinReturnedRun: false,
                })
              }
              type="button"
            >
              {createMutation.isPending ? 'Строим…' : 'Построить knowledge-flow run'}
            </button>
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="knowledge" />
            <figcaption>Матрица свидетельств присутствия и повторного упоминания мыслей.</figcaption>
          </figure>
        </div>
        <div className="hx-method-body">
          {knowledgeQuery.error &&
          (selectedRunId || !/not found|has not been built/i.test(String(knowledgeQuery.error))) ? (
            <p role="alert">{String(knowledgeQuery.error)}</p>
          ) : null}
          {runsQuery.error ? <p role="alert">{String(runsQuery.error)}</p> : null}
          {outcomeRunsQuery.error ? <p role="alert">{String(outcomeRunsQuery.error)}</p> : null}
          {showEmptyRunSelector ? (
            <label>
              Запуск knowledge-flow
              <select
                aria-label="Запуск knowledge-flow"
                value={selectedRunId}
                onChange={(event) => {
                  setSelectedRunId(event.target.value)
                  setSelectedOutcomeRunOverride(null)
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
                setSelectedOutcomeRunOverride(null)
              }}
            >
              Вернуться к последнему запуску
            </button>
          ) : null}
          <AnalysisPreflight corpusId={corpusId} runType="knowledge-flow" />
          {createMutation.error ? <p role="alert">{String(createMutation.error)}</p> : null}
        </div>
      </main>
    )
  }

  const artifact = knowledgeQuery.data
  const validityReasons = artifact.validity_report.unavailable_reasons ?? []
  const effectiveOutcomeRunId =
    selectedOutcomeRunOverride !== null
      ? selectedOutcomeRunOverride
      : (artifact.dependencies.outcome_run_id ?? '')
  const availableOutcomeRuns = outcomeRunsQuery.data ?? []
  const pinnedMissingFromList = Boolean(
    artifact.dependencies.outcome_run_id &&
      !availableOutcomeRuns.some((item) => item.id === artifact.dependencies.outcome_run_id),
  )
  const currentRunMissingFromList = !availableRuns.some((item) => item.id === artifact.run.id)
  const showActiveRunSelector =
    availableRuns.length > 1 ||
    (availableRuns.length >= 1 && currentRunMissingFromList) ||
    Boolean(selectedRunId)
  // Build Exposure Matrix (traces × participants)
  const traceSample = artifact.traces.slice(0, 6)
  const exposureActors = Array.from(
    new Set(
      traceSample.flatMap((t) => [
        ...t.opportunities_and_exposure.map((e) => e.participant_id),
        ...t.events.map((e) => e.actor_id).filter((x): x is string => Boolean(x)),
      ]),
    ),
  ).slice(0, 8)
  const exposureMatrix = traceSample.map((t) =>
    exposureActors.map((pid) => {
      const evs = t.opportunities_and_exposure.filter((e) => e.participant_id === pid)
      if (evs.some((e) => e.concept_exposure_level === 'OBSERVED')) return 3
      if (evs.some((e) => e.concept_exposure_level === 'LIKELY')) return 2
      if (evs.some((e) => e.concept_exposure_level === 'POTENTIAL')) return 1
      if (t.events.some((e) => e.actor_id === pid)) return 4
      return null
    }),
  )
  const exposureLabels = (v: number) =>
    v === 4 ? 'событие' : v === 3 ? 'ответ' : v === 2 ? 'вероятно' : 'возможно'

  return (
    <main className="knowledge-workbench hx-method-page">
      <MethodPageHeader
        title="Потоки знаний и exposure"
        lead="События knowledge flow независимы друг от друга. Reuse может существовать при UNKNOWN exposure; acknowledgment не означает endorsement; transmission и decision incorporation требуют отдельного evidence."
        statusBadge={<span className="hx-chip">DOM-04 · {artifact.analysis_version}</span>}
        actions={<MethodTip tip="knowledgeFlow" />}
      />

      {traceSample.length > 0 && exposureActors.length > 0 ? (
        <div className="hx-method-body" style={{ paddingBottom: 0 }}>
          <section className="hx-fig" aria-label="Матрица потенциального контакта с мыслями">
            <header className="hx-fig-head">
              <h3>Кто мог увидеть мысль: уровни свидетельства по участникам</h3>
              <p className="hx-fig-sub">
                Штриховка — нет данных о контакте. Косвенные прокси присутствия не являются отметкой о
                прочтении.
              </p>
            </header>
            <InteractiveHeatmapGrid
              rows={traceSample.map((t) => identityLabel(t.identity_reference))}
              cols={exposureActors.map((id) => short(id, 8))}
              values={exposureMatrix}
              formatCell={exposureLabels}
              ariaLabel="Уровни экспозиции мыслей по участникам"
            />
          </section>
        </div>
      ) : null}

      <section className="knowledge-contract" aria-label="Knowledge flow evidence boundary">
        <strong>Evidence boundary</strong>
        <span>validity: {artifact.validity_report.scientific_validity ?? 'unassessed'}</span>
        <span>identity: {short(artifact.dependencies.semantic_identity_state_hash)}</span>
        <span>opportunity: {short(artifact.dependencies.opportunity_set_hash)}</span>
        <span>outcomes: {artifact.dependencies.outcome_run_id ? short(artifact.dependencies.outcome_run_id) : 'not pinned'}</span>
        {artifact.temporal_scope ? (
          <span>
            availability: {artifact.temporal_scope.availability_status ?? 'UNKNOWN'} ·{' '}
            {artifact.temporal_scope.predictive_eligible ? 'predictive' : 'retrospective only'}
            {artifact.temporal_scope.retrospective_future_bracket_proxies_present
              ? ' · future-bracket proxies'
              : ''}
            {artifact.temporal_scope.unknown_reasons?.length
              ? ` (${artifact.temporal_scope.unknown_reasons.join(', ')})`
              : ''}
          </span>
        ) : null}
        {artifact.consumption_manifest ? (
          <span>
            state hash: {short(artifact.consumption_manifest.content_hash)} (
            {artifact.consumption_manifest.event_count} events)
          </span>
        ) : null}
        {runsQuery.error ? <p role="alert">{String(runsQuery.error)}</p> : null}
        {outcomeRunsQuery.error ? <p role="alert">{String(outcomeRunsQuery.error)}</p> : null}
        {showActiveRunSelector ? (
          <>
            <label>
              Запуск knowledge-flow
              <select
                aria-label="Запуск knowledge-flow"
                value={selectedRunId || artifact.run.id}
                onChange={(event) => {
                  setSelectedRunId(event.target.value)
                  setSelectedOutcomeRunOverride(null)
                  eventMutation.reset()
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
                  setSelectedOutcomeRunOverride(null)
                  eventMutation.reset()
                }}
              >
                К последнему снимку
              </button>
            ) : null}
          </>
        ) : null}
        {availableOutcomeRuns.length > 0 || pinnedMissingFromList ? (
          <div className="knowledge-outcome-pin">
            <label>
              Связанный outcome run
              <select
                aria-label="Связанный outcome run"
                value={effectiveOutcomeRunId}
                onChange={(event) => setSelectedOutcomeRunOverride(event.target.value)}
              >
                <option value="">Без привязки outcome run</option>
                {pinnedMissingFromList && artifact.dependencies.outcome_run_id ? (
                  <option value={artifact.dependencies.outcome_run_id}>
                    {artifact.dependencies.outcome_run_id.slice(0, 8)} · закреплён
                  </option>
                ) : null}
                {availableOutcomeRuns.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.id.slice(0, 8)} · снимок {item.snapshot_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              disabled={createMutation.isPending}
              onClick={() =>
                createMutation.mutate({
                  corpusId,
                  outcomeRunId: effectiveOutcomeRunId,
                  pinReturnedRun: true,
                })
              }
            >
              {createMutation.isPending ? 'Пересобираем…' : 'Пересобрать с outcome run'}
            </button>
            {createMutation.error ? <p role="alert">{String(createMutation.error)}</p> : null}
          </div>
        ) : null}
      </section>

      <section className="knowledge-section" aria-label="Knowledge traces">
        <div className="knowledge-section-title">
          <div><span>TRACE</span><h2>Identity → source → evidence → recorded events</h2></div>
          <small>{artifact.traces.length} identities</small>
        </div>
        <div className="knowledge-trace-list">
          {artifact.traces.length
            ? tracePage.items.map((trace, index) => (
              <TraceCard
                key={`${identityLabel(trace.identity_reference)}-${tracePage.start + index}`}
                trace={trace}
                onOpenEvidence={onOpenEvidence}
              />
            ))
            : <p className="knowledge-unavailable">No accepted exact/reviewed identity produced a trace.</p>}
        </div>
        <CollectionPagination label="knowledge traces" pagination={tracePage} />
      </section>

      <section className="knowledge-section" aria-label="Uptake denominators">
        <div className="knowledge-section-title">
          <div><span>DENOMINATORS</span><h2>First and repeat uptake</h2></div>
          <small>observed / proxy / unknown kept separate</small>
        </div>
        <div className="knowledge-uptake-list">
          {artifact.uptake_summaries.length
            ? uptakePage.items.map((summary, index) => (
              <UptakeCard key={`${summary.introduced_event_id}-${uptakePage.start + index}`} summary={summary} />
            ))
            : <p className="knowledge-unavailable">No declared actor×concept uptake population.</p>}
        </div>
        <CollectionPagination label="uptake summaries" pagination={uptakePage} />
      </section>

      {artifact.consumption_manifest?.decision_incorporation_bindings?.length ? (
        <section className="knowledge-section" aria-label="Decision incorporation bindings">
          <div className="knowledge-section-title">
            <div>
              <span>DECISION INCORPORATION</span>
              <h2>Привязка к решениям DOM-03</h2>
            </div>
            <small>
              {artifact.consumption_manifest.decision_incorporation_bindings.length} bindings
            </small>
          </div>
          <div className="knowledge-trace-list">
            {artifact.consumption_manifest.decision_incorporation_bindings.map((binding) => (
              <article key={binding.knowledge_event_id} className="knowledge-trace">
                <strong>
                  event {short(binding.knowledge_event_id, 8)} → decision{' '}
                  {binding.outcome_object_id ? short(binding.outcome_object_id, 8) : 'unknown'}
                </strong>
                <span>
                  at incorporation:{' '}
                  {binding.decision_at_incorporation?.status ??
                    binding.decision_at_incorporation?.state ??
                    'UNKNOWN'}
                  {binding.decision_at_incorporation?.state === 'CONFLICTED' &&
                  binding.decision_at_incorporation.tied_statuses?.length
                    ? ` (${binding.decision_at_incorporation.tied_statuses.join(' / ')})`
                    : ''}
                  {' · '}current:{' '}
                  {binding.decision_current_state?.reversal_status ??
                    binding.decision_current_state?.state ??
                    'UNKNOWN'}
                  {binding.decision_current_state?.state === 'CONFLICTED' &&
                  binding.decision_current_state.tied_statuses?.length
                    ? ` (${binding.decision_current_state.tied_statuses.join(' / ')})`
                    : ''}
                </span>
                <small>
                  supporting uptake:{' '}
                  {binding.supporting_uptake_event_id
                    ? short(binding.supporting_uptake_event_id, 8)
                    : 'none'}
                  {binding.legacy_provenance_unknown ? ' · legacy provenance unknown' : ''}
                </small>
              </article>
            ))}
          </div>
        </section>
      ) : null}

      <section className="knowledge-section" aria-label="Зафиксировать событие знания">
        <div className="knowledge-section-title">
          <div>
            <span>MANUAL KNOWLEDGE EVENT</span>
            <h2>Зафиксировать событие знания</h2>
          </div>
          <small>EXPOSED / REUSED / ENDORSED / INCORPORATED_INTO_DECISION</small>
        </div>
        <div className="outcome-controls">
          <label>
            Тип события знания
            <select
              aria-label="Тип события знания"
              value={eventType}
              onChange={(event) => {
                const nextType = event.target.value as KnowledgeEvent['event_type']
                setEventType(nextType)
                setExposureLevel(nextType === 'EXPOSED' ? 'OBSERVED' : 'UNKNOWN')
              }}
            >
              {(artifact.event_types ?? [
                'INTRODUCED',
                'EXPOSED',
                'ACKNOWLEDGED',
                'REUSED',
                'ENDORSED',
                'TRANSMITTED',
                'INCORPORATED_INTO_DECISION',
              ]).map((kind) => (
                <option key={kind} value={kind}>
                  {kind}
                </option>
              ))}
            </select>
          </label>
          <label>
            Область объекта (subject_scope)
            <select
              aria-label="Область объекта"
              value={subjectScope}
              onChange={(event) =>
                setSubjectScope(event.target.value as KnowledgeEvent['subject_scope'])
              }
            >
              <option value="PROPOSITION_MENTION">PROPOSITION_MENTION</option>
              <option value="CONCEPT_MENTION">CONCEPT_MENTION</option>
            </select>
          </label>
          <label>
            ID упоминания (subject_id)
            <input
              aria-label="ID упоминания"
              value={subjectId}
              onChange={(event) => setSubjectId(event.target.value)}
            />
          </label>
          <label>
            Ревьюер события
            <input
              aria-label="Ревьюер события"
              value={reviewer}
              onChange={(event) => setReviewer(event.target.value)}
            />
          </label>
          <label>
            Статус review
            <select
              aria-label="Статус review события"
              value={reviewState}
              onChange={(event) =>
                setReviewState(
                  event.target.value as 'CONFIRMED' | 'DISPUTED' | 'REJECTED' | 'ABSTAIN',
                )
              }
            >
              <option value="CONFIRMED">CONFIRMED</option>
              <option value="DISPUTED">DISPUTED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="ABSTAIN">ABSTAIN</option>
            </select>
          </label>
          <label>
            Уровень exposure
            <select
              aria-label="Уровень exposure"
              value={exposureLevel}
              onChange={(event) =>
                setExposureLevel(
                  event.target.value as 'OBSERVED' | 'LIKELY' | 'POTENTIAL' | 'UNKNOWN',
                )
              }
            >
              <option value="OBSERVED">OBSERVED</option>
              <option value="LIKELY">LIKELY</option>
              <option value="POTENTIAL">POTENTIAL</option>
              <option value="UNKNOWN">UNKNOWN</option>
            </select>
          </label>
          <label>
            {eventType === 'EXPOSED' ||
            eventType === 'ACKNOWLEDGED' ||
            eventType === 'REUSED' ||
            eventType === 'ENDORSED'
              ? 'ID участника (actor_id, обязательно)'
              : 'ID участника (actor_id, опционально)'}
            <input
              aria-label="ID участника события"
              value={actorId}
              onChange={(event) => setActorId(event.target.value)}
            />
          </label>
          <label>
            Источник передачи (source_participant_id, для TRANSMITTED)
            <input
              aria-label="Источник передачи"
              value={sourceParticipantId}
              onChange={(event) => setSourceParticipantId(event.target.value)}
            />
          </label>
          <label>
            Получатель передачи (recipient_id, для TRANSMITTED)
            <input
              aria-label="Получатель передачи"
              value={recipientId}
              onChange={(event) => setRecipientId(event.target.value)}
            />
          </label>
          <label>
            Время события (event_at, обязательно для INCORPORATED_INTO_DECISION)
            <input
              aria-label="Время события знания"
              type="datetime-local"
              value={eventAt}
              onChange={(event) => setEventAt(event.target.value)}
            />
          </label>
          <label>
            ID ревизии источника (обязательно для INCORPORATED_INTO_DECISION)
            <input
              aria-label="ID ревизии события"
              value={sourceRevisionId}
              onChange={(event) => setSourceRevisionId(event.target.value)}
            />
          </label>
          <label>
            Начало спана события
            <input
              aria-label="Начало спана события"
              type="number"
              min={0}
              value={startCodepoint}
              onChange={(event) => setStartCodepoint(event.target.value)}
            />
          </label>
          <label>
            Конец спана события
            <input
              aria-label="Конец спана события"
              type="number"
              min={1}
              value={endCodepoint}
              onChange={(event) => setEndCodepoint(event.target.value)}
            />
          </label>
          <label>
            ID решения DOM-03 (обязательно для INCORPORATED_INTO_DECISION)
            <input
              aria-label="ID решения DOM-03"
              value={decisionObjectId}
              onChange={(event) => setDecisionObjectId(event.target.value)}
            />
          </label>
          <label>
            Обоснование события
            <textarea
              aria-label="Обоснование события"
              value={evidenceNote}
              onChange={(event) => setEvidenceNote(event.target.value)}
            />
          </label>
          <button
            type="button"
            disabled={
              eventMutation.isPending || !subjectId.trim() || !reviewer.trim()
            }
            onClick={() =>
              eventMutation.mutate({
                corpusId,
                runId: artifact.run.id,
                selectedRunKey: selectedRunId,
                pinnedOutcomeRunId: artifact.dependencies.outcome_run_id,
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
            {eventMutation.isPending ? 'Сохраняем…' : 'Сохранить событие знания'}
          </button>
        </div>
        {eventMutation.error ? <p role="alert">{String(eventMutation.error)}</p> : null}
      </section>

      <section className="knowledge-validity" aria-label="Knowledge flow validity">
        <strong>Scientific boundary</strong>
        <span>promotion: {artifact.validity_report.promotion_disposition ?? 'unassessed'}</span>
        <span>{artifact.guardrails.join(' · ')}</span>
        {validityReasons.map((reason) => <small key={reason}>{reason}</small>)}
      </section>

      <ArtifactDetails value={artifact} />
    </main>
  )
}
