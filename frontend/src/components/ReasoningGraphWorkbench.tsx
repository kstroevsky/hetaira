import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play } from 'lucide-react'

import { createReasoningRun, fetchReasoningGraph } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { unitSquares } from './charts/unitSquares'
import { MethodTip } from './MethodTip'
import { pluralRu } from './ui/pluralRu'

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

  // The rules label every fragment without a premise or evidence marker as CLAIM, so CLAIM means
  // "no marker found", not "a thesis was detected".
  const countOf = (type: string) =>
    graph.data.argument_components.filter((item) => item.component_type === type).length
  const premiseCount = countOf('PREMISE')
  const evidenceCount = countOf('EVIDENCE')
  const unmarkedCount = countOf('CLAIM')
  const totalComp = graph.data.argument_components.length
  const componentGroups = [
    { key: 'premise', label: 'Основание', count: premiseCount, square: 'hx-u-pro', mark: 'pro' },
    { key: 'evidence', label: 'Свидетельство', count: evidenceCount, square: 'hx-u-ink', mark: 'ink' },
    {
      key: 'other',
      label: 'Другой тип',
      count: totalComp - premiseCount - evidenceCount - unmarkedCount,
      square: 'u',
      mark: 'unknown',
    },
    { key: 'unmarked', label: 'Маркера нет', count: unmarkedCount, square: 'hx-u-hollow', mark: 'hollow' },
  ].filter((group) => group.count > 0)
  const units = unitSquares(componentGroups.map((group) => group.count))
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
                Основание или свидетельство отмечено в {premiseCount + evidenceCount} из {totalComp}{' '}
                {pluralRu(totalComp, 'фрагмента', 'фрагментов', 'фрагментов')}
              </h3>
              <p className="hx-fig-sub">
                {units.perSquare === 1
                  ? 'Квадрат — один фрагмент текста.'
                  : `Квадрат — примерно ${units.perSquare} ${pluralRu(units.perSquare, 'фрагмент', 'фрагмента', 'фрагментов')} текста.`}
              </p>
            </header>
            <div className="hx-units md" aria-hidden="true">
              {componentGroups.flatMap((group, index) =>
                Array.from({ length: units.squares[index] }, (_, i) => (
                  <i key={`${group.key}-${i}`} className={group.square} />
                )),
              )}
            </div>
            <div className="hx-legend-key">
              {componentGroups.map((group) => (
                <span key={group.key}>
                  <i className={`hx-mk ${group.mark}`} /> {group.label}: {group.count}
                </span>
              ))}
            </div>
            <p className="hx-cap">
              Метод ищет обороты вроде «потому что» и «по данным». Фрагмент без них он по умолчанию
              записывает как тезис (CLAIM), поэтому «маркера нет» не означает, что тезис найден. Люди
              часто не проговаривают основания.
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
