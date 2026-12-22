import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Braces, PauseCircle, Play, RotateCcw } from 'lucide-react'
import { useState } from 'react'

import {
  cancelLinguisticRun,
  createLinguisticRun,
  fetchCorpusLinguisticsSummary,
  fetchLinguisticRun,
  fetchMessageLinguistics,
  resumeLinguisticRun,
} from '../api/client'
import type { LinguisticAnnotation, MessageItem } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { WordReadingStrip } from './linguistics/WordReadingStrip'
import { MethodTip } from './MethodTip'
import { ValiditySteps } from './ui/EpistemicMarks'

type LinguisticWorkbenchProps = {
  corpusId: string
  messages: MessageItem[]
  initialMessageId: string
  onOpenEvidence: (messageId: string) => void
}

type Token = {
  id: number
  text: string
  lemma: string
  upos: string
  grammemes: string[]
  start_codepoint: number
  end_codepoint: number
  pos_mapping?: string
  language_route?: {
    route: string
    basis: string
    morphology_supported: boolean
    routing_uncertainty?: {
      status: string
      reason: string
      validated_language_id: boolean
    }
  }
  morphology?: {
    status: string
    policy_version: string
    reason?: string
    selection_rule: string | null
    selected_index: number | null
    score_semantics: string
    alternatives: Array<{
      index: number
      lemma: string
      opencorpora_pos: string | null
      upos: string
      grammemes: string[]
      score: number
      analyzer_methods: string[]
    }>
  }
}

type LanguageRouting = {
  schema: string
  policy_version: string
  message_route: string
  language_id_status: string
  score_semantics: string
  route_counts: Record<string, number>
  spans: Array<{
    start_codepoint: number
    end_codepoint: number
    text: string
    route: string
    basis: string
    morphology_supported: boolean
    routing_uncertainty?: {
      status: string
      reason: string
      validated_language_id: boolean
    }
  }>
}

type LinguisticFeatures = {
  tokens: Token[]
  language_routing?: LanguageRouting
  noun_phrases: Array<{ start_codepoint: number; end_codepoint: number; token_ids: number[] }>
  negation_scopes: Array<{
    marker_token_id: number
    governed_token_id: number | null
    status: string
  }>
  modals: Array<{ token_id: number; lemma: string }>
  capability_status: Record<string, string>
}

type EntityMention = {
  mention_id: string
  text: string
  entity_type: string
  source_basis: string
  start_codepoint: number
  end_codepoint: number
  resolution_status: string
}

function annotationByKind(
  annotations: LinguisticAnnotation[] | undefined,
  kind: string,
): LinguisticAnnotation[] {
  return annotations?.filter((annotation) => annotation.kind === kind) ?? []
}

