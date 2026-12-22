import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Calculator, Play } from 'lucide-react'

import { buildStatisticalSynthesis, fetchStatisticalSynthesis } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { MethodTip } from './MethodTip'

export function StatisticalSynthesisWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({ queryKey: ['statistical-synthesis', corpusId], queryFn: () => fetchStatisticalSynthesis(corpusId), retry: false })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'statistical-synthesis' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({ mutationFn: () => buildStatisticalSynthesis(corpusId), onSuccess: () => client.invalidateQueries({ queryKey: ['statistical-synthesis', corpusId] }) })
  if (query.error && !query.data) return <main className="statistics-empty" aria-label="Статистический синтез"><Calculator /><h1>Статистический синтез ещё не рассчитан</h1><AnalysisPreflight corpusId={corpusId} runType="statistical-synthesis" /><button type="button" onClick={() => build.mutate()} disabled={build.isPending || blockedByPreflight}><Play />{build.isPending ? 'Рассчитываем…' : 'Рассчитать модели'}</button></main>
  if (!query.data) return <main className="statistics-empty">Загружаем статистику…</main>
  const data = query.data
  const currentReplyModel = data.regularized_group_effects_reply_model
  const legacyReplyModel = data.hierarchical_reply_model
  const replyModel = currentReplyModel ?? legacyReplyModel
  if (!replyModel) return <main className="statistics-empty">Версия статистического результата не поддерживается интерфейсом.</main>
  const participantOffsets: Record<string, number> = currentReplyModel?.participant_group_offsets
    ?? legacyReplyModel?.participant_random_intercepts
    ?? {}
  const conversationOffsets: Record<string, number> = currentReplyModel?.conversation_group_offsets
    ?? legacyReplyModel?.conversation_random_intercepts
    ?? {}
  return <main className="statistics-workbench" aria-label="Статистический синтез">
    <header><span>PROVISIONAL · ASSOCIATIONAL</span><h1>Null-модели и regularized group effects</h1><p>{data.guardrail}</p></header>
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
      <article><h2 className="method-heading">Regularized group-effects reply MAP <MethodTip tip="hierarchicalModel" /></h2><small>{replyModel.status} · n={replyModel.sample_size ?? '—'}</small>
        {currentReplyModel?.fit_eligibility ? <small>
          scientific {currentReplyModel.fit_eligibility.scientific_eligibility.status}
          {' · '}recovery {currentReplyModel.fit_eligibility.recovery_eligibility.status}
        </small> : null}
        {Object.entries(replyModel.fixed_effects ?? {}).map(([name, value]) => <div key={name}><strong>{name}</strong><span>OR {value.odds_ratio.toFixed(3)}</span></div>)}
        {replyModel.reason ? <p>{replyModel.reason}</p> : null}</article>
      <article><h2 className="method-heading">Participant group offsets <MethodTip tip="randomIntercepts" /></h2>{Object.entries(participantOffsets).map(([id, value]) => <div key={id}><strong>{id.slice(0, 8)}</strong><span>{value.toFixed(3)}</span></div>)}</article>
      <article><h2 className="method-heading">Conversation group offsets <MethodTip tip="randomIntercepts" /></h2>{Object.entries(conversationOffsets).map(([id, value]) => <div key={id}><strong>{id.slice(0, 8)}</strong><span>{value.toFixed(3)}</span></div>)}
        <p>{replyModel.controls?.join(' · ')}</p></article>
    </section>
    <ArtifactDetails value={data} />
  </main>
}
