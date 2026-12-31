import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw } from 'lucide-react'
import { useMemo, useRef, useState, type ReactNode } from 'react'

import {
  cancelConversationGraphRun,
  createConversationGraphReference,
  createConversationGraphRun,
  fetchAnnotationSets,
  fetchConversationGraph,
  fetchConversationGraphEvaluation,
  fetchConversationGraphRun,
  resumeConversationGraphRun,
  reviewManualAnnotation,
} from '../api/client'
import {
  IMMUTABLE_SNAPSHOT_QUERY,
  invalidateAfterConversationGraphChange,
} from '../api/queryOptions'
import type {
  ConversationGraph,
  ConversationGraphEvaluation,
  ConversationGraphMessage,
  DiscourseRelation,
  ResponseCandidate,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { AnalysisPreflight } from './AnalysisPreflight'
import { GraphHeroCharts } from './charts/GraphHeroCharts'
import { MethodTip } from './MethodTip'
import { decisionRu, valueRu } from './ui/annotationLabels'
import { SourceQuote } from './ui/DomainKit'
import { EpistemicMark, MarkLegend } from './ui/EpistemicMarks'
import { countRu, intRu, pctRu, shareRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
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
import { numRu } from './ui/methodLabels'
import { ReviewButtons } from './ui/ReviewButtons'
import { RunProgress } from './ui/RunProgress'
import { useMore } from './ui/useMore'

type ConversationGraphWorkbenchProps = {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}

const LABEL = 'Граф диалога'
const RANKER = 'lexical-cosine-ru@0.1.0'

type Edge = Pick<
  ResponseCandidate | DiscourseRelation,
  'annotation_id' | 'review' | 'source_message_id' | 'target_message_id'
>

/** A reply inside a table or a list: pressing its words opens it in the conversation. */
function ReplyText({
  message,
  onOpen,
}: {
  message: ConversationGraphMessage | undefined
  onOpen: (messageId: string) => void
}) {
  if (!message) return <span className="ov-note">Текст этой реплики не загружен</span>
  return (
    <button
      type="button"
      className="gr-reply"
      title={`Открыть реплику № ${message.external_id}`}
      onClick={() => onOpen(message.id)}
    >
      <small>
        {message.sender_name}, № {message.external_id}
      </small>
      <span>{message.text || 'Без текста'}</span>
    </button>
  )
}

const KNOWN = <EpistemicMark kind="solid" showLabel label="Есть" />
const GUESS = <EpistemicMark kind="dashed" showLabel label="Есть, на проверку" />
const NOT_DONE = <EpistemicMark kind="hollow" showLabel label="Не ищет" />

function Compared({ count, text }: { count: number; text: string }) {
  return (
    <span className="gr-fact">
      <span className="gr-dots" aria-hidden="true">
        {Array.from({ length: count }, (_, index) => (
          <i key={index} />
        ))}
      </span>
      {text}
    </span>
  )
}

function Capacity({ share, text }: { share: number; text: string }) {
  return (
    <span className="gr-fact">
      <span className="gr-cap" aria-hidden="true">
        <i className={share === 100 ? 'open' : ''} style={{ width: `${share}%` }} />
      </span>
      {text}
    </span>
  )
}

const MODE_ROWS: Array<[name: string, note: string, full: ReactNode, streaming: ReactNode]> = [
  ['Явные ответы', 'Кто кому ответил по данным источника', KNOWN, KNOWN],
  ['Согласие, возражение, уточнение', 'Открывают раздел «Отношения»', GUESS, GUESS],
  ['Догадки о неотмеченных ответах', 'На что ещё могла отвечать реплика', GUESS, NOT_DONE],
  [
    'Сравнений на одну реплику',
    'От этого зависит скорость',
    <Compared key="full" count={40} text="До 40 предыдущих реплик" />,
    <Compared key="stream" count={1} text="Одно: только адресат ответа" />,
  ],
  [
    'Размер архива',
    'Полоса — число сообщений',
    <Capacity key="full" share={10} text="До 10 000" />,
    <Capacity key="stream" share={100} text="100 000 и больше, пачками по 2 000" />,
  ],
]

function ModesFigure({ children }: { children: ReactNode }) {
  return (
    <MethodFigure title="Полный граф добавляет догадки, потоковый проход снимает предел размера">
      <div className="gr-duel" role="table" aria-label="Сравнение двух способов расчёта">
        <div role="row">
          <div role="columnheader">
            <span className="sr-only">Что сравниваем</span>
          </div>
          <div role="columnheader">
            <b>Полный граф</b>
            <span>Найти и неотмеченные ответы</span>
          </div>
          <div role="columnheader">
            <b>Потоковый проход</b>
            <span>Узнать, кто согласен, а кто возражает</span>
          </div>
        </div>
        {MODE_ROWS.map(([name, note, full, streaming]) => (
          <div key={name} role="row">
            <div role="rowheader">
              <b>{name}</b>
              <span>{note}</span>
            </div>
            <div role="cell">{full}</div>
            <div role="cell">{streaming}</div>
          </div>
        ))}
      </div>
      <MarkLegend
        items={[
          { kind: 'solid', label: 'Взято из источника' },
          { kind: 'dashed', label: 'Не подтверждено, ждёт проверки' },
          { kind: 'hollow', label: 'Не считается' },
        ]}
      />
      <p className="ov-note">Оба способа считают на компьютере, где запущена Hetaira.</p>
      {children ? <div className="vw-acts">{children}</div> : null}
    </MethodFigure>
  )
}

/** The raw state of each candidate: kept word for word, for whoever checks the method. */
function CandidateTech({ edges, numberOf }: { edges: ResponseCandidate[]; numberOf: (id: string) => string }) {
  return (
    <Fold title="Как посчитаны эти догадки">
      {edges.map((edge) => (
        <div key={edge.id} className="gr-tech">
          <h4>
            {edge.rank}. На реплику {numberOf(edge.target_message_id)}
          </h4>
          <p className="ov-note">
            <code>{edge.method}</code>, <code>{edge.score_semantics}</code>,{' '}
            {edge.proposal_eligible ? 'предложена как связь' : 'только место в списке, не связь'}:{' '}
            <code>{edge.eligibility_reasons.join(', ')}</code>
            {edge.measurement_uncertainty ? (
              <>
                . uncertainty <code>{edge.measurement_uncertainty.validity_state}</code>, endpoint{' '}
                <code>{edge.measurement_uncertainty.endpoint_state}</code>, probability{' '}
                <code>{String(edge.probability_status?.status ?? 'unavailable')}</code>, sampling{' '}
                <code>{String(edge.sampling_eligibility?.status ?? 'unavailable')}</code>
              </>
            ) : null}
          </p>
          {edge.candidate_features ? (
            <>
              <dl className="ov-dl">
                {Object.entries(edge.candidate_features.features).map(([name, feature]) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd>
                      <code>{feature.availability.status}</code>{' '}
                      <code>
                        {feature.availability.status === 'AVAILABLE'
                          ? JSON.stringify(feature.value)
                          : feature.availability.reason}
                      </code>
                    </dd>
                  </div>
                ))}
              </dl>
              <p className="ov-note">
                Признаки <code>{edge.candidate_features.policy_version}</code>, влияние на порядок:{' '}
                <code>{edge.candidate_features.ranking_effect}</code>
              </p>
            </>
          ) : null}
        </div>
      ))}
    </Fold>
  )
}

function Accuracy({ data }: { data: ConversationGraphEvaluation }) {
  const found = data.candidate_generation
  return (
    <>
      <MethodTable
        head={['Что проверяли', 'Точность', 'Полнота', 'F1']}
        numeric={[1, 2, 3]}
        rows={[
          {
            key: 'candidates',
            cells: ['Попал ли адресат в список догадок', shareRu(found.precision), shareRu(found.recall), '—'],
          },
          {
            key: 'discourse',
            cells: [
              'Верно ли названо отношение',
              shareRu(data.discourse.precision),
              shareRu(data.discourse.recall),
              shareRu(data.discourse.f1),
            ],
          },
        ]}
      />
      <dl className="ov-dl">
        {(
          [
            ['Место верного адресата, MRR', numRu(data.reply_ranking[RANKER]?.mean_reciprocal_rank, 3)],
            ['Адресат вне окна поиска', found.out_of_window_native_misses === null ? '—' : intRu(found.out_of_window_native_misses)],
            ['Часть эталона', data.reference_population.split],
            ['Калибровка', data.calibration.reason],
            ['Правила поиска догадок', String(data.candidate_policy?.version ?? 'legacy')],
            ['Правила признаков', String(data.candidate_feature_policy?.version ?? 'legacy')],
          ] as const
        ).map(([name, text]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{text}</dd>
          </div>
        ))}
      </dl>
    </>
  )
}

export function ConversationGraphWorkbench({
  corpusId,
  onOpenEvidence,
  onOpenSourceAnchor,
}: ConversationGraphWorkbenchProps) {
  const client = useQueryClient()
  const [selectedMessageId, setSelectedMessageId] = useState('')
  const [reviewer, setReviewer] = useState('local-reviewer')
  const [activeRunId, setActiveRunId] = useState('')
  const modesRef = useRef<HTMLDivElement>(null)
  const graphQuery = useQuery({
    queryKey: ['conversation-graph', corpusId, selectedMessageId],
    queryFn: ({ signal }) => fetchConversationGraph(corpusId, selectedMessageId || undefined, signal),
    retry: false,
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })
  const setsQuery = useQuery({
    queryKey: ['annotation-sets', corpusId],
    queryFn: () => fetchAnnotationSets(corpusId),
  })
  const graphReference = setsQuery.data?.find(
    (item) => item.sampling_spec?.judgment_protocol === 'single_final_reference_v1',
  )
  const refresh = () => invalidateAfterConversationGraphChange(client, corpusId)
  const activeRunQuery = useQuery({
    queryKey: ['conversation-graph-run', activeRunId],
    queryFn: () => fetchConversationGraphRun(activeRunId),
    enabled: Boolean(activeRunId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status && ['completed', 'failed', 'cancelled'].includes(status) ? false : 500
    },
  })
  const cancelRun = useMutation({
    mutationFn: (runId: string) => cancelConversationGraphRun(runId),
    onSuccess: (run) => client.setQueryData(['conversation-graph-run', run.id], run),
  })
  const resumeRun = useMutation({
    mutationFn: (runId: string) => resumeConversationGraphRun(runId),
    onSuccess: async (run) => {
      client.setQueryData(['conversation-graph-run', run.id], run)
      if (run.status === 'completed') {
        await refresh()
        setActiveRunId('')
      }
    },
  })
  const createRun = useMutation({
    mutationFn: () => createConversationGraphRun(corpusId, true, false),
    onSuccess: (run) => {
      setActiveRunId(run.id)
      client.setQueryData(['conversation-graph-run', run.id], run)
      resumeRun.mutate(run.id)
    },
  })
  const review = useMutation({
    mutationFn: ({ annotationId, decision }: {
      annotationId: string
      decision: 'confirmed' | 'disputed' | 'rejected'
    }) => reviewManualAnnotation(annotationId, decision, reviewer),
    onSuccess: refresh,
  })
  const createStreamingRun = useMutation({
    mutationFn: () =>
      createConversationGraphRun(corpusId, false, true, { mode: 'explicit_streaming' }),
    onSuccess: (created) => {
      setActiveRunId(created.status === 'completed' ? '' : created.id)
      void refresh()
    },
  })
  const createReference = useMutation({
    mutationFn: () => createConversationGraphReference(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['annotation-sets', corpusId] }),
  })
  const messages = useMemo(
    () => new Map(graphQuery.data?.messages.map((message) => [message.id, message]) ?? []),
    [graphQuery.data?.messages],
  )
  const run = graphQuery.data?.run
  const evaluationQuery = useQuery({
    queryKey: ['conversation-graph-evaluation', graphReference?.id, run?.id],
    queryFn: () => fetchConversationGraphEvaluation(graphReference!.id, run!.id),
    enabled: Boolean(graphReference?.status === 'frozen' && run?.id),
    retry: false,
  })

  const activeRun = activeRunQuery.data
  const starting = createRun.isPending || createStreamingRun.isPending || Boolean(activeRunId)
  const progress = (item: NonNullable<typeof activeRun>) => (
    <RunProgress
      label="Прогресс графового анализа"
      run={item}
      busy={resumeRun.isPending || cancelRun.isPending}
      onResume={(id) => resumeRun.mutate(id)}
      onStop={(id) => cancelRun.mutate(id)}
    />
  )
  const runError =
    createRun.error ?? createStreamingRun.error ?? resumeRun.error ?? cancelRun.error
  const runState = (
    <>
      {activeRun ? progress(activeRun) : null}
      {runError ? (
        <p className="mt-error" role="alert">
          Расчёт не выполнен: {runError.message}
        </p>
      ) : null}
    </>
  )
  const runButtons = (primary: boolean) => (
    <>
      <RunButton
        primary={primary}
        pending={createRun.isPending}
        blocked={starting}
        onRun={() => createRun.mutate()}
      >
        Построить граф
      </RunButton>
      <RunButton
        pending={createStreamingRun.isPending}
        blocked={starting}
        onRun={() => createStreamingRun.mutate()}
      >
        Быстрый потоковый проход по явным ответам (100k+)
      </RunButton>
    </>
  )

  if (graphQuery.isLoading) return <MethodLoading label={LABEL}>Загружаем граф…</MethodLoading>
  if (!graphQuery.data || !run)
    return (
      <MethodEmpty
        label={LABEL}
        title="Граф диалога ещё не построен"
        text="Покажет, кто кому ответил. Ответы из источника и догадки программы останутся отдельными слоями."
        kind="graph"
        caption="Дорожка — участник, линия — ответ."
        action={<div className="vw-acts">{runButtons(true)}</div>}
      >
        {runState}
        <Fold title="Чем отличаются два способа">
          <ModesFigure>{null}</ModesFigure>
        </Fold>
        <AnalysisPreflight corpusId={corpusId} runType="conversation-graph" includeEncoder />
      </MethodEmpty>
    )

  const graph = graphQuery.data
  const encoder = run.tasks.find((task) => task.task_key === 'encoder_challenger')
  const reviewCell = (edge: Edge) => (
    <>
      {edge.review ? <small className="ov-note">{decisionRu(edge.review)}</small> : null}
      <ReviewButtons
        what={`${numberOf(edge.source_message_id)} → ${numberOf(edge.target_message_id)}`}
        disabled={review.isPending}
        onDecide={(decision) => review.mutate({ annotationId: edge.annotation_id, decision })}
      />
    </>
  )
  const numberOf = (id: string) => `№ ${messages.get(id)?.external_id ?? id.slice(0, 8)}`

  return (
    <MethodPage
      label={LABEL}
      title={LABEL}
      lead="Кто кому ответил. Явные ответы взяты из источника, догадки программы лежат отдельно и ждут проверки."
      action={
        <button
          type="button"
          className="vw-btn"
          onClick={() => modesRef.current?.scrollIntoView({ block: 'start' })}
        >
          <RefreshCw size={15} aria-hidden="true" /> Пересчитать граф
        </button>
      }
    >
      {run.status === 'completed' ? null : progress(run)}
      {graphQuery.error ? (
        <p className="mt-error" role="alert">
          Граф не обновился: {graphQuery.error.message}
        </p>
      ) : null}
      {selectedMessageId ? (
        <div className="lab-card">
          <p>Показаны связи только одной реплики, {numberOf(selectedMessageId)}.</p>
          <div className="vw-acts">
            <button type="button" className="vw-btn sm" onClick={() => setSelectedMessageId('')}>
              Показать весь граф
            </button>
          </div>
        </div>
      ) : (
        <GraphHeroCharts
          key={run.snapshot_id}
          corpusId={corpusId}
          snapshotId={run.snapshot_id}
          messages={graph.messages}
          explicitReplies={graph.explicit_replies}
          partial={graph.explicit_replies.length >= graph.page.limit}
          onOpenEvidence={onOpenEvidence}
          onOpenSourceAnchor={onOpenSourceAnchor}
        />
      )}

      <Guesses
        key={selectedMessageId}
        graph={graph}
        messages={messages}
        numberOf={numberOf}
        reviewer={reviewer}
        onReviewer={setReviewer}
        single={Boolean(selectedMessageId)}
        onSingle={setSelectedMessageId}
        onOpen={onOpenEvidence}
        reviewCell={reviewCell}
        error={review.error}
      />

      <Relations graph={graph} messages={messages} onOpen={onOpenEvidence} reviewCell={reviewCell} />
      <SourceReplies graph={graph} messages={messages} onOpen={onOpenEvidence} />

      <MethodSection
        title={
          <>
            {evaluationQuery.data ? 'Точность на эталоне' : 'Точность пока неизвестна'}{' '}
            <MethodTip tip="referenceEvaluation" />
          </>
        }
        sub={
          evaluationQuery.data
            ? 'Эталон разметил один человек, поэтому числа предварительные.'
            : 'Проверить догадки можно только по разметке человека.'
        }
      >
        {evaluationQuery.data ? (
          <Accuracy data={evaluationQuery.data} />
        ) : graphReference?.status === 'frozen' ? (
          <p role="status">
            {evaluationQuery.error
              ? `Оценка не посчиталась: ${evaluationQuery.error.message}`
              : 'Считаем точность…'}
          </p>
        ) : (
          <>
            <NotAvailable title="Полнота, точность, MRR, F1, калибровка">
              {graphReference
                ? `Эталон «${graphReference.name}» ещё не заморожен. Закончите его на экране «Разметка».`
                : 'Эталона ответов ещё нет. До независимой проверки любые цифры точности были бы выдумкой.'}
            </NotAvailable>
            {graphReference ? null : (
              <div className="vw-acts">
                <button
                  type="button"
                  className="vw-btn primary"
                  disabled={createReference.isPending}
                  onClick={() => createReference.mutate()}
                >
                  {createReference.isPending ? 'Создаём…' : 'Создать эталон для графа'}
                </button>
              </div>
            )}
          </>
        )}
        {createReference.error ? (
          <p className="mt-error" role="alert">
            Эталон не создан: {createReference.error.message}
          </p>
        ) : null}
      </MethodSection>

      <div ref={modesRef}>
        <ModesFigure>{runButtons(false)}</ModesFigure>
        {runState}
      </div>

      <MethodTrust
        value={graph}
        report={graph.validity_report}
        completedAt={run.completed_at}
        limits={[
          'Все найденные программой связи предварительные.',
          'Сходство слов — не вероятность ответа.',
          'Если связь не предложена, это не доказывает её отсутствие.',
        ]}
        tech={[
          ['Правила', String(run.configuration.analysis_version ?? '—')],
          ['Порядок догадок', [...new Set(graph.response_candidates.map((edge) => edge.method))].join(', ') || '—'],
          ['Кодировщик', encoder?.status ?? '—'],
          ['Запуск', run.id],
        ]}
      >
        <h3>
          Этапы расчёта <MethodTip tip="runDiagnostics" />
        </h3>
        <ul className="mt-limits">
          {run.tasks.map((task) => (
            <li key={task.id}>
              <code>{task.task_key}</code>: <code>{task.status}</code>, {pctRu(task.progress * 100)}
              {task.error ? `. ${task.error}` : ''}
            </li>
          ))}
        </ul>
      </MethodTrust>
    </MethodPage>
  )
}

