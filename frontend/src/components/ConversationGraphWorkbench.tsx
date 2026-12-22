import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, GitFork, PauseCircle, Play, RotateCcw, X } from 'lucide-react'
import { useMemo, useState } from 'react'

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
import type {
  AnnotationReview,
  ConversationGraphMessage,
  DiscourseRelation,
  ResponseCandidate,
} from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import type { SourceDeepLink } from '../sourceLinkState'
import { GraphHeroCharts } from './charts/GraphHeroCharts'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { MethodTip } from './MethodTip'
import { CollapsibleFold, EpistemicMark, ValiditySteps } from './ui/EpistemicMarks'

type ConversationGraphWorkbenchProps = {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}

const relationLabels: Record<string, string> = {
  ANSWERS: 'отвечает',
  ELABORATES: 'развивает',
  CONTRASTS: 'противопоставляет',
  ACKNOWLEDGES: 'подтверждает получение',
  CORRECTS: 'исправляет',
  CLARIFIES: 'уточняет',
  ACCEPTS: 'принимает',
  REJECTS: 'отклоняет',
}

function ReviewStatus({ review }: { review: AnnotationReview | null }) {
  if (!review) return <span className="graph-review pending">не проверено</span>
  return <span className={`graph-review ${review.decision}`}>{review.decision}</span>
}

function MessageExcerpt({
  message,
  role,
  onOpen,
}: {
  message: ConversationGraphMessage | undefined
  role: string
  onOpen: () => void
}) {
  if (!message) return <div className="graph-message missing">Источник недоступен</div>
  return (
    <button className="graph-message" type="button" onClick={onOpen}>
      <small>{role} · {message.sender_name} · #{message.external_id}</small>
      <span>{message.text || '∅'}</span>
      <code>revision {message.revision_id.slice(0, 8)} · SHA {message.text_hash.slice(0, 10)}…</code>
    </button>
  )
}

function CandidateFeatures({ edge }: { edge: ResponseCandidate }) {
  const bundle = edge.candidate_features
  if (!bundle) return null
  return (
    <details className="graph-candidate-features">
      <summary>
        Challenger features · {bundle.policy_version} · ranking effect {bundle.ranking_effect}
      </summary>
      <div>
        {Object.entries(bundle.features).map(([name, feature]) => (
          <div key={name}>
            <strong>{name}</strong>
            <span>{feature.availability.status}</span>
            <code>
              {feature.availability.status === 'AVAILABLE'
                ? JSON.stringify(feature.value)
                : feature.availability.reason}
            </code>
          </div>
        ))}
      </div>
    </details>
  )
}

