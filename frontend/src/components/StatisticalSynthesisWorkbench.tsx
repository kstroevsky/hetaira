import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'

import { buildStatisticalSynthesis, fetchStatisticalSynthesis } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { DotCiForestChart } from './charts/D3ScientificCharts'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { MethodTip } from './MethodTip'

export function StatisticalSynthesisWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['statistical-synthesis', corpusId],
    queryFn: () => fetchStatisticalSynthesis(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'statistical-synthesis' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildStatisticalSynthesis(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['statistical-synthesis', corpusId] }),
  })
  if (query.error && !query.data)
    return (
      <main className="statistics-empty hx-method-page" aria-label="Статистический синтез">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Статистический синтез ещё не рассчитан</h1>
            <p>
              Сопоставит наблюдаемые обмены со случайными перестановками и покажет, какие признаки
              связаны с получением ответа — без причинных заявлений.
            </p>
            <button
              type="button"
              className="primary-btn"
              onClick={() => build.mutate()}
              disabled={build.isPending || blockedByPreflight}
            >
              <Play size={15} /> {build.isPending ? 'Рассчитываем…' : 'Рассчитать модели'}
            </button>
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="statistics" />
            <figcaption>Шансы получения ответа и поправки на участников относительно нуля.</figcaption>
          </figure>
        </div>
        <div className="hx-method-body">
          <AnalysisPreflight corpusId={corpusId} runType="statistical-synthesis" />
        </div>
      </main>
    )
  if (!query.data) return <main className="statistics-empty">Загружаем статистику…</main>
  const data = query.data
  const currentReplyModel = data.regularized_group_effects_reply_model
  const legacyReplyModel = data.hierarchical_reply_model
  const replyModel = currentReplyModel ?? legacyReplyModel
  if (!replyModel)
    return (
      <main className="statistics-empty">
        Версия статистического результата не поддерживается интерфейсом.
      </main>
    )
  const participantOffsets: Record<string, number> =
    currentReplyModel?.participant_group_offsets ??
    legacyReplyModel?.participant_random_intercepts ??
    {}
  const conversationOffsets: Record<string, number> =
    currentReplyModel?.conversation_group_offsets ??
    legacyReplyModel?.conversation_random_intercepts ??
    {}

  const fixedRows = Object.entries(replyModel.fixed_effects ?? {}).map(([name, val]) => ({
    id: name,
    label: name,
    value: Math.log2(Math.max(0.05, val.odds_ratio)),
    valueText: `× ${val.odds_ratio.toFixed(2)}`,
    tone: 'accent' as const,
  }))

  const participantOffsetRows = Object.entries(participantOffsets)
    .sort((a, b) => b[1] - a[1])
    .map(([id, value]) => ({
      id,
      label: id.slice(0, 8),
      value,
      valueText: `${value >= 0 ? '+' : ''}${value.toFixed(3)}`,
      tone: (value >= 0 ? 'accent' : 'muted') as 'accent' | 'muted',
    }))

  return (
    <main className="statistics-workbench hx-method-page" aria-label="Статистический синтез">
      <MethodPageHeader
        title="Статистика"
        lead="Отличается ли наблюдаемое от случайного и что связано с получением ответа. Это условные связи, не влияние и не причины."
        statusBadge={<span className="hx-chip">PROVISIONAL · ASSOCIATIONAL</span>}
        actions={
          <button
            type="button"
            className="secondary-small"
            onClick={() => build.mutate()}
            disabled={build.isPending || blockedByPreflight}
          >
            <Play size={14} /> {build.isPending ? 'Пересчитываем…' : 'Пересчитать'}
          </button>
        }
      />

      <div className="hx-method-body">
        {fixedRows.length > 0 ? (
          <section className="hx-fig" aria-label="Условные связи получения ответа">
            <header className="hx-fig-head">
              <h3>Что связано с получением ответа (n = {replyModel.sample_size ?? '—'})</h3>
              <p className="hx-fig-sub">
                Во сколько раз меняются шансы получить ответ. Кружки пустые: доверительных интервалов
                у MAP-оценки нет, это диагностика.
              </p>
            </header>
            <DotCiForestChart
              rows={fixedRows}
              minValue={-3}
              maxValue={3}
              zeroValue={0}
              axisTicks={[
                { value: -2, label: 'вчетверо реже' },
                { value: 0, label: 'без связи' },
                { value: 2, label: 'вчетверо чаще' },
              ]}
              ariaLabel="Условные отношения шансов получения ответа"
            />
          </section>
        ) : null}

        {participantOffsetRows.length > 0 ? (
          <section className="hx-fig" aria-label="Поправка на участника">
            <header className="hx-fig-head">
              <h3>Поправка на участника ({participantOffsetRows.length})</h3>
              <p className="hx-fig-sub">
                Насколько чаще или реже отвечают участнику при прочих равных. Регуляризация стягивает
                оценки к нулю.
              </p>
            </header>
            <DotCiForestChart
              rows={participantOffsetRows}
              minValue={-1}
              maxValue={1}
              zeroValue={0}
              axisTicks={[
                { value: -1, label: 'реже' },
                { value: 0, label: 'как в среднем' },
                { value: 1, label: 'чаще' },
              ]}
              ariaLabel="Смещения по участникам"
            />
          </section>
        ) : null}

        <section className="statistics-grid">
          <article>
            <h2 className="method-heading">
              Перестановочные проверки диад <MethodTip tip="permutationTests" />
            </h2>
            <small>
              {data.null_models.status} · {data.null_models.null ?? 'null model unavailable'}
            </small>
            {data.null_models.reason ? <small>{data.null_models.reason}</small> : null}
            {data.null_models.hypothesis_family ? (
              <small>
                family{' '}
                {data.null_models.family_size ??
                  data.null_models.hypothesis_family.test_universe.length}
                {' · '}
                {data.null_models.hypothesis_family.correction.method}
                {' · '}planned B{' '}
                {data.null_models.hypothesis_family.monte_carlo.execution_draws ?? 'unavailable'}
                {' · '}p-min {data.null_models.minimum_attainable_p?.toFixed(5) ?? '—'}
              </small>
            ) : null}
            {typeof data.null_models.accepted_draws === 'number' ? (
              <small>
                valid {data.null_models.accepted_draws} · distinct{' '}
                {data.null_models.distinct_worlds ?? '—'}
                {' · '}duplicates {data.null_models.duplicate_draws ?? '—'}
                {' · '}rejected {data.null_models.rejected_proposals ?? '—'}
              </small>
            ) : null}
            {data.null_models.tests?.slice(0, 12).map((item) => (
              <div key={`${item.source_id}:${item.target_id}`}>
                <strong>
                  {item.source_id.slice(0, 6)} → {item.target_id.slice(0, 6)}
                </strong>
                <span>
                  n {item.event_count ?? '—'} / exposure {item.opportunity_exposure ?? '—'} · z{' '}
                  {item.z_score?.toFixed(2) ?? '—'} · raw p{' '}
                  {typeof item.raw_p === 'number' ? item.raw_p.toFixed(3) : '—'} ·{' '}
                  {item.correction ?? 'adjusted'} p{' '}
                  {typeof item.adjusted_p === 'number' ? item.adjusted_p.toFixed(3) : '—'}
                </span>
              </div>
            ))}
          </article>
          <article>
            <h2 className="method-heading">
              Regularized group-effects reply MAP <MethodTip tip="hierarchicalModel" />
            </h2>
            <small>
              {replyModel.status} · n={replyModel.sample_size ?? '—'}
            </small>
            {currentReplyModel?.fit_eligibility ? (
              <small>
                scientific {currentReplyModel.fit_eligibility.scientific_eligibility.status}
                {' · '}recovery {currentReplyModel.fit_eligibility.recovery_eligibility.status}
              </small>
            ) : null}
            {Object.entries(replyModel.fixed_effects ?? {}).map(([name, value]) => (
              <div key={name}>
                <strong>{name}</strong>
                <span>OR {value.odds_ratio.toFixed(3)}</span>
              </div>
            ))}
            {replyModel.reason ? <p>{replyModel.reason}</p> : null}
          </article>
          <article>
            <h2 className="method-heading">
              Participant group offsets <MethodTip tip="randomIntercepts" />
            </h2>
            {Object.entries(participantOffsets).map(([id, value]) => (
              <div key={id}>
                <strong>{id.slice(0, 8)}</strong>
                <span>{value.toFixed(3)}</span>
              </div>
            ))}
          </article>
          <article>
            <h2 className="method-heading">
              Conversation group offsets <MethodTip tip="randomIntercepts" />
            </h2>
            {Object.entries(conversationOffsets).map(([id, value]) => (
              <div key={id}>
                <strong>{id.slice(0, 8)}</strong>
                <span>{value.toFixed(3)}</span>
              </div>
            ))}
            <p>{replyModel.controls?.join(' · ')}</p>
          </article>
        </section>
        <p className="hx-cap">{data.guardrail}</p>
        <ArtifactDetails value={data} />
      </div>
    </main>
  )
}
