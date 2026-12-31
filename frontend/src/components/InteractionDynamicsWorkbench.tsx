import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, Play } from 'lucide-react'

import { buildInteractionDynamics, fetchInteractionDynamics } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { MethodTip } from './MethodTip'

export function InteractionDynamicsWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['interaction-dynamics', corpusId],
    queryFn: () => fetchInteractionDynamics(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'interaction-dynamics' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildInteractionDynamics(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['interaction-dynamics', corpusId] }),
  })
  if (query.error && !query.data) return (
    <main className="interaction-empty" aria-label="Динамика взаимодействия">
      <Activity /><h1>Динамика взаимодействия ещё не рассчитана</h1>
      <AnalysisPreflight corpusId={corpusId} runType="interaction-dynamics" />
      <button type="button" onClick={() => build.mutate()} disabled={build.isPending || blockedByPreflight}>
        <Play />{build.isPending ? 'Рассчитываем…' : 'Рассчитать динамику'}
      </button>
    </main>
  )
  if (!query.data) return <main className="interaction-empty">Загружаем динамику…</main>
  const data = query.data
  const retrospectiveCoordination = data.measurements['retrospective-whole-snapshot-coordination@0.1.0']
  const coordinationV3 = data.measurements['directional-coordination@0.3.0']
  const coordination = coordinationV3
    ?? data.measurements['directional-coordination@0.2.0']
    ?? data.measurements['directional-coordination@0.1.0']
  const survivalV6 = data.measurements['response-survival@0.6.0']
  const survivalV5 = data.measurements['response-survival@0.5.0']
  const survivalV4 = data.measurements['response-survival@0.4.0']
  const survival = survivalV6
    ?? survivalV5
    ?? survivalV4
    ?? data.measurements['response-survival@0.3.0']
    ?? data.measurements['response-survival@0.2.0']
    ?? data.measurements['response-survival@0.1.0']
  const relational = data.measurements['relational-event-choice@0.3.0']
    ?? data.measurements['relational-event-choice@0.2.0']
    ?? data.measurements['relational-event-choice@0.1.0']
  const relationalFitEligibility = data.measurements['relational-event-choice@0.3.0']?.fit_eligibility
  const measurementSensitivity = data.measurements['relational-event-choice@0.3.0']?.measurement_sensitivity
  if (!coordination || !survival || !relational) return (
    <main className="interaction-empty">Версия результата динамики не поддерживается интерфейсом.</main>
  )
  const survivalWithMedianStatus = survivalV6 ?? survivalV5
  const survivalWithPopulations = survivalV6 ?? survivalV5 ?? survivalV4
  const clusteredSurvival = survivalV6?.sensitivity.clustered_episode_or_conversation_bootstrap
  return (
    <main className="interaction-workbench" aria-label="Динамика взаимодействия">
      <header><span>DESCRIPTIVE / ASSOCIATIONAL</span><h1>Координация, survival и relational events</h1><p>{data.guardrail}</p></header>
      <section className="interaction-grid">
        <article>
          <h2 className="method-heading">Направленная языковая координация <MethodTip tip="coordination" /></h2>
          <small>n={coordination.sample_size} / {coordination.denominator} explicit reply events</small>
          {coordination.estimate.map((item) => <div key={`${item.initiator_id}:${item.responder_id}`}>
            <strong>{item.initiator_id.slice(0, 6)} → {item.responder_id.slice(0, 6)}</strong>
            <span>
              pre-event Δ {item.accommodation_delta.toFixed(3)}
              {typeof item.lower === 'number' && typeof item.upper === 'number'
                ? ` [${item.lower.toFixed(3)}, ${item.upper.toFixed(3)}]`
                : 'interval_reason' in item && item.interval_reason
                  ? ` · interval unavailable: ${item.interval_reason}`
                  : ''}
              {coordinationV3 && 'matched_adjusted_delta' in item
                ? ` · matched Δ ${typeof item.matched_adjusted_delta === 'number' ? item.matched_adjusted_delta.toFixed(3) : '—'}`
                : ''}
            </span>
          </div>)}
          {coordinationV3 ? <small>
            matched controls {coordinationV3.matching.matched_events}/{coordinationV3.matching.eligible_events}
            {' · '}coverage {(coordinationV3.matching.coverage * 100).toFixed(0)}%
          </small> : null}
          {retrospectiveCoordination ? <small>
            legacy whole-snapshot artifact · retrospective only · baseline may use the evaluated reply
            {' and '}messages observed later in the snapshot
          </small> : null}
        </article>
        <article>
          <h2 className="method-heading">Response survival <MethodTip tip="survival" /></h2>
          <small>
            {survival.numerator} replies / {survival.denominator} messages · median{' '}
            {survival.estimate.median_minutes !== null
              ? `${survival.estimate.median_minutes} min`
              : survivalWithMedianStatus
                ? `unavailable: ${survivalWithMedianStatus.estimate.median_reason ?? 'reason_not_recorded'}`
                : '—'}
          </small>
          {survival.estimate.survival_curve.slice(0, 12).map((point) => <div key={point.minutes}>
            <strong>{point.minutes.toFixed(1)} min</strong><span>
              S(t) {point.survival.toFixed(3)}
              {'lower' in point && 'upper' in point
                && typeof point.lower === 'number' && typeof point.upper === 'number'
                ? ` [${point.lower.toFixed(3)}, ${point.upper.toFixed(3)}]`
                : 'interval_reason' in point && point.interval_reason
                  ? ` · interval unavailable: ${point.interval_reason}`
                  : ''}
              {' · '}risk {point.at_risk} · censored {point.censored}
            </span>
          </div>)}
          {survivalWithPopulations ? Object.entries({
            all_messages: 'Все сообщения',
            questions: 'Вопросы',
            directly_addressed: 'Прямо адресованные',
            proposals: 'Предложения',
          }).map(([key, label]) => {
            const population = survivalWithPopulations.populations[key]
            if (!population) return null
            return <div key={key}>
              <strong>{label}</strong>
              <span>{population.status === 'available'
                ? `${population.numerator ?? 0} replies / ${population.denominator ?? 0} eligible · selected ${population.selected_count ?? 0} · excluded ${population.exclusion_count ?? 0}`
                : `unavailable: ${population.reason ?? 'population_dependency_unavailable'}`}</span>
            </div>
          }) : null}
          {clusteredSurvival ? <div>
            <strong>Episode-cluster sensitivity</strong>
            <span>
              {clusteredSurvival.status}
              {clusteredSurvival.reason ? ` · ${clusteredSurvival.reason}` : ''}
              {' · '}{clusteredSurvival.cluster_design.episode_cluster_count} frozen episode clusters
              {' · '}{clusteredSurvival.cluster_design.bootstrap_repetitions} draws
            </span>
            <small>
              Separate dependence sensitivity; Greenwood/log-log remains the primary pointwise interval.
            </small>
          </div> : null}
        </article>
        <article>
          <h2 className="method-heading">Relational-event receiver choice <MethodTip tip="relationalEvents" /></h2>
          <small>{relational.causal_status} · risk sets {relational.sample_size} / events {relational.denominator}</small>
          {relationalFitEligibility ? <small>
            scientific {relationalFitEligibility.scientific_eligibility.status}
            {' · '}recovery {relationalFitEligibility.recovery_eligibility.status}
          </small> : null}
          {Object.entries(relational.estimate.relative_choice_odds ?? {}).map(([name, value]) => <div key={name}><strong>{name}</strong><span>relative odds {value.toFixed(3)}</span></div>)}
          {'reason' in relational.uncertainty ? <p>{String(relational.uncertainty.reason)}</p> : null}
          {measurementSensitivity ? <div>
            <strong className="method-heading">Measurement sensitivity <MethodTip tip="measurementUncertainty" /></strong>
            <span>
              {measurementSensitivity.status}
              {measurementSensitivity.reason ? ` · ${measurementSensitivity.reason}` : ''}
              {' · '}materiality thresholds {measurementSensitivity.materiality_thresholds ? 'declared' : 'not declared'}
            </span>
            {measurementSensitivity.results.map((item) => <small key={item.specification_id}>
              {item.specification_id}: {item.status}{item.reason ? ` · ${item.reason}` : ''}
            </small>)}
          </div> : null}
        </article>
        <article>
          <h2 className="method-heading">Controls and missingness <MethodTip tip="controlsMissingness" /></h2>
          <dl><dt>Coordination</dt><dd>{coordination.controls.join(' · ')}</dd><dt>Survival</dt><dd>{survival.controls.join(' · ')}</dd><dt>REM</dt><dd>{relational.controls.join(' · ')}</dd></dl>
        </article>
      </section>
      <ArtifactDetails value={data} />
    </main>
  )
}
