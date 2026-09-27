import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Calculator, Play } from 'lucide-react'

import { buildStatisticalSynthesis, fetchStatisticalSynthesis } from '../api/client'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { MethodTip } from './MethodTip'

export function StatisticalSynthesisWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({ queryKey: ['statistical-synthesis', corpusId], queryFn: () => fetchStatisticalSynthesis(corpusId), retry: false })
  const build = useMutation({ mutationFn: () => buildStatisticalSynthesis(corpusId), onSuccess: () => client.invalidateQueries({ queryKey: ['statistical-synthesis', corpusId] }) })
  if (query.error && !query.data) return <main className="statistics-empty" aria-label="Статистический синтез"><Calculator /><h1>Статистический синтез ещё не рассчитан</h1><AnalysisPreflight corpusId={corpusId} runType="statistical-synthesis" /><button type="button" onClick={() => build.mutate()}><Play />Рассчитать модели</button></main>
  if (!query.data) return <main className="statistics-empty">Загружаем статистику…</main>
  const data = query.data
  return <main className="statistics-workbench" aria-label="Статистический синтез">
    <header><span>PROVISIONAL · ASSOCIATIONAL</span><h1>Null-модели и иерархическая статистика</h1><p>{data.guardrail}</p></header>
    <section className="statistics-grid">
      <article><h2 className="method-heading">Перестановочные проверки диад <MethodTip tip="permutationTests" /></h2><small>{data.null_models.status} · {data.null_models.null ?? 'null model unavailable'}</small>
        {data.null_models.reason ? <small>{data.null_models.reason}</small> : null}
        {data.null_models.hypothesis_family ? <small>
          family {data.null_models.family_size ?? data.null_models.hypothesis_family.test_universe.length}
          {' · '}{data.null_models.hypothesis_family.correction.method}
          {' · '}planned B {data.null_models.hypothesis_family.monte_carlo.execution_draws ?? 'unavailable'}
          {' · '}p-min {data.null_models.minimum_attainable_p?.toFixed(5) ?? '—'}
        </small> : null}
        {typeof data.null_models.accepted_draws === 'number' ? <small>
          valid {data.null_models.accepted_draws} · distinct {data.null_models.distinct_worlds ?? '—'}
          {' · '}duplicates {data.null_models.duplicate_draws ?? '—'}
          {' · '}rejected {data.null_models.rejected_proposals ?? '—'}
        </small> : null}
        {data.null_models.tests?.slice(0, 12).map((item) => <div key={`${item.source_id}:${item.target_id}`}><strong>{item.source_id.slice(0, 6)} → {item.target_id.slice(0, 6)}</strong><span>n {item.event_count ?? '—'} / exposure {item.opportunity_exposure ?? '—'} · z {item.z_score?.toFixed(2) ?? '—'} · raw p {typeof item.raw_p === 'number' ? item.raw_p.toFixed(3) : '—'} · {item.correction ?? 'adjusted'} p {typeof item.adjusted_p === 'number' ? item.adjusted_p.toFixed(3) : '—'}</span></div>)}</article>
      <article><h2 className="method-heading">Иерархическая reply-модель <MethodTip tip="hierarchicalModel" /></h2><small>{data.hierarchical_reply_model.status} · n={data.hierarchical_reply_model.sample_size ?? '—'}</small>
        {Object.entries(data.hierarchical_reply_model.fixed_effects ?? {}).map(([name, value]) => <div key={name}><strong>{name}</strong><span>OR {value.odds_ratio.toFixed(3)}</span></div>)}
        {data.hierarchical_reply_model.reason ? <p>{data.hierarchical_reply_model.reason}</p> : null}</article>
      <article><h2 className="method-heading">Participant random intercepts <MethodTip tip="randomIntercepts" /></h2>{Object.entries(data.hierarchical_reply_model.participant_random_intercepts ?? {}).map(([id, value]) => <div key={id}><strong>{id.slice(0, 8)}</strong><span>{value.toFixed(3)}</span></div>)}</article>
      <article><h2 className="method-heading">Conversation random intercepts <MethodTip tip="randomIntercepts" /></h2>{Object.entries(data.hierarchical_reply_model.conversation_random_intercepts ?? {}).map(([id, value]) => <div key={id}><strong>{id.slice(0, 8)}</strong><span>{value.toFixed(3)}</span></div>)}
        <p>{data.hierarchical_reply_model.controls?.join(' · ')}</p></article>
    </section>
    <ArtifactDetails value={data} />
  </main>
}
