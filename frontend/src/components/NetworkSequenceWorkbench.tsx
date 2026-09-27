import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Network, Play } from 'lucide-react'

import { buildNetworkSequence, fetchNetworkSequence } from '../api/client'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { MethodTip } from './MethodTip'

export function NetworkSequenceWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({ queryKey: ['network-sequence', corpusId], queryFn: () => fetchNetworkSequence(corpusId), retry: false })
  const build = useMutation({ mutationFn: () => buildNetworkSequence(corpusId), onSuccess: () => client.invalidateQueries({ queryKey: ['network-sequence', corpusId] }) })
  if (query.error && !query.data) return <main className="network-empty" aria-label="Сети и последовательности"><Network /><h1>Сетевые модели ещё не рассчитаны</h1><AnalysisPreflight corpusId={corpusId} runType="network-sequence-dynamics" /><button type="button" onClick={() => build.mutate()}><Play />Построить модели</button></main>
  if (!query.data) return <main className="network-empty">Загружаем сетевые модели…</main>
  const data = query.data
  const currentExcitation = data.excitation_moment_baseline
  const excitation = currentExcitation ?? data.hawkes
  if (!excitation) return <main className="network-empty">Версия сетевого результата не поддерживается интерфейсом.</main>
  return <main className="network-workbench" aria-label="Сети и последовательности">
    <header><span>PROVISIONAL · ASSOCIATIONAL</span><h1>Сети и последовательности</h1><p>{data.guardrail}</p></header>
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
      <article><h2 className="method-heading">Последовательности актов <MethodTip tip="sequences" /></h2>
        {data.dialogue_sequences.hypothesis_family ? <small>{data.dialogue_sequences.descriptive_only ? 'descriptive discovery only' : 'inferential'} · family {data.dialogue_sequences.hypothesis_family.test_universe.length} · {data.dialogue_sequences.hypothesis_family.correction.method} · inference {data.dialogue_sequences.inference_status ?? 'unknown'}</small> : null}
        {data.dialogue_sequences.inference_reason ? <small>{data.dialogue_sequences.inference_reason}</small> : null}
        {data.dialogue_sequences.frequent_patterns.slice(0, 8).map((item) => <div key={item.sequence.join(':')}><strong>{item.sequence.join(' → ')}</strong><span>{item.count}</span></div>)}</article>
      <article><h2 className="method-heading">Динамика interaction-сообществ <MethodTip tip="dynamicCommunities" /></h2>{data.multilayer_communities.dynamic_interaction.map((item) => <div key={item.month}><strong>{item.month}</strong><span>{item.status} · {item.communities?.length ?? item.reason}</span></div>)}</article>
      <article><h2 className="method-heading">Недоступные слои <MethodTip tip="unavailableLayers" /></h2><div><strong>knowledge flow</strong><span>{data.multilayer_communities.knowledge_flow.reason}</span></div>
        {data.multilayer_communities.stance ? <div><strong>stance</strong><span>{data.multilayer_communities.stance.reason}</span></div> : null}</article>
      <article><h2 className="method-heading">Переходы диалоговых актов <MethodTip tip="sequences" /></h2>{data.dialogue_sequences.transitions.slice(0, 12).map((item) => <div key={`${item.from}:${item.to}`}><strong>{item.from} → {item.to}</strong><span>{item.count}</span></div>)}</article>
    </section>
    <ArtifactDetails value={data} />
  </main>
}
