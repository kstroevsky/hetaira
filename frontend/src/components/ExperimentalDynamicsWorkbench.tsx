import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useCallback } from 'react'

import { buildExperimentalDynamics, fetchExperimentalDynamics } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { EChartCanvas, type ChartThemeTokens } from './charts/EChartCanvas'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { MethodTip } from './MethodTip'

export function ExperimentalDynamicsWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['experimental-dynamics', corpusId],
    queryFn: () => fetchExperimentalDynamics(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'experimental-information-affect' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildExperimentalDynamics(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['experimental-dynamics', corpusId] }),
  })

  const trajectory = query.data?.linguistic_affect_dynamics.monthly_trajectory ?? []
  const buildAffectOption = useCallback(
    (t: ChartThemeTokens) => ({
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        backgroundColor: t.surface,
        borderColor: t.line2,
        textStyle: { color: t.ink, fontSize: 13 },
      },
      legend: {
        top: 0,
        right: 0,
        textStyle: { color: t.ink2, fontSize: 12 },
      },
      grid: { left: 48, right: 16, top: 32, bottom: 28 },
      xAxis: {
        type: 'category',
        data: trajectory.map((item) => String(item.month)),
        axisLine: { lineStyle: { color: t.line2 } },
        axisLabel: { color: t.ink3, fontSize: 11.5 },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: t.line } },
        axisLabel: { color: t.ink3, fontSize: 11.5 },
      },
      series: [
        {
          name: 'Валентность (valence)',
          type: 'line',
          smooth: false,
          symbolSize: 7,
          itemStyle: { color: t.accent },
          lineStyle: { color: t.accent, width: 2.5 },
          data: trajectory.map((item) => Number(item.valence)),
        },
        {
          name: 'Возбуждение (arousal)',
          type: 'line',
          smooth: false,
          symbolSize: 6,
          itemStyle: { color: t.con },
          lineStyle: { color: t.con, width: 2, type: 'dashed' },
          data: trajectory.map((item) => Number(item.arousal)),
        },
      ],
    }),
    [trajectory],
  )

  if (query.error && !query.data)
    return (
      <main className="experimental-empty hx-method-page" aria-label="Экспериментальные модели">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Экспериментальные модели ещё не рассчитаны</h1>
            <p>
              Методы без научного статуса (transfer entropy, PID, лексический affect). Они остаются
              в этом разделе и не попадают в обзор, портреты и сохранённые выводы.
            </p>
            <button
              type="button"
              className="primary-btn"
              onClick={() => build.mutate()}
              disabled={build.isPending || blockedByPreflight}
            >
              <Play size={15} /> {build.isPending ? 'Рассчитываем…' : 'Рассчитать'}
            </button>
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="experiments" />
            <figcaption>Экспериментальная диагностика, отделённая от основных выводов.</figcaption>
          </figure>
        </div>
        <div className="hx-method-body">
          <AnalysisPreflight corpusId={corpusId} runType="experimental-information-affect" />
        </div>
      </main>
    )
  if (!query.data) return <main className="experimental-empty">Загружаем экспериментальные модели…</main>
  const data = query.data

  return (
    <main className="experimental-workbench hx-method-page" aria-label="Экспериментальные модели">
      <MethodPageHeader
        title="Эксперименты"
        lead="Методы без научного статуса. Они остаются здесь и не попадают в обзор, портреты и выводы."
        statusBadge={<span className="hx-chip warn">EXPERIMENTAL · NON-CAUSAL</span>}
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
        {trajectory.length > 0 ? (
          <section className="hx-fig" aria-label="Траектория лексического affect по месяцам">
            <header className="hx-fig-head">
              <h3>
                Лексический affect по месяцам ({data.linguistic_affect_dynamics.messages_with_nonzero_signal}{' '}
                из {data.linguistic_affect_dynamics.messages} сообщений с сигналом)
              </h3>
              <p className="hx-fig-sub">{data.linguistic_affect_dynamics.interpretation}</p>
            </header>
            <EChartCanvas
              buildOption={buildAffectOption}
              height={230}
              ariaLabel="Интерактивный график валентности и возбуждения по месяцам"
            />
          </section>
        ) : null}

        <section className="experimental-grid">
          <article>
            <h2 className="method-heading">
              Semantic transfer entropy <MethodTip tip="transferEntropy" />
            </h2>
            <small>
              {data.semantic_information_dynamics.status} ·{' '}
              {data.semantic_information_dynamics.representation ??
                data.semantic_information_dynamics.reason}
            </small>
            <p>{data.semantic_information_dynamics.bias_warning}</p>
            {data.semantic_information_dynamics.hypothesis_family ? (
              <small>
                family{' '}
                {data.semantic_information_dynamics.family_size ??
                  data.semantic_information_dynamics.hypothesis_family.test_universe.length}{' '}
                · {data.semantic_information_dynamics.hypothesis_family.correction.method} · planned B{' '}
                {data.semantic_information_dynamics.hypothesis_family.monte_carlo.execution_draws ??
                  'unavailable'}{' '}
                · p-min {data.semantic_information_dynamics.minimum_attainable_p?.toFixed(5) ?? '—'}
              </small>
            ) : null}
            {data.semantic_information_dynamics.transfer_entropy?.slice(0, 12).map((item) => (
              <div key={`${item.source_id}:${item.target_id}`}>
                <strong>
                  {item.source_id.slice(0, 6)} → {item.target_id.slice(0, 6)}
                </strong>
                <span>
                  {item.status === 'unavailable'
                    ? `${item.reason} · transitions ${item.complete_transitions ?? '—'}`
                    : `${typeof item.transfer_entropy_bits === 'number' ? item.transfer_entropy_bits.toFixed(3) : '—'} bits · transitions ${item.complete_transitions ?? '—'} · raw p ${typeof item.raw_p === 'number' ? item.raw_p.toFixed(3) : '—'} · ${item.correction ?? 'adjusted'} p ${typeof item.adjusted_p === 'number' ? item.adjusted_p.toFixed(3) : '—'}`}
                </span>
              </div>
            ))}
          </article>
          <article>
            <h2 className="method-heading">
              Лингвистический affect <MethodTip tip="affect" />
            </h2>
            <small>{data.linguistic_affect_dynamics.interpretation}</small>
            <p>
              {data.linguistic_affect_dynamics.messages_with_nonzero_signal} /{' '}
              {data.linguistic_affect_dynamics.messages} сообщений с ненулевым сигналом
            </p>
            {data.linguistic_affect_dynamics.monthly_trajectory.slice(0, 12).map((item) => (
              <div key={String(item.month)}>
                <strong>{String(item.month)}</strong>
                <span>
                  valence {Number(item.valence).toFixed(3)} · arousal{' '}
                  {Number(item.arousal).toFixed(3)}
                </span>
              </div>
            ))}
          </article>
          <article className="experimental-wide">
            <h2 className="method-heading">
              Partial information decomposition <MethodTip tip="pid" />
            </h2>
            {data.semantic_information_dynamics.partial_information?.map((item) => (
              <div key={`${item.left_source_id}:${item.right_source_id}:${item.target_id}`}>
                <strong>
                  {item.left_source_id.slice(0, 6)} + {item.right_source_id.slice(0, 6)} →{' '}
                  {item.target_id.slice(0, 6)}
                </strong>
                <span>
                  R {item.redundancy_bits.toFixed(3)} · U₁ {item.unique_left_bits.toFixed(3)} · U₂{' '}
                  {item.unique_right_bits.toFixed(3)} · S {item.synergy_bits.toFixed(3)}
                </span>
              </div>
            ))}
          </article>
        </section>
        <p className="hx-cap">{data.guardrail}</p>
        <ArtifactDetails value={data} />
      </div>
    </main>
  )
}
