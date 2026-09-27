import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createKnowledgeFlowRun, fetchKnowledgeFlow } from '../api/client'
import type {
  KnowledgeExposureEvidence,
  KnowledgeTrace,
  KnowledgeUptakeSummary,
} from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { MethodTip } from './MethodTip'

function short(value: unknown, length = 12) {
  return typeof value === 'string' && value.length > length ? `${value.slice(0, length)}…` : String(value ?? '—')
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
  return `${kind}${status}`
}

function exposureLabel(item: KnowledgeExposureEvidence) {
  if (item.basis === 'SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY') {
    return 'OBSERVED message interaction · concept exposure UNKNOWN'
  }
  return `${item.concept_exposure_level} concept-exposure proxy · ${item.basis}`
}

function TraceCard({ trace }: { trace: KnowledgeTrace }) {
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
          </div>
        ))}
      </div>
      <section>
        <strong>Opportunity / exposure evidence</strong>
        {trace.opportunities_and_exposure.length ? (
          trace.opportunities_and_exposure.map((item, index) => (
            <p key={`${item.participant_id}-${item.basis}-${index}`}>
              <span>{exposureLabel(item)}</span>
              <small>participant {short(item.participant_id, 8)} · concept read {item.concept_read_status}</small>
            </p>
          ))
        ) : (
          <p><span>UNKNOWN exposure</span><small>no evidenced opportunity or exposure proxy</small></p>
        )}
      </section>
      <section className="knowledge-gaps">
        <strong>Visible gaps</strong>
        <p>{trace.gaps.length ? trace.gaps.join(' · ') : 'none in recorded trace'}</p>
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
        horizon {summary.observation_horizon.start_at ?? 'unknown'} →{' '}
        {summary.observation_horizon.censor_at ?? 'unknown'} · censoring {summary.censoring.policy}
      </small>
      <small>{summary.prior_uptake_exclusion}</small>
      <small>descriptive observed reuse rate · not an influence probability</small>
    </article>
  )
}

export function KnowledgeFlowWorkbench({ corpusId }: { corpusId: string }) {
  const queryClient = useQueryClient()
  const knowledgeQuery = useQuery({
    queryKey: ['knowledge-flow', corpusId],
    queryFn: () => fetchKnowledgeFlow(corpusId),
    retry: false,
  })
  const createMutation = useMutation({
    mutationFn: () => createKnowledgeFlowRun(corpusId),
    onSuccess: (data) => queryClient.setQueryData(['knowledge-flow', corpusId], data),
  })

  if (knowledgeQuery.isLoading) {
    return <main className="knowledge-workbench"><p>Загружаем knowledge-flow evidence…</p></main>
  }

  if (knowledgeQuery.error || !knowledgeQuery.data) {
    return (
      <main className="knowledge-workbench knowledge-empty">
        <header>
          <div>
            <span>DOM-04 · EVIDENCE-BASED KNOWLEDGE FLOW</span>
            <h1>Потоки знаний и exposure</h1>
            <p>
              Запуск ещё не создан. Он закрепляет semantic identity, segmentation и opportunity
              provenance; reply-связи не превращаются в read receipts.
            </p>
          </div>
          <MethodTip tip="knowledgeFlow" />
        </header>
        <AnalysisPreflight corpusId={corpusId} runType="knowledge-flow" />
        <button
          className="primary-button"
          disabled={createMutation.isPending}
          onClick={() => createMutation.mutate()}
          type="button"
        >
          {createMutation.isPending ? 'Строим…' : 'Построить knowledge-flow run'}
        </button>
        {createMutation.error ? <p>{String(createMutation.error)}</p> : null}
      </main>
    )
  }

  const artifact = knowledgeQuery.data
  const validityReasons = artifact.validity_report.unavailable_reasons ?? []
  return (
    <main className="knowledge-workbench">
      <header>
        <div>
          <span>DOM-04 · {artifact.analysis_version}</span>
          <h1>Потоки знаний и exposure</h1>
          <p>
            События knowledge flow независимы друг от друга. Reuse может существовать при UNKNOWN
            exposure; acknowledgment не означает endorsement; transmission и decision incorporation
            требуют отдельного evidence.
          </p>
        </div>
        <MethodTip tip="knowledgeFlow" />
      </header>

      <section className="knowledge-contract" aria-label="Knowledge flow evidence boundary">
        <strong>Evidence boundary</strong>
        <span>validity: {artifact.validity_report.scientific_validity ?? 'unassessed'}</span>
        <span>identity: {short(artifact.dependencies.semantic_identity_state_hash)}</span>
        <span>opportunity: {short(artifact.dependencies.opportunity_set_hash)}</span>
        <span>outcomes: {artifact.dependencies.outcome_run_id ? short(artifact.dependencies.outcome_run_id) : 'not pinned'}</span>
      </section>

      <section className="knowledge-section" aria-label="Knowledge traces">
        <div className="knowledge-section-title">
          <div><span>TRACE</span><h2>Idea → evidence → uptake → decision</h2></div>
          <small>{artifact.traces.length} identities</small>
        </div>
        <div className="knowledge-trace-list">
          {artifact.traces.length
            ? artifact.traces.map((trace, index) => <TraceCard key={`${identityLabel(trace.identity_reference)}-${index}`} trace={trace} />)
            : <p className="knowledge-unavailable">No accepted exact/reviewed identity produced a trace.</p>}
        </div>
      </section>

      <section className="knowledge-section" aria-label="Uptake denominators">
        <div className="knowledge-section-title">
          <div><span>DENOMINATORS</span><h2>First and repeat uptake</h2></div>
          <small>observed / proxy / unknown kept separate</small>
        </div>
        <div className="knowledge-uptake-list">
          {artifact.uptake_summaries.length
            ? artifact.uptake_summaries.map((summary, index) => (
              <UptakeCard key={`${summary.introduced_event_id}-${index}`} summary={summary} />
            ))
            : <p className="knowledge-unavailable">No declared actor×concept uptake population.</p>}
        </div>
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
