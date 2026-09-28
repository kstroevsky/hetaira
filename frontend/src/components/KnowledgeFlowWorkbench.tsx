import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createKnowledgeFlowRun, fetchKnowledgeFlow } from '../api/client'
import type {
  KnowledgeExposureEvidence,
  KnowledgeTrace,
  KnowledgeUptakeSummary,
} from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { CollectionPagination } from './CollectionPagination'
import { usePagedItems } from './pagedCollection'
import { MethodTip } from './MethodTip'
import { SourceEvidenceButton } from './SourceEvidenceButton'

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
  const participant = value.participant_id ? ` · participant ${short(value.participant_id, 8)}` : ''
  const message = value.message_id ? ` · message ${short(value.message_id, 8)}` : ''
  return `${kind}${status}${participant}${message}`
}

function exposureLabel(item: KnowledgeExposureEvidence) {
  if (item.basis === 'SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY') {
    return 'OBSERVED message interaction · concept exposure UNKNOWN'
  }
  return `${item.concept_exposure_level} concept-exposure proxy · ${item.basis}`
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

export function KnowledgeFlowWorkbench({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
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
  const tracePage = usePagedItems(knowledgeQuery.data?.traces ?? [])
  const uptakePage = usePagedItems(knowledgeQuery.data?.uptake_summaries ?? [])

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
