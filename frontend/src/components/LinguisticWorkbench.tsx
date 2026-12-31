import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type ReactNode } from 'react'

import {
  cancelLinguisticRun,
  createLinguisticRun,
  fetchCorpusLinguisticsSummary,
  fetchLinguisticRun,
  fetchMessageLinguistics,
  resumeLinguisticRun,
} from '../api/client'
import type { LinguisticAnalysis, LinguisticAnnotation, MessageItem } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { CollectionPagination } from './CollectionPagination'
import { ArchiveWords } from './linguistics/ArchiveWords'
import {
  classifyTokenOrigin,
  otherLemmas,
  posRu,
  selectedReading,
  type LinguisticToken,
} from './linguistics/tokens'
import { WordReadingStrip } from './linguistics/WordReadingStrip'
import { MethodTip } from './MethodTip'
import { usePagedItems } from './pagedCollection'
import { intRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
  MethodLoading,
  MethodSection,
  MethodTable,
  MethodTrust,
  RunButton,
} from './ui/MethodFrame'
import { revealCard } from './ui/revealCard'
import { RunProgress } from './ui/RunProgress'
import { SkeletonBox, SkeletonLines } from './ui/Skeleton'

type LinguisticWorkbenchProps = {
  corpusId: string
  messages: MessageItem[]
  initialMessageId: string
  onOpenEvidence: (messageId: string) => void
}

