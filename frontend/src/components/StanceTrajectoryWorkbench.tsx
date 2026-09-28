import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'

import { createStanceTrajectoryRun, fetchStanceTrajectories } from '../api/client'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { MethodTip } from './MethodTip'

function formatTime(value: string) {
  return new Date(value).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' })
}

export function StanceTrajectoryWorkbench({ corpusId }: { corpusId: string }) {
  const queryClient = useQueryClient()
  const [timeSupport, setTimeSupport] = useState('')
  const stanceQuery = useQuery({
    queryKey: ['stance-trajectories', corpusId],
    queryFn: () => fetchStanceTrajectories(corpusId),
    retry: false,
  })
  const createMutation = useMutation({
    mutationFn: () => {
      const parsed = timeSupport.trim() === '' ? undefined : Number(timeSupport)
      return createStanceTrajectoryRun(
        corpusId,
        Number.isFinite(parsed) ? { time_support_seconds: parsed } : {},
      )
    },
    onSuccess: (data) => {
      queryClient.setQueryData(['stance-trajectories', corpusId], data)
    },
  })

  const participantName = useMemo(() => {
    const result = new Map<string, string>()
    for (const participant of stanceQuery.data?.participants ?? []) {
      result.set(participant.id, participant.display_name)
    }
    return (id: string) => result.get(id) ?? id.slice(0, 8)
  }, [stanceQuery.data?.participants])

  if (stanceQuery.isLoading) {
    return <main className="stance-workbench"><p>Загружаем stance trajectories…</p></main>
  }

  if (stanceQuery.error || !stanceQuery.data) {
    return (
      <main className="stance-workbench stance-empty">
        <header>
          <div>
            <span>DOM-02 · TARGET-AWARE STANCE</span>
            <h1>Позиции и agreement trajectories</h1>
            <p>
              Запуска ещё нет. Временное окно agreement намеренно не имеет значения по
              умолчанию: его можно задать как отдельную спецификацию или оставить unavailable.
            </p>
          </div>
          <MethodTip tip="stanceTrajectories" />
        </header>
        <AnalysisPreflight corpusId={corpusId} runType="stance-trajectories" />
        <div className="stance-build-controls">
          <label>
            Max observation gap, seconds (optional)
            <input
              inputMode="numeric"
              min="0"
              onChange={(event) => setTimeSupport(event.target.value)}
              placeholder="undeclared"
              type="number"
              value={timeSupport}
            />
          </label>
          <button
            disabled={createMutation.isPending}
            onClick={() => createMutation.mutate()}
            type="button"
          >
            {createMutation.isPending ? 'Строим…' : 'Построить trajectories'}
          </button>
        </div>
        {createMutation.error ? <p>{String(createMutation.error)}</p> : null}
      </main>
    )
  }

  const artifact = stanceQuery.data
  const validityReasons = artifact.validity_report.unavailable_reasons ?? []
  return (
    <main className="stance-workbench">
      <header>
        <div>
          <span>DOM-02 · {artifact.analysis_version}</span>
          <h1>Позиции и agreement trajectories</h1>
          <p>
            Только наблюдаемые позиции по точным target versions. Пропуски остаются пропусками;
            отсутствие наблюдения не превращается в neutral и не переносится вперёд во времени.
          </p>
        </div>
        <MethodTip tip="stanceTrajectories" />
      </header>

      <section className="stance-contract" aria-label="Stance contract">
        <strong>Evidence boundary</strong>
        <span>carry-forward: {artifact.state_specification.carry_forward_policy}</span>
        <span>agreement: {artifact.agreement_graph.status}</span>
        <span>coalition: {artifact.agreement_graph.coalition_status}</span>
        <span>persuasion: {artifact.agreement_graph.persuasion_status}</span>
        <span>identity state: {artifact.dependencies.semantic_identity_state_hash.slice(0, 12)}…</span>
      </section>

      <section className="stance-specification" aria-label="Agreement specification">
        <div>
          <strong>Agreement time support</strong>
          <span>
            {artifact.agreement_graph.time_support_policy.policy === 'UNDECLARED'
              ? 'undeclared — agreement edges unavailable'
              : `≤ ${artifact.agreement_graph.time_support_policy.max_gap_seconds}s between observed positions`}
          </span>
        </div>
        <div className="stance-build-controls compact">
          <input
            aria-label="Maximum stance observation gap in seconds"
            inputMode="numeric"
            min="0"
            onChange={(event) => setTimeSupport(event.target.value)}
            placeholder="seconds"
            type="number"
            value={timeSupport}
          />
          <button
            disabled={createMutation.isPending || timeSupport.trim() === ''}
            onClick={() => createMutation.mutate()}
            type="button"
          >
            Build explicit specification
          </button>
        </div>
      </section>

      <div className="stance-grid">
        <section aria-label="Observed stance trajectories">
          <div className="stance-section-title">
            <div><span>OBSERVED TRAJECTORIES</span><h2>Переходы между наблюдениями</h2></div>
            <small>{artifact.trajectories.length} trajectories</small>
          </div>
          <div className="stance-list">
            {artifact.trajectories.map((trajectory) => (
              <article key={`${trajectory.channel}:${trajectory.holder_id}:${trajectory.comparison_key}`}>
                <strong>{participantName(trajectory.holder_id)} · {trajectory.channel}</strong>
                <p>{trajectory.target.text ?? trajectory.target.proposition_id}</p>
                <small>{trajectory.target.comparison_basis} · {trajectory.observations} observations</small>
                {trajectory.transitions.map((transition) => (
                  <div key={`${transition.from_event_id}:${transition.to_event_id}`}>
                    <span>
                      {transition.observed_endpoint_difference ? 'observed endpoint difference' : 'same observed endpoint'}
                    </span>
                    <small>
                      gap {Math.round(transition.elapsed_seconds)}s · {transition.gap.status} · carry-forward no
                    </small>
                    <small>
                      uncertainty {transition.from_uncertainty?.validity_state ?? 'legacy unavailable'} /
                      {' '}{transition.from_uncertainty?.endpoint_state ?? 'legacy unavailable'} →{' '}
                      {transition.to_uncertainty?.validity_state ?? 'legacy unavailable'} /
                      {' '}{transition.to_uncertainty?.endpoint_state ?? 'legacy unavailable'}
                    </small>
                  </div>
                ))}
              </article>
            ))}
          </div>
        </section>

        <section aria-label="Agreement primitives">
          <div className="stance-section-title">
            <div><span>POSITION GRAPH</span><h2>Agreement primitives</h2></div>
            <small>{artifact.agreement_graph.edges.length} edges</small>
          </div>
          {artifact.agreement_graph.status === 'UNAVAILABLE' ? (
            <p className="stance-unavailable">
              UNAVAILABLE · {artifact.agreement_graph.reason}
            </p>
          ) : null}
          <div className="stance-wide-list">
            {artifact.agreement_graph.comparison_candidates.map((candidate) => (
              <article key={`candidate:${candidate.left_event_id}:${candidate.right_event_id}`}>
                <strong>
                  shared target · {candidate.time_support_status} ·{' '}
                  {candidate.position_support_status ?? 'POSITION_SUPPORT_UNRECORDED'}
                </strong>
                <p>{candidate.target.text ?? candidate.target.proposition_id}</p>
                <small>
                  {participantName(candidate.left_holder_id)} {candidate.left_position ?? 'position unavailable'} ↔{' '}
                  {participantName(candidate.right_holder_id)} {candidate.right_position ?? 'position unavailable'} · gap{' '}
                  {candidate.gap_seconds}s
                </small>
              </article>
            ))}
          </div>
          <div className="stance-list">
            {artifact.agreement_graph.edges.map((edge) => (
              <article key={`${edge.left_event_id}:${edge.right_event_id}`}>
                <strong>{edge.alignment} · {edge.signed_alignment > 0 ? '+1' : '−1'}</strong>
                <p>{edge.target.text ?? edge.target.proposition_id}</p>
                <small>
                  {participantName(edge.left_holder_id)} {edge.left_position} ↔{' '}
                  {participantName(edge.right_holder_id)} {edge.right_position} · gap {edge.gap_seconds}s
                </small>
              </article>
            ))}
          </div>
          <dl className="stance-missingness">
            <div><dt>eligible</dt><dd>{artifact.agreement_graph.missingness.eligible_stance_observations}</dd></div>
            <div><dt>unresolved/disputed</dt><dd>{artifact.agreement_graph.missingness.unresolved_or_disputed_stance_observations}</dd></div>
            <div>
              <dt>observed unsigned</dt>
              <dd>{artifact.agreement_graph.missingness.observed_unsigned_position_observations ?? 0}</dd>
            </div>
            <div><dt>shared-target pairs</dt><dd>{artifact.agreement_graph.missingness.shared_target_candidate_pairs}</dd></div>
          </dl>
        </section>
      </div>

      <section aria-label="Unresolved stance observations">
        <div className="stance-section-title">
          <div><span>MISSINGNESS / ALTERNATIVES</span><h2>ABSTAIN и DISPUTED</h2></div>
          <small>{artifact.unresolved_observations.length} observations</small>
        </div>
        <div className="stance-wide-list">
          {artifact.unresolved_observations.length ? artifact.unresolved_observations.map((event) => (
            <article key={event.id}>
              <strong>{participantName(event.holder_id)} · {event.resolution_status} · {event.review_state}</strong>
              <p>{event.source_text}</p>
              <small>
                {event.alternatives.map((alternative) => (
                  `${alternative.target.text ?? alternative.target.proposition_id} (weight ${alternative.weight ?? 'unknown'})`
                )).join(' · ') || 'No resolved target; no alternatives recorded.'}
              </small>
            </article>
          )) : <p className="stance-unavailable">Нет unresolved stance observations.</p>}
        </div>
      </section>

      <section aria-label="Epistemic observations">
        <div className="stance-section-title">
          <div><span>EPISTEMIC EVIDENCE</span><h2>Belief observations</h2></div>
          <small>{artifact.epistemic_events.length} observations</small>
        </div>
        <div className="stance-wide-list">
          {artifact.epistemic_events.map((event) => (
            <article key={event.id}>
              <strong>{participantName(event.holder_id)} · {event.polarity} · {event.commitment.toFixed(2)}</strong>
              <p>{event.target.text ?? event.target.proposition_id}</p>
              <small>
                {formatTime(event.occurred_at)} · {event.evidential_basis} ·{' '}
                {event.attributed_source_id
                  ? `attributed to ${participantName(event.attributed_source_id)}; not speaker position`
                  : 'speaker-position eligible subject to review/validation'}
              </small>
            </article>
          ))}
        </div>
      </section>

      <section className="stance-validity" aria-label="Scientific validity boundary">
        <strong>Scientific validity: {artifact.validity_report.scientific_validity ?? 'unassessed'}</strong>
        <span>promotion: {artifact.validity_report.promotion_disposition ?? 'provisional'}</span>
        {validityReasons.map((reason) => <small key={reason}>{reason}</small>)}
      </section>

      <ArtifactDetails value={artifact} />
    </main>
  )
}