type ListProps = {
  graph: ConversationGraph
  messages: Map<string, ConversationGraphMessage>
  onOpen: (messageId: string) => void
}

function Guesses({
  graph,
  messages,
  numberOf,
  reviewer,
  onReviewer,
  single,
  onSingle,
  onOpen,
  reviewCell,
  error,
}: ListProps & {
  numberOf: (id: string) => string
  reviewer: string
  onReviewer: (name: string) => void
  single: boolean
  onSingle: (messageId: string) => void
  reviewCell: (edge: Edge) => ReactNode
  error: Error | null
}) {
  const { groups, known, wrong } = useMemo(() => {
    const target = new Map(
      graph.explicit_replies.map((edge) => [edge.source_message_id, edge.target_message_id]),
    )
    const bySource = new Map<string, ResponseCandidate[]>()
    for (const edge of graph.response_candidates)
      bySource.set(edge.source_message_id, [...(bySource.get(edge.source_message_id) ?? []), edge])
    const all = [...bySource].map(([id, edges]) => {
      const ranked = [...edges].sort((a, b) => a.rank - b.rank)
      const answered = target.get(id)
      return {
        id,
        edges: ranked,
        answered,
        // 0: the source names no addressee, 1: the guess differs from the source, 2: they agree
        order: !answered ? 0 : ranked[0].target_message_id !== answered ? 1 : 2,
      }
    })
    return {
      groups: all.sort((a, b) => a.order - b.order),
      known: all.filter((group) => group.answered).length,
      wrong: all.filter((group) => group.order === 1).length,
    }
  }, [graph.explicit_replies, graph.response_candidates])
  const list = useMore(groups, 3, 10)
  const cut = !single && graph.response_candidates.length >= graph.page.limit

  return (
    <MethodSection
      title={
        <>
          Догадки программы: на что могла отвечать реплика <MethodTip tip="responseCandidates" />
        </>
      }
      sub="Чем больше общих слов, тем выше догадка в списке. Число — сходство слов, а не вероятность."
    >
      {groups.length ? (
        <>
          {known ? (
            <p>
              Догадки можно сверить с источником у {countRu(known, 'реплики', 'реплик', 'реплик')}.{' '}
              {wrong
                ? `В ${countRu(wrong, 'случае', 'случаях', 'случаях')} по словам ближе не та реплика, на которую ответили на самом деле.`
                : 'Везде первой стоит та реплика, на которую и ответили.'}
            </p>
          ) : null}
          <div className="vw-form gr-who">
            <label>
              Проверяющий
              <input
                className="vw-in"
                value={reviewer}
                onChange={(event) => onReviewer(event.target.value)}
              />
            </label>
          </div>
          <ul className="gr-guesses">
            {list.shown.map((group) => {
              const message = messages.get(group.id)
              return (
                <li key={group.id}>
                  <SourceQuote
                    name={message ? `${message.sender_name}, № ${message.external_id}` : undefined}
                    at={message?.sent_at}
                    text={message?.text}
                    messageId={group.id}
                    onOpenEvidence={onOpen}
                  >
                    {single ? null : (
                      <button type="button" className="ov-link" onClick={() => onSingle(group.id)}>
                        Только эта реплика
                      </button>
                    )}
                  </SourceQuote>
                  <div>
                    <ol>
                      {group.edges.map((edge) => (
                        <li key={edge.id}>
                          <span className="ov-note">{edge.rank}</span>
                          <span className="gr-guess">
                            <ReplyText message={messages.get(edge.target_message_id)} onOpen={onOpen} />
                            {edge.target_message_id === group.answered ? (
                              <span className="vw-chip acc">на неё и ответили</span>
                            ) : null}
                          </span>
                          <span className="gr-score">{numRu(edge.raw_score, 3)}</span>
                          <span className="gr-check">{reviewCell(edge)}</span>
                        </li>
                      ))}
                    </ol>
                    <CandidateTech edges={group.edges} numberOf={numberOf} />
                  </div>
                </li>
              )
            })}
          </ul>
          {error ? (
            <p className="mt-error" role="alert">
              Проверка не сохранена: {error.message}
            </p>
          ) : null}
          <MoreButton list={list} />
          {cut ? (
            <p className="ov-note">
              Загружены первые {intRu(graph.response_candidates.length)} догадок, остальных здесь нет.
            </p>
          ) : null}
        </>
      ) : (
        <p>
          Догадок нет. Потоковый проход их не ищет: он читает только явные ответы. Чтобы получить
          догадки, постройте полный граф.
        </p>
      )}
    </MethodSection>
  )
}