const LABEL = 'Лингвистический анализ'
const LIST_SIZE = 12
const ORIGINS = { dict: 'словарь', guessed: 'догадка', unparsed: 'не разобрано', punct: 'знак' }
const ENTITIES: Record<string, string> = {
  PERSON: 'человек',
  LOCATION: 'место',
  ORGANIZATION: 'организация',
  PRODUCT: 'марка',
  PRONOUN: 'местоимение',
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
  tokens: LinguisticToken[]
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
        await client.invalidateQueries({ queryKey: ['corpus-linguistics-summary', corpusId] })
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

  const mainRef = useRef<HTMLDivElement>(null)
  const list = usePagedItems(messages, LIST_SIZE)
  const select = (messageId: string) => {
    setSelectedMessageId(messageId)
    const at = messages.findIndex((message) => message.id === messageId)
    if (at >= 0) list.setPage(Math.floor(at / LIST_SIZE))
    for (const box of ['.vw-page', '.app-main'])
      mainRef.current?.closest(box)?.scrollTo?.({ top: 0 })
    revealCard(mainRef.current)
  }

  if (analysisQuery.isLoading && !validSummary)
    return <MethodLoading label={LABEL}>Загружаем разбор…</MethodLoading>
  if (!analysisQuery.data && !validSummary) {
    const activeRun = activeRunQuery.data
    const runError = createRun.error ?? resumeRun.error ?? cancelRun.error
    return (
      <MethodEmpty
        label={LABEL}
        title="Слова ещё не разобраны"
        text="Программа найдёт у каждого слова начальную форму и часть речи, отметит отрицания и упоминания. Всё считается на компьютере, где запущена Hetaira."
        kind="linguistics"
        caption="Под каждым словом будет то, что программа в нём увидела."
        action={
          <div className="vw-acts">
            <RunButton
              primary
              pending={createRun.isPending}
              blocked={Boolean(activeRunId)}
              onRun={() => createRun.mutate()}
            >
              Разобрать слова
            </RunButton>
          </div>
        }
      >
        {activeRun ? (
          <RunProgress
            label="Прогресс лингвистического анализа"
            run={activeRun}
            busy={resumeRun.isPending || cancelRun.isPending}
            onResume={(id) => resumeRun.mutate(id)}
            onStop={(id) => cancelRun.mutate(id)}
          />
        ) : null}
        {runError ? (
          <p className="mt-error" role="alert">
            Разбор не выполнен: {runError.message}
          </p>
        ) : null}
        <AnalysisPreflight corpusId={corpusId} runType="linguistic-analysis" />
      </MethodEmpty>
    )
  }

  const analysis = analysisQuery.data
  const selectedMessage = messages.find((message) => message.id === effectiveMessageId)
  const externalId =
    selectedMessage?.external_id ??
    validSummary?.messages.find((message) => message.message_id === effectiveMessageId)?.external_id

  return (
    <main className="vw-page mt-page lg-page" aria-label={LABEL}>
      <aside className="vw-list" aria-label="Реплики">
        <h2>
          Реплики <small>{intRu(messages.length)}</small>
        </h2>
        <div className="vw-picks">
          {list.items.map((message) => {
            const guesses = guessesByMsgId.get(message.id) ?? 0
            return (
              <button
                key={message.id}
                type="button"
                aria-current={message.id === effectiveMessageId}
                onClick={() => select(message.id)}
              >
                <span className="vw-pick-text">
                  <small>
                    {message.sender_name}, № {message.external_id}
                    {guesses ? <b className="lg-count"> догадок: {guesses}</b> : null}
                  </small>
                  <span className="lg-line">{message.text || 'Без текста'}</span>
                </span>
              </button>
            )
          })}
        </div>
        <CollectionPagination label="реплики" pagination={list} />
      </aside>
      <div className="vw-main" ref={mainRef}>
        <header className="vw-head">
          <div>
            <h1>Лингвистика</h1>
            <p className="vw-lead">
              Что программа увидела в словах: начальная форма, часть речи, отрицания, упоминания.
              Это гипотезы о тексте, а не о человеке.
            </p>
          </div>
        </header>
        {analysis ? (
          <MessageWords
            key={effectiveMessageId}
            analysis={analysis}
            author={selectedMessage?.sender_name}
            externalId={externalId}
            onOpenSource={() => onOpenEvidence(effectiveMessageId)}
          />
        ) : analysisQuery.error ? (
          <p className="mt-error" role="alert">
            Разбор реплики не загрузился: {analysisQuery.error.message}
          </p>
        ) : (
          <SkeletonBox label="Загружаем разбор реплики…"><SkeletonLines rows={4} /></SkeletonBox>
        )}
        {validSummary ? (
          <ArchiveWords
            summary={validSummary}
            messages={messages}
            selectedId={effectiveMessageId}
            onSelect={select}
          />
        ) : summaryQuery.error ? (
          <p className="ov-note">Сводка по архиву не загрузилась: {summaryQuery.error.message}</p>
        ) :summaryQuery.isFetching ? (
          <p className="ov-note" role="status">
            Считаем догадки по всему архиву…
          </p>
        ) : null}
        {analysis ? <MessageFindings analysis={analysis} externalId={externalId} /> : null}
        {analysis ? <Trust analysis={analysis} /> : null}
      </div>
    </main>
  )
}

const featuresOf = (analysis: LinguisticAnalysis) =>
  annotationByKind(analysis.annotations, 'linguistic_features')[0]?.value as
    | LinguisticFeatures
    | undefined

function MessageWords({
  analysis,
  author,
  externalId,
  onOpenSource,
}: {
  analysis: LinguisticAnalysis
  author?: string
  externalId?: string
  onOpenSource: () => void
}) {
  const tokens = featuresOf(analysis)?.tokens ?? []
  const words = tokens.filter((token) => classifyTokenOrigin(token) !== 'punct')
  return (
    <>
      <WordReadingStrip
        tokens={tokens}
        messageAuthor={author}
        messageExternalId={externalId}
        onOpenSource={onOpenSource}
      />
      {words.length ? (
        <section className="lg-fold" aria-label="Токены и морфология">
          <Fold title={`Все слова реплики таблицей: ${words.length}`}>
            <MethodTable
              head={['Слово', 'Начальная форма', 'Часть речи', 'Откуда', 'Разборов', 'Знаки']}
              numeric={[4, 5]}
              minWidth={620}
              rows={words.map((token) => {
                const others = otherLemmas(token)
                return {
                  key: String(token.id),
                  cells: [
                    token.text,
                    `${token.lemma}${others.length ? ` или ${others.join(', ')}` : ''}`,
                    posRu(token.upos, selectedReading(token)?.opencorpora_pos),
                    ORIGINS[classifyTokenOrigin(token)],
                    token.morphology?.alternatives.length || '—',
                    `${token.start_codepoint}–${token.end_codepoint}`,
                  ],
                }
              })}
            />
          </Fold>
        </section>
      ) : null}
    </>
  )
}