function GraphModeComparisonTable() {
  return (
    <div style={{ overflowX: 'auto', width: '100%' }}>
      <table className="hx-clean-table" aria-label="Сравнение режимов расчёта графа диалога">
        <thead>
          <tr>
            <th>Что сравниваем</th>
            <th>Полный граф</th>
            <th>Потоковый проход (100k+)</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>Явные ответы</strong> (из источника)</td>
            <td><EpistemicMark kind="solid" showLabel={true} label="Есть" /></td>
            <td><EpistemicMark kind="solid" showLabel={true} label="Есть" /></td>
          </tr>
          <tr>
            <td><strong>Согласие, возражение, уточнение</strong></td>
            <td><EpistemicMark kind="dashed" showLabel={true} label="Есть, на проверку" /></td>
            <td><EpistemicMark kind="dashed" showLabel={true} label="Есть, на проверку" /></td>
          </tr>
          <tr>
            <td><strong>Догадки о неотмеченных ответах</strong></td>
            <td><EpistemicMark kind="dashed" showLabel={true} label="Есть, на проверку" /></td>
            <td><EpistemicMark kind="hollow" showLabel={true} label="Не ищет" /></td>
          </tr>
          <tr>
            <td><strong>Сравнений на одну реплику</strong></td>
            <td>До 40 предыдущих реплик</td>
            <td>1 (только явный адресат)</td>
          </tr>
          <tr>
            <td><strong>Размер архива</strong></td>
            <td>До 10 000 сообщений</td>
            <td>100 000+ пачками по 2 000</td>
          </tr>
        </tbody>
      </table>
    </div>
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
  const [visibleSourceLimit, setVisibleSourceLimit] = useState(12)
  const graphQuery = useQuery({
    queryKey: ['conversation-graph', corpusId, selectedMessageId],
    queryFn: () => fetchConversationGraph(corpusId, selectedMessageId || undefined),
    retry: false,
  })
  const setsQuery = useQuery({
    queryKey: ['annotation-sets', corpusId],
    queryFn: () => fetchAnnotationSets(corpusId),
  })
  const graphReference = setsQuery.data?.find(
    (item) => item.sampling_spec?.judgment_protocol === 'single_final_reference_v1',
  )
  const refresh = () => client.invalidateQueries({ queryKey: ['conversation-graph', corpusId] })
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
      setActiveRunId(created.id)
      void refresh()
      void client.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] })
      void client.invalidateQueries({ queryKey: ['participant-portrait', corpusId] })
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

  if (graphQuery.isLoading) {
    return <main className="conversation-graph-empty">Загружаем граф диалога…</main>
  }
  if (graphQuery.error && !run) {
    const activeRun = activeRunQuery.data
    return (
      <main className="conversation-graph-empty hx-method-page" aria-label="Граф диалога">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <h1>Граф диалога ещё не построен</h1>
            <p>
              Покажет, кто кому ответил. Исходные ответы, догадки программы и дискурсивные связи
              останутся отдельными слоями, привязанными к ревизиям сообщений.
            </p>
            <div className="date-slice-actions">
              <button
                type="button"
                className="primary-btn"
                onClick={() => createRun.mutate()}
                disabled={createRun.isPending || createStreamingRun.isPending || Boolean(activeRunId)}
              >
                <Play aria-hidden="true" size={15} />{' '}
                {createRun.isPending ? 'Анализируем…' : 'Построить граф'}
              </button>
              <button
                type="button"
                className="secondary-btn"
                onClick={() => createStreamingRun.mutate()}
                disabled={createRun.isPending || createStreamingRun.isPending || Boolean(activeRunId)}
              >
                <Play aria-hidden="true" size={15} />{' '}
                {createStreamingRun.isPending
                  ? 'Потоковый расчёт…'
                  : 'Быстрый потоковый проход по явным ответам (100k+)'}
              </button>
            </div>
            {activeRun ? (
              <section className="graph-run-card" aria-label="Прогресс графового анализа">
                <strong>{activeRun.status}</strong>
                <span>{Math.round(activeRun.progress * 100)}%</span>
                <button
                  type="button"
                  onClick={() => resumeRun.mutate(activeRun.id)}
                  disabled={activeRun.status === 'completed' || resumeRun.isPending}
                >
                  <RotateCcw size={14} /> Продолжить
                </button>
                <button
                  type="button"
                  onClick={() => cancelRun.mutate(activeRun.id)}
                  disabled={['completed', 'cancelled', 'failed'].includes(activeRun.status)}
                >
                  <PauseCircle size={14} /> Остановить
                </button>
              </section>
            ) : null}
            {createRun.error ? <strong className="annotation-error">{String(createRun.error)}</strong> : null}
            {resumeRun.error ? <strong className="annotation-error">{String(resumeRun.error)}</strong> : null}
            {cancelRun.error ? <strong className="annotation-error">{String(cancelRun.error)}</strong> : null}
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="graph" />
            <figcaption>Дорожка — участник, линия — ответ. Быстрый проход рассчитан на архивы от 100k сообщений.</figcaption>
          </figure>
        </div>

        <div className="hx-method-body">
          <AnalysisPreflight corpusId={corpusId} runType="conversation-graph" includeEncoder />
          <section className="hx-fig">
            <header className="hx-fig-head">
              <h3>Полный граф добавляет догадки, потоковый проход снимает предел размера</h3>
              <p className="hx-fig-sub">
                Оба способа выполняются локально и сохраняют строгое разделение фактов и гипотез.
              </p>
            </header>
            <GraphModeComparisonTable />
          </section>
        </div>
      </main>
    )
  }
  if (!graphQuery.data || !run) return null

  const reviewButtons = (edge: ResponseCandidate | DiscourseRelation) => (
    <div className="graph-review-actions">
      <ReviewStatus review={edge.review} />
      <button
        type="button"
        aria-label="Подтвердить связь"
        onClick={() => review.mutate({ annotationId: edge.annotation_id, decision: 'confirmed' })}
      ><Check /></button>
      <button
        type="button"
        aria-label="Оспорить связь"
        onClick={() => review.mutate({ annotationId: edge.annotation_id, decision: 'disputed' })}
      ><PauseCircle /></button>
      <button
        type="button"
        aria-label="Отклонить связь"
        onClick={() => review.mutate({ annotationId: edge.annotation_id, decision: 'rejected' })}
      ><X /></button>
    </div>
  )

  const totalExplicit = graphQuery.data.explicit_replies.length
  const visibleExplicit = graphQuery.data.explicit_replies.slice(0, visibleSourceLimit)

  return (
    <main className="conversation-graph hx-method-page" aria-label="Граф диалога">
      <MethodPageHeader
        title="Граф диалога"
        lead="Кто кому ответил. Явные ответы взяты из источника, догадки программы и дискурсивные связи лежат отдельно и ждут проверки."
        statusBadge={
          <span className={`hx-chip ${run.status === 'completed' ? 'ok' : 'warn'}`}>
            {run.status} · {Math.round(run.progress * 100)}%
          </span>
        }
        actions={
          <>
            {run.status !== 'completed' ? (
              <>
                <button
                  type="button"
                  className="secondary-small"
                  onClick={() => resumeRun.mutate(run.id)}
                >
                  <RotateCcw size={14} /> Продолжить
                </button>
                <button
                  type="button"
                  className="secondary-small"
                  onClick={() => cancelRun.mutate(run.id)}
                >
                  <PauseCircle size={14} /> Остановить
                </button>
              </>
            ) : null}
            <button
              type="button"
              className="secondary-small"
              onClick={() => createStreamingRun.mutate()}
              disabled={createStreamingRun.isPending}
            >
              <GitFork size={14} />{' '}
              {createStreamingRun.isPending ? 'Пересчитываем…' : 'Потоковый проход (100k+)'}
            </button>
          </>
        }
      />

      <div className="hx-method-body">
        <GraphHeroCharts
          key={graphQuery.data.run.snapshot_id}
          corpusId={corpusId}
          snapshotId={graphQuery.data.run.snapshot_id}
          messages={graphQuery.data.messages}
          explicitReplies={graphQuery.data.explicit_replies}
          onOpenEvidence={onOpenEvidence}
          onOpenSourceAnchor={onOpenSourceAnchor}
        />

        <section className="hx-method-toolbar" aria-label="Параметры проверки графа">
          <label className="hx-inline-field">
            <span>Проверяющий</span>
            <input value={reviewer} onChange={(event) => setReviewer(event.target.value)} />
          </label>
          {selectedMessageId ? (
            <button
              type="button"
              className="secondary-small"
              onClick={() => setSelectedMessageId('')}
            >
              Показать весь граф
            </button>
          ) : null}
          <span className="hx-toolbar-meta">
            Энкодер: {run.tasks.find((task) => task.task_key === 'encoder_challenger')?.status ?? '—'}
          </span>
        </section>

        <section className="graph-section">
          <header>
            <h2 className="method-heading">
              Кандидаты ответа <MethodTip tip="responseCandidates" />
            </h2>
            <span>RESPONDS_TO · не калибровано ({graphQuery.data.response_candidates.length})</span>
          </header>
          {graphQuery.data.response_candidates.length === 0 ? (
            <p className="graph-empty-row">
              В потоковом режиме догадки о неотмеченных ответах не строятся — анализируются только
              явные ответы из источника.
            </p>
          ) : (
            graphQuery.data.response_candidates.map((edge) => (
              <article className="graph-edge" key={edge.id}>
                <MessageExcerpt
                  message={messages.get(edge.source_message_id)}
                  role="сообщение"
                  onOpen={() => {
                    setSelectedMessageId(edge.source_message_id)
                    onOpenEvidence(edge.source_message_id)
                  }}
                />
                <div className="graph-edge-label">
                  <strong>#{edge.rank}</strong>
                  <span>{edge.raw_score.toFixed(3)}</span>
                  <small>{edge.method}</small>
                  <i className={edge.proposal_eligible ? 'eligible' : 'ranking-only'}>
                    {edge.proposal_eligible ? 'relation candidate' : 'ranking only'}
                  </i>
                  <small>{edge.eligibility_reasons.join(' · ')}</small>
                  {edge.measurement_uncertainty ? (
                    <small>
                      uncertainty {edge.measurement_uncertainty.validity_state}
                      {' · '}endpoint {edge.measurement_uncertainty.endpoint_state}
                      {' · '}probability {String(edge.probability_status?.status ?? 'unavailable')}
                      {' · '}sampling {String(edge.sampling_eligibility?.status ?? 'unavailable')}
                    </small>
                  ) : null}
                </div>
                <MessageExcerpt
                  message={messages.get(edge.target_message_id)}
                  role="кандидат"
                  onOpen={() => onOpenEvidence(edge.target_message_id)}
                />
                <CandidateFeatures edge={edge} />
                {reviewButtons(edge)}
              </article>
            ))
          )}
        </section>

        <section className="graph-section">
          <header>
            <h2 className="method-heading">
              Дискурсивные отношения <MethodTip tip="discourseRelations" />
            </h2>
            <span>
              правила · допускают множественность ({graphQuery.data.discourse_relations.length})
            </span>
          </header>
          {graphQuery.data.discourse_relations.length === 0 ? (
            <p className="graph-empty-row">Дискурсивных отношений в этой выборке не обнаружено.</p>
          ) : (
            graphQuery.data.discourse_relations.map((edge) => (
              <article className="graph-edge" key={edge.id}>
                <MessageExcerpt
                  message={messages.get(edge.source_message_id)}
                  role="источник"
                  onOpen={() => onOpenEvidence(edge.source_message_id)}
                />
                <div className="graph-edge-label discourse">
                  <strong>{relationLabels[edge.relation_type] ?? edge.relation_type}</strong>
                  <small>{edge.relation_type}</small>
                </div>
                <MessageExcerpt
                  message={messages.get(edge.target_message_id)}
                  role="цель"
                  onOpen={() => onOpenEvidence(edge.target_message_id)}
                />
                {reviewButtons(edge)}
              </article>
            ))
          )}
        </section>

        <section className="graph-section">
          <header>
            <h2 className="method-heading">
              Исходные ответы <MethodTip tip="sourceReplies" />
            </h2>
            <span>
              REPLIES_TO · источник ({totalExplicit})
            </span>
          </header>
          {visibleExplicit.length ? (
            <>
              {visibleExplicit.map((edge) => (
                <article
                  className="graph-edge source-edge"
                  key={`${edge.source_message_id}:${edge.target_message_id}`}
                >
                  <MessageExcerpt
                    message={messages.get(edge.source_message_id)}
                    role="ответ"
                    onOpen={() => onOpenEvidence(edge.source_message_id)}
                  />
                  <strong>REPLIES_TO</strong>
                  <MessageExcerpt
                    message={messages.get(edge.target_message_id)}
                    role="цель"
                    onOpen={() => onOpenEvidence(edge.target_message_id)}
                  />
                  {edge.measurement_uncertainty ? (
                    <small>
                      uncertainty {edge.measurement_uncertainty.validity_state} · probability
                      unavailable · sampling unavailable
                    </small>
                  ) : null}
                </article>
              ))}
              {totalExplicit > visibleExplicit.length ? (
                <div className="hx-show-more-bar">
                  <button
                    type="button"
                    className="secondary-small"
                    onClick={() => setVisibleSourceLimit((n) => n + 25)}
                  >
                    Показать ещё 25 из {totalExplicit - visibleExplicit.length}
                  </button>
                </div>
              ) : null}
            </>
          ) : (
            <p className="graph-empty-row">В этой выборке нет исходных reply-связей.</p>
          )}
        </section>

        <section className="graph-section graph-evaluation">
          <header>
            <h2 className="method-heading">
              Reference evaluation <MethodTip tip="referenceEvaluation" />
            </h2>
            <span>single-human provisional</span>
          </header>
          {!graphReference ? (
            <div className="graph-evaluation-empty">
              <p>
                Эталонный набор ответов ещё не создан — полнота, точность, MRR, F1 и калибровка
                пока неизвестны.
              </p>
              <button
                type="button"
                className="primary-small"
                onClick={() => createReference.mutate()}
              >
                Создать reference-набор
              </button>
            </div>
          ) : graphReference.status !== 'frozen' ? (
            <div className="graph-evaluation-empty">
              <p>
                {graphReference.name} · {graphReference.status}. Завершите FINAL-разметку и
                заморозьте набор во вкладке «Разметка».
              </p>
            </div>
          ) : evaluationQuery.data ? (
            <div className="graph-evaluation-grid">
              <div>
                <span>Reference split</span>
                <strong>{evaluationQuery.data.reference_population.split}</strong>
              </div>
              <div>
                <span>Candidate recall</span>
                <strong>{evaluationQuery.data.candidate_generation.recall?.toFixed(3) ?? '—'}</strong>
              </div>
              <div>
                <span>Candidate precision</span>
                <strong>
                  {evaluationQuery.data.candidate_generation.precision?.toFixed(3) ?? '—'}
                </strong>
              </div>
              <div>
                <span>MRR</span>
                <strong>
                  {evaluationQuery.data.reply_ranking[
                    'lexical-cosine-ru@0.1.0'
                  ]?.mean_reciprocal_rank?.toFixed(3) ?? '—'}
                </strong>
              </div>
              <div>
                <span>Out-of-window misses</span>
                <strong>
                  {evaluationQuery.data.candidate_generation.out_of_window_native_misses ?? '—'}
                </strong>
              </div>
              <div>
                <span>Discourse precision</span>
                <strong>{evaluationQuery.data.discourse.precision?.toFixed(3) ?? '—'}</strong>
              </div>
              <div>
                <span>Discourse recall</span>
                <strong>{evaluationQuery.data.discourse.recall?.toFixed(3) ?? '—'}</strong>
              </div>
              <div>
                <span>Discourse F1</span>
                <strong>{evaluationQuery.data.discourse.f1?.toFixed(3) ?? '—'}</strong>
              </div>
              <div>
                <span>Calibration</span>
                <strong>{evaluationQuery.data.calibration.reason}</strong>
              </div>
              <div>
                <span>Candidate policy</span>
                <strong>{String(evaluationQuery.data.candidate_policy?.version ?? 'legacy')}</strong>
              </div>
              <div>
                <span>Feature policy</span>
                <strong>
                  {String(evaluationQuery.data.candidate_feature_policy?.version ?? 'legacy')}
                </strong>
              </div>
            </div>
          ) : (
            <div className="graph-evaluation-empty">
              <p>Evaluation недоступна: {String(evaluationQuery.error ?? 'загрузка')}</p>
            </div>
          )}
        </section>

        <section className="graph-section">
          <header>
            <h2 className="method-heading">
              Run diagnostics <MethodTip tip="runDiagnostics" />
            </h2>
            <span>{run.configuration.analysis_version as string}</span>
          </header>
          <div className="graph-task-grid">
            {run.tasks.map((task) => (
              <article key={task.id}>
                <strong>{task.task_key}</strong>
                <span>
                  {task.status} · {Math.round(task.progress * 100)}%
                </span>
                {task.error ? <small>{task.error}</small> : null}
              </article>
            ))}
          </div>
        </section>

        <section className="graph-section">
          <CollapsibleFold
            title="Полный граф vs потоковый проход (100k+)"
            takeaway="Сравнение возможностей и пределов двух режимов расчёта"
          >
            <GraphModeComparisonTable />
          </CollapsibleFold>
          <div style={{ marginTop: '14px' }}>
            <ValiditySteps
              steps={[
                {
                  label: 'Расчёт',
                  detail: `Явные ответы и правила дискурса построены (${run.status})`,
                  state: run.status === 'completed' ? 'done' : 'provisional',
                },
                {
                  label: 'Проверка источника',
                  detail: 'Кандидаты и дискурсивные связи предварительные — требуют ручной проверки',
                  state: 'provisional',
                },
                {
                  label: 'Научная валидность',
                  detail:
                    graphReference?.status === 'frozen'
                      ? 'Эталон заморожен'
                      : 'Эталонный набор ответов ещё не заморожен',
                  state: graphReference?.status === 'frozen' ? 'done' : 'pending',
                },
              ]}
            />
          </div>
        </section>

        <ArtifactDetails value={graphQuery.data} />
      </div>
    </main>
  )
}