export function LinguisticWorkbench({
  corpusId,
  messages,
  initialMessageId,
  onOpenEvidence,
}: LinguisticWorkbenchProps) {
  const client = useQueryClient()
  const [selectedMessageId, setSelectedMessageId] = useState(initialMessageId)
  const [activeRunId, setActiveRunId] = useState('')
  const effectiveMessageId = selectedMessageId || initialMessageId || messages[0]?.id || ''
  const analysisQuery = useQuery({
    queryKey: ['message-linguistics', corpusId, effectiveMessageId],
    queryFn: () => fetchMessageLinguistics(corpusId, effectiveMessageId),
    enabled: Boolean(effectiveMessageId),
    retry: false,
  })
  const summaryQuery = useQuery({
    queryKey: ['corpus-linguistics-summary', corpusId],
    queryFn: () => fetchCorpusLinguisticsSummary(corpusId),
    enabled: Boolean(corpusId && analysisQuery.isSuccess),
    retry: false,
    staleTime: 60_000,
  })
  const validSummary =
    summaryQuery.data &&
    summaryQuery.data.totals &&
    typeof summaryQuery.data.totals.total_words === 'number' &&
    Array.isArray(summaryQuery.data.messages)
      ? summaryQuery.data
      : null
  const guessesByMsgId = new Map(
    (validSummary?.messages ?? []).map((m) => [m.message_id, m.guessed_count]),
  )
  const activeRunQuery = useQuery({
    queryKey: ['linguistic-run', activeRunId],
    queryFn: () => fetchLinguisticRun(activeRunId),
    enabled: Boolean(activeRunId),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status && ['completed', 'failed', 'cancelled'].includes(status) ? false : 500
    },
  })
  const resumeRun = useMutation({
    mutationFn: (runId: string) => resumeLinguisticRun(runId),
    onSuccess: async (run) => {
      client.setQueryData(['linguistic-run', run.id], run)
      if (run.status === 'completed') {
        await client.invalidateQueries({ queryKey: ['message-linguistics', corpusId] })
        setActiveRunId('')
      }
    },
  })
  const cancelRun = useMutation({
    mutationFn: (runId: string) => cancelLinguisticRun(runId),
    onSuccess: (run) => client.setQueryData(['linguistic-run', run.id], run),
  })
  const createRun = useMutation({
    mutationFn: () => createLinguisticRun(corpusId, false),
    onSuccess: (run) => {
      setActiveRunId(run.id)
      client.setQueryData(['linguistic-run', run.id], run)
      resumeRun.mutate(run.id)
    },
  })

  if (analysisQuery.error && !analysisQuery.data) {
    const activeRun = activeRunQuery.data
    return (
      <main className="linguistic-empty" aria-label="Лингвистический анализ">
        <Braces aria-hidden="true" />
        <h1>Лингвистические признаки ещё не рассчитаны</h1>
        <p>
          Локальная базовая обработка добавит токены, леммы, части речи, морфологию,
          языковые маркеры и неопределённые кандидаты кореференции.
        </p>
        <AnalysisPreflight corpusId={corpusId} runType="linguistic-analysis" />
        {activeRun ? (
          <section className="graph-run-card" aria-label="Прогресс лингвистического анализа">
            <strong>{activeRun.status}</strong>
            <span>{Math.round(activeRun.progress * 100)}%</span>
            <button
              type="button"
              onClick={() => resumeRun.mutate(activeRun.id)}
              disabled={activeRun.status === 'completed' || resumeRun.isPending}
            >
              <RotateCcw /> Продолжить
            </button>
            <button
              type="button"
              onClick={() => cancelRun.mutate(activeRun.id)}
              disabled={['completed', 'cancelled', 'failed'].includes(activeRun.status)}
            >
              <PauseCircle /> Остановить
            </button>
          </section>
        ) : null}
        <button
          type="button"
          onClick={() => createRun.mutate()}
          disabled={createRun.isPending || Boolean(activeRunId)}
        >
          <Play /> {createRun.isPending ? 'Анализируем…' : 'Запустить анализ'}
        </button>
        {resumeRun.error ? <p>{String(resumeRun.error)}</p> : null}
        {cancelRun.error ? <p>{String(cancelRun.error)}</p> : null}
      </main>
    )
  }
  if (analysisQuery.isLoading || !analysisQuery.data) {
    return <main className="linguistic-empty">Загружаем лингвистический слой…</main>
  }

  const analysis = analysisQuery.data
  const featureAnnotation = annotationByKind(analysis.annotations, 'linguistic_features')[0]
  const features = featureAnnotation?.value as LinguisticFeatures | undefined
  const routingAnnotation = annotationByKind(analysis.annotations, 'language_routing')[0]
  const routing = (routingAnnotation?.value as LanguageRouting | undefined)
    ?? features?.language_routing
  const mentions = annotationByKind(analysis.annotations, 'entity_mention')
  const coreference = annotationByKind(analysis.annotations, 'coreference_candidates')
  const parser = annotationByKind(analysis.annotations, 'linguistic_parser_output')[0]
  const selectedMessage = messages.find((message) => message.id === effectiveMessageId)
  const parserTask = analysis.run.tasks.find((task) => task.task_key === 'local_parser')

  return (
    <main className="linguistic-workbench" aria-label="Лингвистический анализ">
      <header className="linguistic-header hx-ling-header">
        <div>
          <h1>Лингвистика</h1>
          <p>
            Что программа увидела в словах: начальная форма, часть речи, отрицания, упоминания. Это
            гипотезы о тексте, а не о человеке.
          </p>
        </div>
        <div className="hx-ling-status">
          <strong>
            {analysis.run.status} · {Math.round(analysis.run.progress * 100)}%
          </strong>
          <small>
            parser: {parserTask?.status ?? '—'} · rev {analysis.revision_id.slice(0, 8)}
          </small>
        </div>
      </header>
      <div className="linguistic-layout">
        <aside className="linguistic-message-list">
          {messages.map((message) => {
            const guessCount = guessesByMsgId.get(message.id) ?? 0
            return (
              <button
                className={message.id === effectiveMessageId ? 'selected' : ''}
                key={message.id}
                type="button"
                onClick={() => setSelectedMessageId(message.id)}
              >
                <small className="hx-ling-msg-meta">
                  <span>
                    {message.sender_name}, № {message.external_id}
                  </span>
                  {guessCount > 0 ? (
                    <b className="hx-ling-guess-badge">догадок: {guessCount}</b>
                  ) : null}
                </small>
                <span>{message.text || '∅'}</span>
              </button>
            )
          })}
        </aside>
        <section className="linguistic-analysis-pane">
          {features?.tokens ? (
            <WordReadingStrip
              key={effectiveMessageId}
              tokens={features.tokens}
              messageAuthor={selectedMessage?.sender_name}
              messageExternalId={selectedMessage?.external_id}
              onOpenSource={() => onOpenEvidence(effectiveMessageId)}
            />
          ) : (
            <article className="linguistic-source">
              <header>
                <strong>{selectedMessage?.sender_name}</strong>
                <button type="button" onClick={() => onOpenEvidence(effectiveMessageId)}>
                  Открыть источник
                </button>
              </header>
              <p>{selectedMessage?.text}</p>
              <code>revision {analysis.revision_id}</code>
            </article>
          )}

          {validSummary ? (
            <section className="hx-fig hx-ling-archive" aria-label="Сводка разбора по всему архиву">
              <header className="hx-fig-head">
                <h3>
                  По всему снимку:{' '}
                  {validSummary.totals.guessed_count > 0
                    ? `${validSummary.totals.guessed_count} слов по догадке из ${validSummary.totals.total_words.toLocaleString('ru-RU')}`
                    : `все ${validSummary.totals.dict_count.toLocaleString('ru-RU')} слов из словаря`}
                </h3>
                <p className="hx-fig-sub">
                  В словаре: {validSummary.totals.dict_count.toLocaleString('ru-RU')} · По догадке:{' '}
                  {validSummary.totals.guessed_count.toLocaleString('ru-RU')} · Не разобрано:{' '}
                  {validSummary.totals.unparsed_count.toLocaleString('ru-RU')} · Прочитано неверно:
                  неизвестно (нужна ручная проверка).
                </p>
              </header>

              {validSummary.guesses.length > 0 ? (
                <div className="hx-guess-table-wrap">
                  <table className="hx-guess-table">
                    <thead>
                      <tr>
                        <th>Слово</th>
                        <th>Начальная форма (догадка)</th>
                        <th>Часть речи</th>
                        <th>Встречается</th>
                        <th>Реплики</th>
                      </tr>
                    </thead>
                    <tbody>
                      {validSummary.guesses.slice(0, 20).map((g) => (
                        <tr key={`${g.surface}-${g.lemma}-${g.upos}`}>
                          <td>
                            <b>{g.surface}</b>
                          </td>
                          <td>{g.lemma}</td>
                          <td>
                            <code>{g.upos}</code>
                          </td>
                          <td className="hx-num">{g.count}</td>
                          <td>
                            <span className="hx-guess-refs">
                              {g.message_ids.slice(0, 6).map((mid, idx) => (
                                <button
                                  key={mid}
                                  type="button"
                                  className="hx-guess-ref-btn"
                                  onClick={() => setSelectedMessageId(mid)}
                                >
                                  № {g.external_ids[idx] || idx + 1}
                                </button>
                              ))}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </section>
          ) : null}

          {routing ? (
            <section className="linguistic-panel">
              <header>
                <h2 className="method-heading">Языковая маршрутизация <MethodTip tip="languageRouting" /></h2>
                <span>{routing.policy_version}</span>
              </header>
              <div className="language-routing-summary">
                <div><span>Маршрут сообщения</span><strong>{routing.message_route}</strong></div>
                <div><span>Статус language ID</span><strong>{routing.language_id_status}</strong></div>
                <div><span>Семантика score</span><strong>{routing.score_semantics}</strong></div>
              </div>
              <div className="language-routing-spans">
                {routing.spans.map((span) => (
                  <article key={`${span.start_codepoint}:${span.end_codepoint}:${span.route}`}>
                    <strong>{span.text}</strong>
                    <code>{span.route}</code>
                    <small>{span.basis}</small>
                    {span.routing_uncertainty ? (
                      <small>{span.routing_uncertainty.status} · {span.routing_uncertainty.reason}</small>
                    ) : null}
                    <i>{span.start_codepoint}:{span.end_codepoint}</i>
                  </article>
                ))}
              </div>
            </section>
          ) : null}

          <section className="linguistic-panel">
            <header><h2 className="method-heading">Токены и морфология <MethodTip tip="tokensMorphology" /></h2><span>pymorphy3 baseline</span></header>
            <div className="token-table" role="table" aria-label="Токены и морфология">
              {features?.tokens.map((token) => (
                <div role="row" key={token.id}>
                  <strong>{token.text}</strong>
                  <span>{token.lemma}</span>
                  <code>{token.upos}</code>
                  <small>
                    {token.language_route?.route ?? 'legacy'} · {token.grammemes.join(' · ') || '—'}
                  </small>
                  <i>{token.start_codepoint}:{token.end_codepoint}</i>
                </div>
              ))}
            </div>
          </section>

          <section className="linguistic-panel">
            <header>
              <h2 className="method-heading">Морфологическая неоднозначность <MethodTip tip="morphologyAlternatives" /></h2>
              <span>pymorphy3 alternatives</span>
            </header>
            {features?.tokens.some((token) => (token.morphology?.alternatives.length ?? 0) > 1) ? (
              features.tokens
                .filter((token) => (token.morphology?.alternatives.length ?? 0) > 1)
                .map((token) => (
                  <details className="morphology-alternatives" key={token.id}>
                    <summary>{token.text} · selected #{token.morphology?.selected_index ?? '—'}</summary>
                    <small>{token.morphology?.score_semantics}</small>
                    <pre>{JSON.stringify(token.morphology?.alternatives, null, 2)}</pre>
                  </details>
                ))
            ) : <p className="linguistic-empty-row">Для сообщения нет токенов с несколькими морфологическими разборами.</p>}
          </section>

          <div className="linguistic-columns">
            <section className="linguistic-panel">
              <header><h2 className="method-heading">Интерпретируемые признаки <MethodTip tip="interpretableFeatures" /></h2></header>
              <dl>
                <div><dt>Именные группы</dt><dd>{features?.noun_phrases.length ?? 0}</dd></div>
                <div><dt>Области отрицания</dt><dd>{features?.negation_scopes.length ?? 0}</dd></div>
                <div><dt>Модальные маркеры</dt><dd>{features?.modals.length ?? 0}</dd></div>
              </dl>
              <pre>{JSON.stringify({ noun_phrases: features?.noun_phrases, negation_scopes: features?.negation_scopes, modals: features?.modals }, null, 2)}</pre>
              <div className="capability-grid">
                {Object.entries(features?.capability_status ?? {}).map(([name, status]) => (
                  <span className={status.startsWith('unavailable') ? 'unavailable' : ''} key={name}>
                    {name}<strong>{status}</strong>
                  </span>
                ))}
              </div>
            </section>
            <section className="linguistic-panel">
              <header><h2 className="method-heading">Упоминания сущностей <MethodTip tip="entityMentions" /></h2><span>{mentions.length}</span></header>
              <div className="entity-list">
                {mentions.map((annotation) => {
                  const mention = annotation.value as EntityMention
                  return (
                    <article key={annotation.id}>
                      <strong>{mention.text}</strong><span>{mention.entity_type}</span>
                      <small>{mention.source_basis} · {mention.resolution_status}</small>
                    </article>
                  )
                })}
              </div>
            </section>
          </div>

          <section className="linguistic-panel">
            <header><h2 className="method-heading">Кандидаты кореференции <MethodTip tip="coreference" /></h2><span>не калибровано</span></header>
            {coreference.length ? coreference.map((annotation) => (
              <article className="coreference-row" key={annotation.id}>
                <strong>{String(annotation.value.mention_id)}</strong>
                <span>принятая цель: отсутствует</span>
                <code>{JSON.stringify(annotation.alternatives)}</code>
              </article>
            )) : <p className="linguistic-empty-row">Для сообщения нет предложенных антецедентов.</p>}
          </section>

          {parser ? (
            <section className="linguistic-panel">
              <header><h2 className="method-heading">Локальный dependency / NER / SRL <MethodTip tip="localParser" /></h2><span>pinned model</span></header>
              <pre>{JSON.stringify(parser.value, null, 2)}</pre>
            </section>
          ) : null}
          <ValiditySteps
            steps={[
              {
                label: 'Расчёт',
                detail: `pymorphy3 и правила отработали (${analysis.run.status})`,
                state: analysis.run.status === 'completed' ? 'done' : 'provisional',
              },
              {
                label: 'Проверка источника',
                detail: 'Догадки и выбор омонимов не проверены вручную',
                state: 'provisional',
              },
              {
                label: 'Научная валидность',
                detail: 'Доля ошибок разбора в этом корпусе неизвестна',
                state: 'pending',
              },
            ]}
          />
          <ArtifactDetails value={analysis} />
        </section>
      </div>
    </main>
  )
}
