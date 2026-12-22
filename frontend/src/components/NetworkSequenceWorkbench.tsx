import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useState } from 'react'

import { buildNetworkSequence, fetchNetworkSequence } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { DotCiForestChart, InteractiveHeatmapGrid } from './charts/D3ScientificCharts'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { MethodTip } from './MethodTip'

export function NetworkSequenceWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const [snapshotId, setSnapshotId] = useState('')
  const [segmentationRunId, setSegmentationRunId] = useState('')
  const query = useQuery({ queryKey: ['network-sequence', corpusId], queryFn: () => fetchNetworkSequence(corpusId), retry: false })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'network-sequence-dynamics' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildNetworkSequence(corpusId, {
      ...(snapshotId.trim() ? { snapshot_id: snapshotId.trim() } : {}),
      ...(segmentationRunId.trim() ? { segmentation_run_id: segmentationRunId.trim() } : {}),
    }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['network-sequence', corpusId] }),
  })
  const buildControls = <div className="semantic-build-controls">
    <label>ID снимка
      <input value={snapshotId} onChange={(event) => setSnapshotId(event.target.value)} placeholder="опционально: точный CorpusSnapshot" />
    </label>
    <label>ID segmentation run
      <input value={segmentationRunId} onChange={(event) => setSegmentationRunId(event.target.value)} placeholder="опционально: точная версия сегментации" />
    </label>
    <AnalysisPreflight corpusId={corpusId} runType="network-sequence-dynamics" />
    <button type="button" onClick={() => build.mutate()} disabled={build.isPending || blockedByPreflight}><Play />{build.isPending ? 'Строим…' : 'Построить модели'}</button>
  </div>
  if (query.error && !query.data)
    return (
      <main className="network-empty hx-method-page" aria-label="Сети и последовательности">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Сетевые модели ещё не рассчитаны</h1>
            <p>
              Построит многослойные сообщества, матрицу переходов диалоговых актов и проверку
              мотивов против случайного выбора.
            </p>
            {buildControls}
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="networks" />
            <figcaption>Слои общения, переходы речевых актов и мотивы против случайного выбора.</figcaption>
          </figure>
        </div>
      </main>
    )
  if (!query.data) return <main className="network-empty">Загружаем сетевые модели…</main>
  const data = query.data
  const currentExcitation = data.excitation_moment_baseline
  const excitation = currentExcitation ?? data.hawkes
  const lineage = data.multilayer_communities.community_lineage
  const receiverGof = data.receiver_choice_gof
  const sequenceTests = Object.values(data.dialogue_sequences.held_out_tests ?? {})
  if (!excitation)
    return (
      <main className="network-empty">Версия сетевого результата не поддерживается интерфейсом.</main>
    )

  // Build Dialogue Act Transition Matrix from dialogue_sequences.transitions
  const actNames = Array.from(
    new Set(data.dialogue_sequences.transitions.flatMap((tr) => [tr.from, tr.to])),
  ).slice(0, 7)
  const actMatrix = actNames.map((r) =>
    actNames.map((c) => {
      const found = data.dialogue_sequences.transitions.find((tr) => tr.from === r && tr.to === c)
      return found ? found.count : 0
    }),
  )

  const gofRows = receiverGof
    ? Object.entries(receiverGof.metrics)
        .filter(([, item]) => item.status !== 'unavailable' && typeof item.standardized_departure === 'number')
        .map(([name, item]) => ({
          id: name,
          label: name,
          sublabel: `${item.observed ?? '—'} vs ${typeof item.null_mean === 'number' ? item.null_mean.toFixed(1) : '—'}`,
          value: item.standardized_departure ?? 0,
          valueText: `${(item.standardized_departure ?? 0) >= 0 ? '+' : ''}${(item.standardized_departure ?? 0).toFixed(2)}`,
          tone: 'ink' as const,
          detail: typeof item.adjusted_p === 'number' ? `adj p = ${item.adjusted_p.toFixed(3)}` : undefined,
        }))
    : []

  return (
    <main className="network-workbench hx-method-page" aria-label="Сети и последовательности">
      <MethodPageHeader
        title="Сети и последовательности"
        lead="Кто с кем чаще общается и что обычно идёт за чем. Структура не означает влияния или коалиции."
        statusBadge={
          <span className="hx-chip">
            PROVISIONAL · ASSOCIATIONAL
            {data.segmentation_dependency ? ` · seg ${data.segmentation_dependency.run_id.slice(0, 8)}…` : ''}
          </span>
        }
      />

      <div className="hx-method-body">
        {data.segmentation_dependency ? (
          <p className="hx-cap" style={{ margin: 0 }}>
            segmentation {data.segmentation_dependency.run_id.slice(0, 8)}… ·{' '}
            {data.segmentation_dependency.algorithm}
          </p>
        ) : null}

        {actNames.length >= 2 ? (
          <section className="hx-fig" aria-label="Матрица переходов диалоговых актов">
            <header className="hx-fig-head">
              <h3>Матрица переходов речевых актов (строка → столбец)</h3>
              <p className="hx-fig-sub">
                Что сказали сначала (строка) и какой акт пришёл в ответ (столбец).
              </p>
            </header>
            <InteractiveHeatmapGrid
              rows={actNames}
              cols={actNames}
              values={actMatrix}
              ariaLabel="Переходы между типами диалоговых актов"
            />
          </section>
        ) : null}

        {gofRows.length > 0 ? (
          <section className="hx-fig" aria-label="Отклонение сети от случайного выбора">
            <header className="hx-fig-head">
              <h3>Проверка структуры против случайного выбора адресата (z-отклонение)</h3>
              <p className="hx-fig-sub">
                Ноль — ровно как при случайном выборе. Наведите на строку для p-значения с поправкой Холма.
              </p>
            </header>
            <DotCiForestChart
              rows={gofRows}
              minValue={-3.5}
              maxValue={3.5}
              zeroValue={0}
              solidWithoutCi={true}
              axisTicks={[
                { value: -2, label: '−2σ' },
                { value: 0, label: '0' },
                { value: 2, label: '+2σ' },
              ]}
              ariaLabel="Стандартизованные отклонения сетевых характеристик от null-модели"
            />
          </section>
        ) : null}

        <details className="hx-kit-details">
          <summary>Параметры пересчёта сетевых моделей</summary>
          <div style={{ paddingTop: '12px' }}>{buildControls}</div>
        </details>

        <section className="network-grid">
      <article><h2 className="method-heading">Слои сообществ <MethodTip tip="networkLayers" /></h2>{Object.entries(data.multilayer_communities.layers).map(([name, layer]) => <div key={name}><strong>{name}</strong><span>{layer.status} · {layer.communities.length}</span></div>)}</article>
      <article><h2 className="method-heading">Exponential excitation moment baseline <MethodTip tip="hawkes" /></h2><div><strong>{excitation.status}</strong><span>{excitation.method ?? excitation.reason}</span></div>
        {currentExcitation?.fit_eligibility ? <small>
          scientific {currentExcitation.fit_eligibility.scientific_eligibility.status}
          {' · '}recovery {currentExcitation.fit_eligibility.recovery_eligibility.status}
        </small> : null}
        <p>moment-matrix spectral radius: {excitation.spectral_radius?.toFixed(3) ?? '—'}</p></article>
      <article><h2 className="method-heading">Мотивы против null <MethodTip tip="motifs" /></h2><small>{data.network_motifs.status} · {data.network_motifs.method ?? 'null model unavailable'}</small>
        {data.network_motifs.reason ? <small>{data.network_motifs.reason}</small> : null}
        {data.network_motifs.hypothesis_family ? <small>family {data.network_motifs.family_size ?? data.network_motifs.hypothesis_family.test_universe.length} · {data.network_motifs.hypothesis_family.correction.method} · planned B {data.network_motifs.hypothesis_family.monte_carlo.execution_draws ?? 'unavailable'} · p-min {data.network_motifs.minimum_attainable_p?.toFixed(5) ?? '—'}</small> : null}
        {typeof data.network_motifs.accepted_draws === 'number' ? <small>valid {data.network_motifs.accepted_draws} · distinct {data.network_motifs.distinct_worlds ?? '—'} · duplicates {data.network_motifs.duplicate_draws ?? '—'}</small> : null}
        {Object.entries(data.network_motifs.motifs).map(([name, item]) => <div key={name}><strong>{name}</strong><span>{item.status === 'unavailable' ? item.reason : `${item.observed ?? '—'} vs ${typeof item.null_mean === 'number' ? item.null_mean.toFixed(2) : '—'} ± ${typeof item.null_sd === 'number' ? item.null_sd.toFixed(2) : '—'} · z ${item.z_score?.toFixed(2) ?? '—'} · raw p ${typeof item.raw_p === 'number' ? item.raw_p.toFixed(3) : '—'} · ${item.correction ?? 'adjusted'} p ${typeof item.adjusted_p === 'number' ? item.adjusted_p.toFixed(3) : '—'}`}</span></div>)}</article>
      {receiverGof ? <article><h2>Условный receiver-choice GOF</h2><small>{receiverGof.status} · {receiverGof.method} · scientific {receiverGof.scientific_status}</small>
        {Object.entries(receiverGof.metrics).map(([name, item]) => <div key={name}><strong>{name}</strong><span>{item.status === 'unavailable' ? item.reason : `${item.observed ?? '—'} vs ${typeof item.null_mean === 'number' ? item.null_mean.toFixed(2) : '—'} · z ${item.standardized_departure?.toFixed(2) ?? '—'} · raw p ${typeof item.raw_p === 'number' ? item.raw_p.toFixed(3) : '—'} · ${item.correction ?? 'adjusted'} p ${typeof item.adjusted_p === 'number' ? item.adjusted_p.toFixed(3) : '—'}`}</span></div>)}
        <small>temporal GOF {receiverGof.temporal_gof.status} · {receiverGof.temporal_gof.reason}</small></article> : null}
      <article><h2 className="method-heading">Последовательности актов <MethodTip tip="sequences" /></h2>
        {data.dialogue_sequences.hypothesis_family ? <small>{data.dialogue_sequences.descriptive_only ? 'descriptive discovery only' : 'inferential'} · family {data.dialogue_sequences.hypothesis_family.test_universe.length} · {data.dialogue_sequences.hypothesis_family.correction.method} · inference {data.dialogue_sequences.inference_status ?? 'unknown'}</small> : null}
        {data.dialogue_sequences.inference_reason ? <small>{data.dialogue_sequences.inference_reason}</small> : null}
        {data.dialogue_sequences.episode_eligibility ? <small>eligible episodes {data.dialogue_sequences.episode_eligibility.eligible_complete_episode_count} · development {data.dialogue_sequences.episode_eligibility.development_episode_count} · held-out {data.dialogue_sequences.episode_eligibility.held_out_episode_count}</small> : null}
        {data.dialogue_sequences.primary_null ? <small>primary null {data.dialogue_sequences.primary_null.method} · Markov {data.dialogue_sequences.markov_specification?.role ?? 'unavailable'}</small> : null}
        {data.dialogue_sequences.frequent_patterns.slice(0, 8).map((item) => <div key={item.sequence.join(':')}><strong>{item.sequence.join(' → ')}</strong><span>count {item.count} · support {typeof item.support === 'number' ? item.support.toFixed(3) : '—'}</span></div>)}
        {sequenceTests.slice(0, 6).map((item) => <div key={item.sequence.join(':')}><strong>held-out {item.sequence.join(' → ')}</strong><span>support {item.support?.toFixed(3) ?? '—'} ({item.support_episode_count}/{item.eligible_episode_count}) · confidence {item.confidence?.toFixed(3) ?? '—'} · lift {item.lift?.toFixed(3) ?? '—'} · expected {item.expected_support_episode_count.toFixed(2)} · z {item.standardized_departure?.toFixed(2) ?? '—'} · adjusted p {item.adjusted_p.toFixed(3)}</span></div>)}
        {data.dialogue_sequences.outcome_association ? <small>outcome association {data.dialogue_sequences.outcome_association.status} · {data.dialogue_sequences.outcome_association.reason}</small> : null}</article>
      <article><h2 className="method-heading">Динамика interaction-сообществ <MethodTip tip="dynamicCommunities" /></h2>{data.multilayer_communities.dynamic_interaction.map((item) => <div key={item.month}><strong>{item.month}</strong><span>{item.status} · {item.communities?.length ?? item.reason}</span></div>)}</article>
      {lineage ? <article><h2>Линии interaction-сообществ</h2><small>{lineage.status} · scientific {lineage.scientific_status} · {lineage.method ?? 'method unavailable'}</small>
        {lineage.threshold_calibration ? <small>threshold calibration {lineage.threshold_calibration.status} · {lineage.threshold_calibration.status === 'bound' ? `${lineage.threshold_calibration.overlap_metric} ≥ ${lineage.threshold_calibration.minimum_overlap_fraction}` : lineage.threshold_calibration.reason}</small> : null}
        {lineage.resolution_sensitivity ? <small>resolution sensitivity {lineage.resolution_sensitivity.status} · {lineage.resolution_sensitivity.status === 'bound' ? `selected ${lineage.resolution_sensitivity.selected_resolution} · checked ${lineage.resolution_sensitivity.evaluated_resolutions?.join(', ')}` : lineage.resolution_sensitivity.reason}</small> : null}
        {lineage.transitions.map((item) => <div key={`${item.from_month}:${item.to_month}`}><strong>{item.from_month} → {item.to_month}</strong><span>{item.status === 'unavailable' ? item.reason : `VI ${item.diagnostics?.variation_of_information?.toFixed(3) ?? '—'} · overlap ${item.diagnostics?.hungarian_overlap_fraction_of_shared_actors?.toFixed(3) ?? '—'} · shared ${item.diagnostics?.shared_actor_count ?? '—'}`}</span></div>)}
        <small>events {lineage.events.length} · ambiguous {lineage.events.filter((item) => item.type === 'ambiguous_lineage').length} · {lineage.interpretation}</small></article> : null}
      <article><h2 className="method-heading">Недоступные слои <MethodTip tip="unavailableLayers" /></h2><div><strong>knowledge flow</strong><span>{data.multilayer_communities.knowledge_flow.reason}</span></div>
        {data.multilayer_communities.stance ? <div><strong>stance</strong><span>{data.multilayer_communities.stance.reason}</span></div> : null}</article>
      <article><h2 className="method-heading">Переходы диалоговых актов <MethodTip tip="sequences" /></h2>{data.dialogue_sequences.transitions.slice(0, 12).map((item) => <div key={`${item.from}:${item.to}`}><strong>{item.from} → {item.to}</strong><span>{item.count}</span></div>)}</article>
    </section>
    <p className="hx-cap">{data.guardrail}</p>
    <ArtifactDetails value={data} />
    </div>
  </main>
  )
}
