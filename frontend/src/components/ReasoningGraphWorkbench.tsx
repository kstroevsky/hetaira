import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { createReasoningRun, fetchReasoningGraph } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { useRevisionMessages } from '../hooks/useRevisionMessages'
import { AnalysisPreflight } from './AnalysisPreflight'
import { unitSquares } from './charts/unitSquares'
import { MethodTip } from './MethodTip'
import { countRu, dateTimeRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
  MethodError,
  MethodFigure,
  MethodLoading,
  MethodPage,
  MethodSection,
  MethodTable,
  MethodTrust,
  MoreButton,
  NotAvailable,
  RunButton,
} from './ui/MethodFrame'
import { numRu, reasonRu } from './ui/methodLabels'
import { pluralRu } from './ui/pluralRu'
import { useMore } from './ui/useMore'

const RELATIONS: Record<string, { label: string; tone: string }> = {
  SUPPORTS: { label: 'поддерживает', tone: 'pro' },
  ATTACKS: { label: 'возражает', tone: 'con' },
}
const COMPONENTS: Record<string, string> = {
  PREMISE: 'Основание',
  EVIDENCE: 'Свидетельство',
  CLAIM: 'Маркера нет',
}
const LABEL = 'Граф аргументации'
const NOT_LOADED = 'Текст этой реплики не загружен'
const LOADING = 'Загружаем текст…'

type Fragment = { text: string; name?: string; number?: string; at?: string }

function Quote({ fragment }: { fragment: Fragment }) {
  return (
    <div className="mt-quote">
      {fragment.name ? (
        <div className="vw-by">
          <b>{fragment.name}</b>
          <span>№ {fragment.number}</span>
          <span>{dateTimeRu(fragment.at)}</span>
        </div>
      ) : null}
      <blockquote>{fragment.text}</blockquote>
    </div>
  )
}

