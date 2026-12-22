import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useState } from 'react'

import { buildSemanticState, fetchSemanticState } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { InteractiveHeatmapGrid } from './charts/D3ScientificCharts'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { MethodTip } from './MethodTip'

export function SemanticStateWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const [representation, setRepresentation] = useState<'tfidf' | 'sentence_embedding'>('tfidf')
  const [snapshotId, setSnapshotId] = useState('')
  const [segmentationRunId, setSegmentationRunId] = useState('')
  const [featureSetId, setFeatureSetId] = useState('')
  const [featureRunId, setFeatureRunId] = useState('')
  const [recoveryReportId, setRecoveryReportId] = useState('')
  const [latentStateRecoveryReportId, setLatentStateRecoveryReportId] = useState('')
  const [rollingWindowMonths, setRollingWindowMonths] = useState('')
  const [occurrenceTarget, setOccurrenceTarget] = useState('')
  const state = useQuery({ queryKey: ['semantic-state', corpusId], queryFn: () => fetchSemanticState(corpusId), retry: false })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'semantic-state-dynamics' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => {
      const windowSensitivity = {
        ...(rollingWindowMonths.trim()
          ? { rolling_window_months: Number(rollingWindowMonths) }
          : {}),
        ...(occurrenceTarget.trim()
          ? { occurrence_balanced_target_occurrences: Number(occurrenceTarget) }
          : {}),
      }
      return buildSemanticState(corpusId, {
        representation,
        ...(snapshotId.trim() ? { snapshot_id: snapshotId.trim() } : {}),
        ...(segmentationRunId.trim() ? { segmentation_run_id: segmentationRunId.trim() } : {}),
        ...(featureSetId.trim() ? { feature_set_id: featureSetId.trim() } : {}),
        ...(featureRunId.trim() ? { feature_run_id: featureRunId.trim() } : {}),
        ...(recoveryReportId.trim()
          ? { semantic_window_recovery_report_id: recoveryReportId.trim() }
          : {}),
        ...(latentStateRecoveryReportId.trim()
          ? { latent_state_recovery_report_id: latentStateRecoveryReportId.trim() }
          : {}),
        ...(Object.keys(windowSensitivity).length ? { window_sensitivity: windowSensitivity } : {}),
      })
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ['semantic-state', corpusId] }),
  })
  const buildControls = <div className="semantic-build-controls">
    <label>ID снимка
      <input value={snapshotId} onChange={(event) => setSnapshotId(event.target.value)} placeholder="опционально: точный CorpusSnapshot" />
    </label>
    <label>ID segmentation run
      <input value={segmentationRunId} onChange={(event) => setSegmentationRunId(event.target.value)} placeholder="опционально: точная версия сегментации" />
    </label>
    <label>Репрезентация
      <select value={representation} onChange={(event) => {
        const next = event.target.value as 'tfidf' | 'sentence_embedding'
        setRepresentation(next)
        if (next === 'tfidf') {
          setFeatureSetId('')
          setFeatureRunId('')
        }
      }}>
        <option value="tfidf">TF-IDF · отдельная спецификация</option>
        <option value="sentence_embedding">Закреплённый набор embeddings</option>
      </select>
    </label>
    {representation === 'sentence_embedding' ? <label>ID набора признаков
      <input value={featureSetId} onChange={(event) => setFeatureSetId(event.target.value)} placeholder="UUID или единственный доступный набор" />
    </label> : null}
    {representation === 'sentence_embedding' ? <label>ID producer run признаков
      <input value={featureRunId} onChange={(event) => setFeatureRunId(event.target.value)} placeholder="опционально: точный AnalysisRun производителя" />
    </label> : null}
    <label>ID held-out отчёта LAB-01 · SEM-01
      <input
        value={recoveryReportId}
        onChange={(event) => setRecoveryReportId(event.target.value)}
        placeholder="UUID отчёта semantic_change_apd"
      />
    </label>
    <label>ID held-out отчёта LAB-01 · HMM
      <input
        value={latentStateRecoveryReportId}
        onChange={(event) => setLatentStateRecoveryReportId(event.target.value)}
        placeholder="UUID held-out отчёта hmm"
      />
    </label>
    <label>Rolling-окно, месяцев (LAB-02)
      <input
        type="number"
        min="2"
        step="1"
        value={rollingWindowMonths}
        onChange={(event) => setRollingWindowMonths(event.target.value)}
        placeholder="не задано"
      />
    </label>
    <label>Occurrences на окно (LAB-02)
      <input
        type="number"
        min="1"
        step="1"
        value={occurrenceTarget}
        onChange={(event) => setOccurrenceTarget(event.target.value)}
        placeholder="не задано"
      />
    </label>
    <small>Пустое поле оставляет соответствующую sensitivity-спецификацию unavailable; автоматического fallback нет.</small>
    <AnalysisPreflight corpusId={corpusId} runType="semantic-state-dynamics" />
    <button type="button" onClick={() => build.mutate()} disabled={build.isPending || blockedByPreflight}>
      <Play />{build.isPending ? 'Анализируем…' : 'Построить модели'}
    </button>
    {build.error ? <strong className="annotation-error">{String(build.error)}</strong> : null}
  </div>
  if (state.error && !state.data)
    return (
      <main className="state-empty hx-method-page" aria-label="Семантика и состояния">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Динамические модели ещё не рассчитаны</h1>
            <p>
              Построит конкурирующие тематические модели (NMF и LDA), проверит сдвиги слов между
              месяцами и оценит точки изменения с сохранением пустых месяцев.
            </p>
            {buildControls}
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="states" />
            <figcaption>Конкурирующие темы и скрытые состояния по календарным месяцам.</figcaption>
          </figure>
        </div>
      </main>
    )
  if (!state.data) return <main className="state-empty">Загружаем модели…</main>
  const data = state.data
  const topicReliability = data.topic_challengers.reliability
  const changeInference = data.change_points.search_aware_inference
  const stateReliability = data.conversation_states.reliability

  // Build calendar months (including calendar gaps as null!) and NMF / LDA heatmaps
  const calendarMonths =
    data.change_points.calendar_timeline && data.change_points.calendar_timeline.length > 0
      ? data.change_points.calendar_timeline.map((item) => ({
          month: item.month,
          isGap: item.status === 'calendar_gap',
        }))
      : Array.from(
          new Set(
            Object.values(data.topic_challengers.models).flatMap((m) =>
              (m.topics ?? []).flatMap((t) => t.trajectory.map((pt) => pt.month)),
            ),
          ),
        )
          .sort()
          .map((month) => ({ month, isGap: false }))

  const buildTopicMatrix = (modelKey: string) => {
    const model = data.topic_challengers.models[modelKey]
    if (!model?.topics?.length || calendarMonths.length === 0) return null
    const rows = model.topics.slice(0, 8).map((t) => t.terms.slice(0, 4).join(', '))
    const values = model.topics.slice(0, 8).map((t) => {
      const byMonth = new Map(t.trajectory.map((pt) => [pt.month, Math.round(pt.share * 100)]))
      return calendarMonths.map((cm) => (cm.isGap ? null : (byMonth.get(cm.month) ?? 0)))
    })
    return { rows, cols: calendarMonths.map((cm) => cm.month.slice(2)), values }
  }

  const nmfMat = buildTopicMatrix('nmf')
  const ldaMat = buildTopicMatrix('lda')

  return (
    <main className="state-workbench hx-method-page" aria-label="Семантика и состояния">
      <MethodPageHeader
        title="Семантика и состояния"
        lead="Меняется ли то, о чём говорят. Темы, сдвиги и скрытые состояния — конкурирующие описания, которые должен проверить человек."
        statusBadge={
          <span className="hx-chip">
            {data.resolved_dependencies?.representation ?? 'legacy_unresolved'}
            {data.temporal_scope ? ` · ${data.temporal_scope.mode}` : ''}
          </span>
        }
      />
      <div className="hx-method-body">
        <p className="hx-cap" style={{ margin: 0 }}>
          Зависимость: {data.resolved_dependencies?.representation ?? 'legacy_unresolved'}
          {data.temporal_scope
            ? ` · Временной режим: ${data.temporal_scope.mode}${data.temporal_scope.prediction_time ? ` @ ${data.temporal_scope.prediction_time}` : ''}`
            : ''}
        </p>

        {nmfMat || ldaMat ? (
          <section className="hx-fig" aria-label="Сравнение тематических моделей NMF и LDA">
            <header className="hx-fig-head">
              <h3>
                Две модели делят архив на темы по-разному (ARI:{' '}
                {data.topic_challengers.agreement?.adjusted_rand_index.toFixed(3) ?? '—'})
              </h3>
              <p className="hx-fig-sub">
                Доля темы в месяце (%). Штриховка — пустые календарные месяцы без сообщений.
              </p>
            </header>
            <div className="hx-people-grid-2">
              {nmfMat ? (
                <div className="hx-people-col">
                  <h4 style={{ margin: 0, fontSize: '15px' }}>Модель NMF</h4>
                  <InteractiveHeatmapGrid
                    rows={nmfMat.rows}
                    cols={nmfMat.cols}
                    values={nmfMat.values}
                    tone="accent"
                    formatCell={(v) => `${v}%`}
                    ariaLabel="Матрица долей тем NMF по месяцам"
                  />
                </div>
              ) : null}
              {ldaMat ? (
                <div className="hx-people-col">
                  <h4 style={{ margin: 0, fontSize: '15px' }}>Модель LDA</h4>
                  <InteractiveHeatmapGrid
                    rows={ldaMat.rows}
                    cols={ldaMat.cols}
                    values={ldaMat.values}
                    tone="pro"
                    formatCell={(v) => `${v}%`}
                    ariaLabel="Матрица долей тем LDA по месяцам"
                  />
                </div>
              ) : null}
            </div>
          </section>
        ) : null}

        <details className="hx-kit-details">
          <summary>Параметры пересчёта моделей</summary>
          <div style={{ paddingTop: '12px' }}>{buildControls}</div>
        </details>

        <section className="state-grid">
      <article><h2 className="method-heading">Тематические challengers <MethodTip tip="topicChallengers" /></h2>{Object.entries(data.topic_challengers.models).map(([name, model]) => <div key={name}><strong>{name.toUpperCase()}</strong><span>{model.status} · {model.topic_count ?? model.reason}</span></div>)}
        <p>ARI: {data.topic_challengers.agreement?.adjusted_rand_index.toFixed(3) ?? '—'} · disagreement = uncertainty</p>
        {topicReliability ? <>
          <small>reliability {topicReliability.status} · fits {topicReliability.coverage.successful_fits}/{topicReliability.coverage.requested_fits} · block bootstrap {topicReliability.bootstrap_stability.status}</small>
          <small>k sensitivity {topicReliability.topic_count_sensitivity.status} · preprocessing sensitivity {topicReliability.preprocessing_sensitivity.status}</small>
          <small>scientific {topicReliability.scientific_status}: {topicReliability.scientific_reason}</small>
        </> : null}</article>
      <article className="state-wide"><h2 className="method-heading">Семантическое изменение <MethodTip tip="semanticChange" /></h2><small>{data.semantic_change.representation ?? data.semantic_change.status}{data.semantic_change.representation_role ? ` · ${data.semantic_change.representation_role}` : ''}</small>
        {data.semantic_change.window_policy ? <small>baseline {data.semantic_change.window_policy.version} · {data.semantic_change.window_policy.policy}</small> : null}
        {data.semantic_change.occurrence_level_change ? <small>occurrence-level {data.semantic_change.occurrence_level_change.status}: {data.semantic_change.occurrence_level_change.reason}</small> : null}
        {data.semantic_change.eligibility_policy ? <small>
          scientific eligibility {data.semantic_change.eligibility_policy.status} · requires {data.semantic_change.eligibility_policy.required_contract}
          {data.semantic_change.eligibility_policy.status === 'available'
            ? ` · minima ${Object.entries(data.semantic_change.eligibility_policy.thresholds).map(([key, value]) => `${key}=${value}`).join(', ')}`
            : ''}
        </small> : null}
        {data.semantic_change.boundary_family ? <small>
          window family {data.semantic_change.boundary_family.version}
          {' · '}hash {data.semantic_change.boundary_family.content_hash.slice(0, 12)}…
          {' · '}automatic fallback {data.semantic_change.boundary_family.automatic_fallback ? 'enabled' : 'forbidden'}
        </small> : null}
        {Object.entries(data.semantic_change.sensitivity_specifications ?? {}).map(([name, sensitivity]) => <div key={`semantic-sensitivity:${name}`}>
          <strong>{name}</strong>
          <span>
            {sensitivity.status} · scientific {sensitivity.scientific_status ?? 'unavailable'}
            {' · '}windows {sensitivity.window_inventory?.length ?? 0}
            {' · '}comparisons {sensitivity.comparisons?.length ?? 0}
            {sensitivity.realized_boundary_manifest_hash ? ` · boundary ${sensitivity.realized_boundary_manifest_hash.slice(0, 12)}…` : ''}
          </span>
          {sensitivity.reason ? <small>{sensitivity.reason}</small> : null}
        </div>)}
        {data.semantic_change.hypothesis_family ? <small>{data.semantic_change.descriptive_only ? 'descriptive discovery only' : 'inferential'} · family {data.semantic_change.hypothesis_family.test_universe.length} · {data.semantic_change.hypothesis_family.correction.method} · inference {data.semantic_change.inference_status ?? 'unknown'}</small> : null}
        {data.semantic_change.inference_reason ? <small>{data.semantic_change.inference_reason}</small> : null}
        {(data.semantic_change.comparisons ?? []).slice(0, 8).map((comparison) => <div key={`${comparison.conversation_id}:${comparison.left.month}:${comparison.right.month}`}>
          <strong>{comparison.left.month} → {comparison.right.month}</strong>
          <span>descriptive {comparison.status} · scientific {comparison.scientific_status ?? 'legacy_unknown'} · coverage {comparison.left.coverage.status}/{comparison.right.coverage.status}{comparison.terms[0]?.average_pairwise_cosine_distance != null ? ` · top ${comparison.terms[0].term} APD ${comparison.terms[0].average_pairwise_cosine_distance.toFixed(3)}` : ''}</span>
          {comparison.scientific_reason ? <small>{comparison.scientific_reason}</small> : null}
        </div>)}
        {(data.semantic_change.comparisons ?? []).length === 0
          ? data.semantic_change.terms.slice(0, 8).map((item) => <div key={item.term}><strong>{item.term}</strong><span>{item.average_pairwise_cosine_distance.toFixed(3)}</span></div>)
          : null}
      </article>
      <article><h2 className="method-heading">Кандидаты точек изменения <MethodTip tip="changePoints" /></h2>
        {data.change_points.hypothesis_family ? <small>{data.change_points.descriptive_only ? 'descriptive discovery only' : 'inferential'} · family {data.change_points.hypothesis_family.test_universe.length} · {data.change_points.hypothesis_family.correction.method} · inference {data.change_points.inference_status ?? 'unknown'}</small> : null}
        {data.change_points.inference_reason ? <small>{data.change_points.inference_reason}</small> : null}
        {data.change_points.calendar_timeline ? <small>calendar gaps {data.change_points.calendar_timeline.filter((item) => item.status === 'calendar_gap').length} · gaps are retained, never compressed</small> : null}
        {changeInference ? <small>search-aware null · {changeInference.available_tests}/{changeInference.family_size} tests available · correction {changeInference.correction_status}</small> : null}
        {changeInference?.tests.slice(0, 6).map((item) => <div key={item.member_id}>
          <strong>{item.label}</strong>
          <span>{item.decision}{item.adjusted_p != null ? ` · adjusted p ${item.adjusted_p.toFixed(3)}` : ''}{item.observed ? ` · |Δmean| ${item.observed.absolute_mean_shift.toFixed(3)}` : ''}</span>
          {item.scientific_change_claim ? <small>scientific claim {item.scientific_change_claim.status}: {item.scientific_change_claim.reason}</small> : null}
        </div>)}
        {data.change_points.message_activity.map((item) => <div key={item.method}><strong>{item.month}</strong><span>{item.method} · {item.score.toFixed(3)}</span></div>)}</article>
      <article><h2 className="method-heading">Hard-EM latent-state diagnostic <MethodTip tip="latentStates" /></h2><small>{data.conversation_states.status} · {data.conversation_states.inference_mode ?? 'legacy inference'} · {data.conversation_states.predictive_eligible ? 'as-of eligible' : 'retrospective only'}</small>
        {data.conversation_states.fit_eligibility ? <small>
          scientific {data.conversation_states.fit_eligibility.scientific_eligibility.status}
          {' · '}recovery {data.conversation_states.fit_eligibility.recovery_eligibility.status}
        </small> : null}
        {data.conversation_states.scientific_state_estimates ? <small>
          scientific state estimates {data.conversation_states.scientific_state_estimates.status}
          {data.conversation_states.scientific_state_estimates.reason
            ? `: ${data.conversation_states.scientific_state_estimates.reason}`
            : ''}
        </small> : null}
        {stateReliability ? <>
          <small>1/2/3-state reliability {stateReliability.status} · held-out {stateReliability.held_out_policy.status} · future rows in fit {stateReliability.held_out_policy.future_rows_allowed_in_fit ? 'allowed' : 'forbidden'}</small>
          {Object.entries(stateReliability.models).map(([stateCount, model]) => <div key={`state-reliability-${stateCount}`}>
            <strong>{stateCount} state{stateCount === '1' ? '' : 's'} · {model.role}</strong>
            <span>{model.status}{model.held_out_likelihood?.mean_log_likelihood_per_time_point != null ? ` · held-out mean LL ${model.held_out_likelihood.mean_log_likelihood_per_time_point.toFixed(3)}` : ''}{model.information_criteria?.bic != null ? ` · BIC ${model.information_criteria.bic.toFixed(1)}` : ''}{model.bootstrap_stability?.mean_aligned_assignment_agreement != null ? ` · aligned bootstrap ${model.bootstrap_stability.mean_aligned_assignment_agreement.toFixed(3)}` : ''}</span>
          </div>)}
        </> : null}
        {data.conversation_states.sequence?.map((item) => <div key={item.month}><strong>{item.month}</strong><span>{item.state}</span></div>)}</article>
      <article className="state-wide"><h2 className="method-heading">Темы и траектории <MethodTip tip="topicTrajectories" /></h2>
        {Object.entries(data.topic_challengers.models).flatMap(([method, model]) =>
          (model.topics ?? []).map((topic) => <div key={`${method}:${topic.topic_id}`}>
            <strong>{method.toUpperCase()} #{topic.topic_id} · {topic.terms.join(' · ')}</strong>
            <span>{topic.trajectory.map((point) => `${point.month}: ${(point.share * 100).toFixed(0)}%`).join(' | ')}</span>
          </div>),
        )}
      </article>
      <article className="state-wide"><h2 className="method-heading">HMM diagnostics <MethodTip tip="hmmDiagnostics" /></h2>
        <pre>{JSON.stringify({ features: data.conversation_states.features, transition_matrix: data.conversation_states.transition_matrix, state_means_standardized: data.conversation_states.state_means_standardized, fit_eligibility: data.conversation_states.fit_eligibility, reliability: data.conversation_states.reliability }, null, 2)}</pre>
      </article>
    </section>
    <p className="hx-cap">{data.guardrail}</p>
    <ArtifactDetails value={data} />
    </div>
  </main>
  )
}