function MessageFindings({
  analysis,
  externalId,
}: {
  analysis: LinguisticAnalysis
  externalId?: string
}) {
  const features = featuresOf(analysis)
  if (!features) return null
  const mentions = annotationByKind(analysis.annotations, 'entity_mention').map(
    (item) => item.value as EntityMention,
  )
  const parsed = annotationByKind(analysis.annotations, 'linguistic_parser_output').length > 0
  const word = (id: number | null) => features.tokens.find((token) => token.id === id)?.text
  const words = (ids: number[]) => ids.map(word).filter(Boolean).join(' ')
  const rows: Array<{ name: string; tip: Parameters<typeof MethodTip>[0]['tip']; items: ReactNode[] }> = [
    {
      name: 'Именные группы',
      tip: 'interpretableFeatures',
      items: features.noun_phrases.map((item) => words(item.token_ids)),
    },
    {
      name: 'Отрицания',
      tip: 'interpretableFeatures',
      items: features.negation_scopes.map((item) =>
        [word(item.marker_token_id), word(item.governed_token_id)].filter(Boolean).join(' '),
      ),
    },
    {
      name: 'Модальные слова',
      tip: 'interpretableFeatures',
      items: features.modals.map((item) => word(item.token_id) ?? item.lemma),
    },
    {
      name: 'Упоминания',
      tip: 'entityMentions',
      items: mentions.map((item) => (
        <>
          {item.text} <small>{ENTITIES[item.entity_type] ?? item.entity_type}</small>
        </>
      )),
    },
    {
      name: 'Отсылки к прежним репликам',
      tip: 'coreference',
      items: annotationByKind(analysis.annotations, 'coreference_candidates').map((item) => (
        <>
          {mentions.find((mention) => mention.mention_id === item.value.mention_id)?.text ?? 'слово'}{' '}
          <small>возможных адресатов: {item.alternatives.length}</small>
        </>
      )),
    },
  ]
  return (
    <MethodSection
      title={`Что ещё найдено в реплике ${externalId ? `№\u00a0${externalId}` : ''}`}
      sub="Найдено по правилам, вручную не проверено."
    >
      <ul className="lg-found">
        {rows.map((row) => (
          <li key={row.name}>
            <i className={`hx-mk ${row.items.length ? 'provisional' : 'absent'}`} aria-hidden="true" />
            <span>
              {row.name} <MethodTip tip={row.tip} />
            </span>
            <b>{row.items.length}</b>
            {row.items.length ? (
              <ul>
                {row.items.map((item, index) => (
                  <li key={index}>{item}</li>
                ))}
              </ul>
            ) : (
              <span className="ov-note">не найдено</span>
            )}
          </li>
        ))}
        <li>
          <i className={`hx-mk ${parsed ? 'provisional' : 'unknown'}`} aria-hidden="true" />
          <span>
            Связи слов и кто что сделал <MethodTip tip="localParser" />
          </span>
          <b />
          <span className="ov-note">
            {parsed
              ? 'посчитано, результат в технических сведениях'
              : 'неизвестно: нужен локальный парсер, он не подключён'}
          </span>
        </li>
      </ul>
    </MethodSection>
  )
}

