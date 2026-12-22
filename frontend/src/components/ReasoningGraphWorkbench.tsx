import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'

import { createReasoningRun, fetchReasoningGraph } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { MethodTip } from './MethodTip'

export function ReasoningGraphWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const graph = useQuery({
    queryKey: ['reasoning-graph', corpusId],
    queryFn: () => fetchReasoningGraph(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'reasoning-graph' })
  const blockedByPreflight = preflight.data ? !preflight.data.allowed : false
  const create = useMutation({
    mutationFn: () => createReasoningRun(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['reasoning-graph', corpusId] }),
  })
  if (graph.error && !graph.data) {
    return (
      <main className="reasoning-empty hx-method-page" aria-label="Граф аргументации">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Граф аргументации ещё не рассчитан</h1>
            <p>
              Компоненты и связи будут построены из версионированных пропозиций и графа ответа.
              Связь показывает структуру рассуждения, но не говорит, кто прав.
            </p>
            <button
              type="button"
              className="primary-btn"
              onClick={() => create.mutate()}
              disabled={create.isPending || blockedByPreflight}
            >
              <Play size={15} /> {create.isPending ? 'Анализируем…' : 'Построить reasoning graph'}
            </button>
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="arguments" />
            <figcaption>Тезисы, посылки, свидетельства и предложенные связи поддержки/возражения.</figcaption>
          </figure>
        </div>
        <div className="hx-method-body">
          <AnalysisPreflight corpusId={corpusId} runType="reasoning-graph" />
        </div>
      </main>
    )
  }
  if (!graph.data) return <main className="reasoning-empty">Загружаем reasoning graph…</main>
  const propositions = new Map(graph.data.propositions.map((item) => [item.id, item]))
  const nliTask = graph.data.run.tasks.find((task) => task.task_key === 'nli_challenger')

  const compCounts = graph.data.argument_components.reduce(
    (acc, item) => {
      const k = item.component_type.toLowerCase()
      if (k.includes('claim') || k.includes('thesis')) acc.claims += 1
      else if (k.includes('premise')) acc.premises += 1
      else if (k.includes('evidence')) acc.evidence += 1
      else acc.other += 1
      return acc
    },
    { claims: 0, premises: 0, evidence: 0, other: 0 },
  )
  const totalComp = compCounts.claims + compCounts.premises + compCounts.evidence + compCounts.other
  const scaleFactor = totalComp > 160 ? 160 / totalComp : 1
  const sqClaims = Math.round(compCounts.claims * scaleFactor)
  const sqPremises = Math.round(compCounts.premises * scaleFactor)
  const sqEvidence = Math.round(compCounts.evidence * scaleFactor)
  const sqOther = Math.round(compCounts.other * scaleFactor)
  const abstainedCandidates = graph.data.relation_candidates.filter((item) => !item.proposal_eligible)

  return (
    <main className="reasoning-workbench hx-method-page" aria-label="Граф аргументации">
      <MethodPageHeader
        title="Аргументы и NLI"
        lead="Что чем подкрепляют и против чего возражают. Связь не говорит, кто прав."
        statusBadge={
          <span className="hx-chip">
            PROVISIONAL · L1 · NLI: {nliTask?.status ?? '—'}
          </span>
        }
        actions={
          <button
            type="button"
            className="secondary-small"
            onClick={() => create.mutate()}
            disabled={create.isPending || blockedByPreflight}
          >
            <Play size={14} /> {create.isPending ? 'Пересчитываем…' : 'Пересчитать'}
          </button>
        }
      />

      <div className="hx-method-body">
        {totalComp > 0 ? (
          <section className="hx-fig" aria-label="Состав аргументных компонентов">
            <header className="hx-fig-head">
              <h3>
                Тезисов {compCounts.claims}, оснований и свидетельств{' '}
                {compCounts.premises + compCounts.evidence}
              </h3>
              <p className="hx-fig-sub">
                {scaleFactor < 1
                  ? `Масштабированная диаграмма (${totalComp} компонентов). Каждый квадрат соответствует пропорциональной доле.`
                  : 'Каждый квадрат — фрагмент, похожий на часть аргумента.'}
              </p>
            </header>
            <div className="hx-units md" aria-hidden="true">
              {Array.from({ length: sqClaims }).map((_, i) => (
                <i key={`cl-${i}`} className="hx-u-early" />
              ))}
              {Array.from({ length: sqPremises }).map((_, i) => (
                <i key={`pr-${i}`} className="hx-u-pro" />
              ))}
              {Array.from({ length: sqEvidence }).map((_, i) => (
                <i key={`ev-${i}`} className="hx-u-ink" />
              ))}
              {Array.from({ length: sqOther }).map((_, i) => (
                <i key={`ot-${i}`} className="hx-u-hollow" />
              ))}
            </div>
            <div className="hx-legend-key">
              <span>
                <i className="hx-mk early" /> Тезис: {compCounts.claims}
              </span>
              <span>
                <i className="hx-mk pro" /> Посылка: {compCounts.premises}
              </span>
              <span>
                <i className="hx-mk ink" /> Свидетельство: {compCounts.evidence}
              </span>
              {compCounts.other > 0 ? (
                <span>
                  <i className="hx-mk hollow" /> Прочее: {compCounts.other}
                </span>
              ) : null}
            </div>
            <p className="hx-cap">
              Люди часто не проговаривают основания, а правила ловят только явные обороты. Малое
              число посылок описывает и речь, и метод.
            </p>
          </section>
        ) : null}

        <section>
          <header className="reasoning-section-heading">
            <h2 className="method-heading">
              Предложенные аргументные связи <MethodTip tip="argumentRelations" />
            </h2>
            <span>{graph.data.relations.length}</span>
          </header>
          {graph.data.relations.map((relation) => (
            <article key={relation.id}>
              <div>
                <small>ИСТОЧНИК</small>
                <p className="hx-serif">{propositions.get(relation.source_proposition_id)?.text}</p>
              </div>
              <div className={`reasoning-relation ${relation.relation_type.toLowerCase()}`}>
                <strong>{relation.relation_type}</strong>
                <small>{relation.method}</small>
                <span>
                  {relation.raw_score === null ? 'не калибровано' : relation.raw_score.toFixed(3)}
                </span>
              </div>
              <div>
                <small>ЦЕЛЬ</small>
                <p className="hx-serif">{propositions.get(relation.target_proposition_id)?.text}</p>
              </div>
            </article>
          ))}
          {!graph.data.relations.length ? <p>Правила воздержались от создания связей.</p> : null}
        </section>

        <section className="reasoning-diagnostics">
          <article>
            <h2 className="method-heading">
              Компоненты аргумента <MethodTip tip="argumentComponents" />
            </h2>
            {graph.data.argument_components.map((item) => (
              <div key={item.id}>
                <strong>{item.component_type}</strong>
                <span>{propositions.get(item.proposition_id)?.text}</span>
              </div>
            ))}
          </article>
          <article>
            <h2 className="method-heading">
              Abstained relation candidates ({abstainedCandidates.length}){' '}
              <MethodTip tip="argumentCandidates" />
            </h2>
            {abstainedCandidates.map((item) => (
              <div key={item.id}>
                <strong>{item.eligibility_reasons.join(' · ')}</strong>
                <span>
                  {propositions.get(item.source_proposition_id)?.text} →{' '}
                  {propositions.get(item.target_proposition_id)?.text}
                </span>
              </div>
            ))}
          </article>
          <article>
            <h2 className="method-heading">
              NLI challenger <MethodTip tip="nli" />
            </h2>
            {graph.data.nli_challengers.length ? (
              graph.data.nli_challengers.map((item) => (
                <div key={item.id}>
                  <strong>
                    {item.label} · truth {item.truth_status}
                  </strong>
                  <span>{JSON.stringify(item.scores)}</span>
                </div>
              ))
            ) : (
              <p>NLI unavailable; no challenger outputs were fabricated.</p>
            )}
          </article>
        </section>

        <p className="hx-cap">{graph.data.guardrail}</p>
        <ArtifactDetails value={graph.data} />
      </div>
    </main>
  )
}