export function ReasoningGraphWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const graph = useQuery({
    queryKey: ['reasoning-graph', corpusId],
    queryFn: () => fetchReasoningGraph(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'reasoning-graph' })
  const blocked = preflight.data ? !preflight.data.allowed : false
  const create = useMutation({
    mutationFn: () => createReasoningRun(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['reasoning-graph', corpusId] }),
  })
  const abstained = (graph.data?.relation_candidates ?? []).filter((item) => !item.proposal_eligible)
  const relations = useMore(graph.data?.relations ?? [], 10)
  const abstentions = useMore(abstained, 3, 20)
  const components = useMore(graph.data?.argument_components ?? [], 20)
  const spans = new Map(
    (graph.data?.argument_components ?? []).map((item) => [item.proposition_id, item.evidence[0]]),
  )
  const { messages, loading } = useRevisionMessages(
    corpusId,
    graph.data?.run.snapshot_id,
    [
      ...[...relations.shown, ...abstentions.shown, ...(graph.data?.nli_challengers ?? [])].flatMap(
        (item) => [item.source_proposition_id, item.target_proposition_id],
      ),
      ...components.shown.map((item) => item.proposition_id),
    ].map((id) => spans.get(id)?.revision_id),
  )

  if (graph.error && !graph.data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Аргументы ещё не разобраны"
        text="Найдёт основания и свидетельства и покажет, что чем подкрепляют. Где связь неясна, программа воздержится."
        kind="arguments"
        caption="Фрагменты текста, соединённые связями."
        action={
          <RunButton primary pending={create.isPending} blocked={blocked} onRun={() => create.mutate()}>
            Построить связи
          </RunButton>
        }
      >
        <MethodError error={create.error} />
        <AnalysisPreflight corpusId={corpusId} runType="reasoning-graph" />
      </MethodEmpty>
    )
  if (!graph.data) return <MethodLoading label={LABEL}>Загружаем аргументы…</MethodLoading>
  const { data } = graph
  const texts = new Map(data.propositions.map((item) => [item.id, item.text]))
  /* The result carries texts only for linked fragments; the rest are cut from their own revision. */
  const fragment = (id: string): Fragment => {
    const span = spans.get(id)
    const message = span?.revision_id ? messages.get(span.revision_id) : undefined
    const cut =
      message && span
        ? Array.from(message.text).slice(span.start_codepoint, span.end_codepoint).join('')
        : undefined
    return {
      text: texts.get(id) ?? cut ?? (loading ? LOADING : NOT_LOADED),
      name: message?.sender_name,
      number: message?.external_id,
      at: message?.sent_at,
    }
  }
  const nliTask = data.run.tasks.find((task) => task.task_key === 'nli_challenger')

  // The rules label every fragment without a premise or evidence marker as CLAIM, so CLAIM means
  // "no marker found", not "a thesis was detected".
  const countOf = (type: string) =>
    data.argument_components.filter((item) => item.component_type === type).length
  const premises = countOf('PREMISE')
  const evidence = countOf('EVIDENCE')
  const unmarked = countOf('CLAIM')
  const total = data.argument_components.length
  const groups = [
    { key: 'premise', label: 'Основание', count: premises, square: 'hx-u-pro', mark: 'pro' },
    { key: 'evidence', label: 'Свидетельство', count: evidence, square: 'hx-u-ink', mark: 'ink' },
    {
      key: 'other',
      label: 'Другой тип',
      count: total - premises - evidence - unmarked,
      square: 'u',
      mark: 'unknown',
    },
    { key: 'unmarked', label: 'Маркера нет', count: unmarked, square: 'hx-u-hollow', mark: 'hollow' },
  ].filter((group) => group.count > 0)
  const units = unitSquares(groups.map((group) => group.count))
  const checked = data.relation_candidates.length

  return (
    <MethodPage
      label={LABEL}
      title="Аргументы"
      lead="Что чем подкрепляют и против чего возражают. Связь не говорит, кто прав."
      action={
        <RunButton pending={create.isPending} blocked={blocked} onRun={() => create.mutate()}>
          Пересчитать
        </RunButton>
      }
    >
      <MethodError error={create.error} />
      {total > 0 ? (
        <MethodFigure
          title={`Основание или свидетельство отмечено в ${premises + evidence} из ${total} ${pluralRu(total, 'фрагмента', 'фрагментов', 'фрагментов')}`}
          sub={
            units.perSquare === 1
              ? 'Квадрат — один фрагмент текста.'
              : `Квадрат — примерно ${countRu(units.perSquare, 'фрагмент', 'фрагмента', 'фрагментов')} текста.`
          }
          cap="Метод ищет обороты вроде «потому что» и «по данным». «Маркера нет» не означает, что найден тезис: люди часто не проговаривают основания."
        >
          <div className="hx-units md" aria-hidden="true">
            {groups.flatMap((group, index) =>
              Array.from({ length: units.squares[index] }, (_, i) => (
                <i key={`${group.key}-${i}`} className={group.square} />
              )),
            )}
          </div>
          <div className="hx-legend-key">
            {groups.map((group) => (
              <span key={group.key}>
                <i className={`hx-mk ${group.mark}`} /> {group.label}: {group.count}
              </span>
            ))}
          </div>
        </MethodFigure>
      ) : (
        <p>В тексте не нашлось фрагментов, которые можно разобрать.</p>
      )}

      <MethodSection
        title={
          <>
            {data.relations.length
              ? `Программа предложила ${countRu(data.relations.length, 'связь', 'связи', 'связей')}`
              : 'Связей программа не предложила'}{' '}
            <MethodTip tip="argumentRelations" />
          </>
        }
        sub={
          checked
            ? `Проверено ответов на конкретную реплику: ${checked}. Слова «но» или «поэтому» сами по себе ещё не аргумент.`
            : 'Ответов на конкретную реплику, которые можно проверить, нет.'
        }
      >
        {data.relations.length ? (
          <ul className="mt-links">
            {relations.shown.map((relation) => {
              const kind = RELATIONS[relation.relation_type]
              return (
                <li key={relation.id}>
                  <Quote fragment={fragment(relation.source_proposition_id)} />
                  <div className={`mt-arrow ${kind?.tone ?? ''}`}>
                    <span>{kind?.label ?? relation.relation_type}</span>
                    <svg width="150" height="14" viewBox="0 0 150 14" aria-hidden="true">
                      <path d="M2 7H138" stroke="currentColor" strokeWidth="2.5" />
                      <path d="M148 7l-12-6v12Z" fill="currentColor" />
                    </svg>
                    <small>
                      {relation.raw_score === null
                        ? 'не откалибровано'
                        : `оценка ${numRu(relation.raw_score, 3)}, не вероятность`}
                    </small>
                  </div>
                  <Quote fragment={fragment(relation.target_proposition_id)} />
                </li>
              )
            })}
          </ul>
        ) : null}
        <MoreButton list={relations} />
      </MethodSection>

      <div className="vw-two">
        <MethodSection
          rule={false}
          title={
            <>
              Воздержания: {abstained.length} <MethodTip tip="argumentCandidates" />
            </>
          }
          sub="Ответ есть, но тип связи по словам не определить."
        >
          {abstained.length ? (
            <ul className="vw-rows">
              {abstentions.shown.map((item) => {
                const source = fragment(item.source_proposition_id)
                const target = fragment(item.target_proposition_id)
                return (
                  <li key={item.id}>
                    <p className="mt-serif">{source.text}</p>
                    <p className="ov-note">
                      {source.number && target.number
                        ? `№ ${source.number} отвечает на № ${target.number}. `
                        : null}
                      Почему нет связи:{' '}
                      {(item.abstention_reasons ?? []).map(reasonRu).join('; ') ||
                        'причина не указана'}
                      .
                    </p>
                  </li>
                )
              })}
            </ul>
          ) : null}
          <MoreButton list={abstentions} />
        </MethodSection>
        <MethodSection
          rule={false}
          title={
            <>
              Проверка логического следования <MethodTip tip="nli" />
            </>
          }
        >
          {data.nli_challengers.length ? (
            <ul className="vw-rows">
              {data.nli_challengers.map((item) => (
                <li key={item.id}>
                  <b>{item.label}</b>
                  <p className="mt-serif">
                    {fragment(item.source_proposition_id).text} →{' '}
                    {fragment(item.target_proposition_id).text}
                  </p>
                  <p className="ov-note">
                    {Object.entries(item.scores)
                      .map(([name, score]) => `${name}: ${numRu(score, 3)}`)
                      .join(', ')}
                    . Это оценка модели, а не проверка истинности.
                  </p>
                </li>
              ))}
            </ul>
          ) : (
            <NotAvailable title={nliTask?.status === 'completed' ? 'Результатов нет' : 'Модель не подключена'}>
              Мы не подставляем догадки вместо них.
            </NotAvailable>
          )}
        </MethodSection>
      </div>

      <Fold
        title={
          <>Все фрагменты: {total}</>
        }
      >
        <MethodTable
          head={['Что отмечено', 'Фрагмент']}
          rows={components.shown.map((item) => ({
            key: item.id,
            cells: [
              COMPONENTS[item.component_type] ?? item.component_type,
              fragment(item.proposition_id).text,
            ],
          }))}
        />
        <MoreButton list={components} />
      </Fold>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.run.completed_at}
        limits={[
          'Аргументные связи не доказывают истинность и причинность.',
          'Дискурсивные слова и цитаты сами по себе связь не создают.',
          'Интервалов и калиброванной уверенности нет.',
        ]}
        tech={[
          ['Правила', [...new Set(data.relations.map((item) => item.method))].join(', ') || '—'],
          ['Проверка следования', nliTask?.status ?? 'не запускалась'],
          ['Запуск', data.run.id],
        ]}
      />
    </MethodPage>
  )
}