function Relations({
  graph,
  messages,
  onOpen,
  reviewCell,
}: ListProps & { reviewCell: (edge: Edge) => ReactNode }) {
  const list = useMore(graph.discourse_relations, 5, 25)
  return (
    <MethodSection
      title={
        <>
          Как реплика относится к предыдущей <MethodTip tip="discourseRelations" />
        </>
      }
      sub="Отношения найдены по правилам. У одной реплики их может быть несколько."
    >
      {list.shown.length ? (
        <MethodTable
          head={['Ответ', 'Отношение', 'На реплику', 'Проверка']}
          minWidth={820}
          rows={list.shown.map((edge) => ({
            key: edge.id,
            cells: [
              <ReplyText key="from" message={messages.get(edge.source_message_id)} onOpen={onOpen} />,
              <span key="kind" className={`vw-chip ${edge.review?.decision === 'confirmed' ? 'ok' : 'dash'}`}>
                {valueRu('discourse_relation', { label: edge.relation_type })}
              </span>,
              <ReplyText key="to" message={messages.get(edge.target_message_id)} onOpen={onOpen} />,
              <span key="check" className="gr-check">
                {reviewCell(edge)}
              </span>,
            ],
          }))}
        />
      ) : (
        <p>Правила не нашли ни одного отношения. Это не доказывает, что их не было.</p>
      )}
      <MoreButton list={list} />
    </MethodSection>
  )
}

function SourceReplies({ graph, messages, onOpen }: ListProps) {
  const list = useMore(graph.explicit_replies, 5, 25)
  return (
    <MethodSection
      title={
        <>
          Явные ответы из источника <MethodTip tip="sourceReplies" />
        </>
      }
      sub="Кто на что ответил, отмечено в самом экспорте. Проверять их не нужно."
    >
      {list.shown.length ? (
        <MethodTable
          head={['Ответ', 'На реплику']}
          rows={list.shown.map((edge) => ({
            key: `${edge.source_message_id}:${edge.target_message_id}`,
            cells: [
              <ReplyText key="from" message={messages.get(edge.source_message_id)} onOpen={onOpen} />,
              <ReplyText key="to" message={messages.get(edge.target_message_id)} onOpen={onOpen} />,
            ],
          }))}
        />
      ) : (
        <p>В источнике ни одна реплика не отмечена как ответ.</p>
      )}
      <MoreButton list={list} />
    </MethodSection>
  )
}