function Trust({ analysis }: { analysis: LinguisticAnalysis }) {
  const features = featuresOf(analysis)
  const routing =
    (annotationByKind(analysis.annotations, 'language_routing')[0]?.value as
      | LanguageRouting
      | undefined) ?? features?.language_routing
  const parser = annotationByKind(analysis.annotations, 'linguistic_parser_output')[0]
  const coreference = annotationByKind(analysis.annotations, 'coreference_candidates')
  const unsure = (features?.tokens ?? []).filter(
    (token) => (token.morphology?.alternatives.length ?? 0) > 1,
  )
  const morphology = features?.tokens.find((token) => token.morphology)?.morphology
  return (
    <MethodTrust
      value={analysis}
      report={analysis.validity_report}
      completedAt={analysis.run.completed_at}
      limits={[
        'Язык каждого слова определён по буквам, без проверенной модели.',
        'Нет разбора — значит, анализ недоступен, а не «в тексте этого нет».',
        'Упоминания и отсылки — только предположения.',
      ]}
      tech={[
        ['Правила', String(analysis.run.configuration.analysis_version ?? '—')],
        ['Морфология', morphology?.policy_version ?? '—'],
        ['Вес разбора', morphology?.score_semantics ?? '—'],
        ['Второе слово', 'показано, если вес разбора не ниже 0,01'],
        ['Язык реплики', routing?.message_route ?? '—'],
        ['Правила языка', routing?.policy_version ?? '—'],
        ['Проверка языка', routing?.language_id_status ?? '—'],
        [
          'Локальный парсер',
          analysis.run.tasks.find((task) => task.task_key === 'local_parser')?.status ?? '—',
        ],
        ['Версия реплики', analysis.revision_id],
        ['Запуск', analysis.run.id],
        ...Object.entries(features?.capability_status ?? {}),
      ]}
    >
      {routing?.spans.length ? (
        <Fold
          title={
            <>
              Язык каждого слова <MethodTip tip="languageRouting" />
            </>
          }
        >
          <MethodTable
            head={['Слово', 'Язык', 'Основание', 'Уверенность', 'Знаки']}
            minWidth={860}
            rows={routing.spans.map((span) => ({
              key: `${span.start_codepoint}:${span.end_codepoint}:${span.route}`,
              cells: [
                span.text,
                <code key="route">{span.route}</code>,
                <code key="basis">{span.basis}</code>,
                span.routing_uncertainty ? (
                  <code key="unsure">
                    {span.routing_uncertainty.status}: {span.routing_uncertainty.reason}
                  </code>
                ) : (
                  '—'
                ),
                `${span.start_codepoint}–${span.end_codepoint}`,
              ],
            }))}
          />
        </Fold>
      ) : null}
      {unsure.length ? (
        <Fold
          title={
            <>
              Все разборы слов с весами: {unsure.length} <MethodTip tip="morphologyAlternatives" />
            </>
          }
        >
          <MethodTable
            head={['Слово', 'Разбор', 'Метки', 'Вес', 'Как получен']}
            numeric={[3]}
            minWidth={760}
            rows={unsure.flatMap((token) =>
              (token.morphology?.alternatives ?? []).map((item) => ({
                key: `${token.id}:${item.index}`,
                cells: [
                  item.index === token.morphology?.selected_index ? `${token.text}, выбран` : token.text,
                  item.lemma,
                  <code key="tags">{item.grammemes.join(', ') || item.upos}</code>,
                  String(item.score).replace('.', ','),
                  <code key="how">{item.analyzer_methods.join(', ')}</code>,
                ],
              })),
            )}
          />
        </Fold>
      ) : null}
      {coreference.length || parser ? (
        <Fold title="Исходные данные отсылок и парсера">
          <pre className="an-json">
            {JSON.stringify(
              {
                coreference: coreference.map((item) => ({ ...item.value, candidates: item.alternatives })),
                parser: parser?.value ?? null,
              },
              null,
              2,
            )}
          </pre>
        </Fold>
      ) : null}
    </MethodTrust>
  )
}
