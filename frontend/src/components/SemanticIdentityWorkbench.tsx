import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'

import {
  createSemanticIdentityRun,
  fetchSemanticIdentity,
  fetchSemanticIdentityRuns,
  reviewSemanticIdentityCandidate,
  splitConceptCluster,
  splitPropositionCluster,
} from '../api/client'
import type {
  SemanticIdentityArtifact,
  SemanticIdentityCluster,
  SemanticIdentityRelationType,
  SemanticIdentitySignal,
} from '../api/types'
import { useRevisionMessages } from '../hooks/useRevisionMessages'
import { AnalysisPreflight } from './AnalysisPreflight'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { usePagedItems } from './pagedCollection'
import { RunPicker, SourceQuote } from './ui/DomainKit'
import { countRu, dateRu, intRu } from './ui/formatRu'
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
  RunButton,
} from './ui/MethodFrame'
import { numRu, reasonRu } from './ui/methodLabels'
import { revealCard } from './ui/revealCard'
import { useMore } from './ui/useMore'

const LABEL = 'Идентичность понятий'

type Candidate = SemanticIdentityArtifact['candidate_pairs'][number]
type Decision = 'CONFIRMED' | 'REJECTED' | 'DISPUTED' | 'ABSTAIN'
type Scope = 'proposition' | 'concept'

const RELATIONS: Record<SemanticIdentityRelationType, string> = {
  SEMANTICALLY_EQUIVALENT: 'То же самое другими словами',
  REFINES: 'Уточняет',
  SPECIALIZES: 'Частный случай',
  REVISES: 'Пересматривает',
  CONTRADICTS: 'Противоречит',
  RELATED: 'Просто связаны',
}
const DECISIONS: Record<Decision, string> = {
  CONFIRMED: 'связь подтверждена',
  REJECTED: 'отклонено',
  DISPUTED: 'оспорено',
  ABSTAIN: 'воздержались',
}
const HISTORY: Record<string, string> = {
  CREATE: 'создана',
  MERGE: 'объединение',
  SPLIT: 'разделение',
  RETRACT: 'отозвана',
}
const SUPPORT: Record<string, string> = {
  UNCONTESTED: 'не оспорена',
  CONTESTED: 'оспорена, нужно разделить',
  SUPERSEDED: 'заменена новой версией',
}
const MENTION_KIND: Record<string, string> = { ENTITY: 'Имя', NOUN_PHRASE: 'Словосочетание' }

const signalsOf = (pair: Candidate): Array<[string, SemanticIdentitySignal]> => [
  ['Общие слова', pair.lexical_signal],
  ['Общие начальные формы', pair.lemma_signal],
  ['Общие имена', pair.entity_signal],
  ['Кто что делает', pair.srl_signal],
  ['Смысл по модели', pair.encoder_signal],
]

/** Says when one sign alone makes a pair look close. */
function closeness(pair: Candidate): string {
  if (pair.raw_similarity === null) return 'Близость посчитать не удалось.'
  const known = signalsOf(pair).filter(([, signal]) => signal.raw_similarity !== null)
  const strong = known.filter(([, signal]) => signal.raw_similarity! >= 0.5)
  const rest = known.filter(([, signal]) => signal.raw_similarity! < 0.1)
  const only =
    strong.length === 1 && rest.length === known.length - 1 && rest.length > 0
      ? ` держится на одном признаке: ${strong[0][0].toLowerCase()}`
      : ''
  return `Близость ${numRu(pair.raw_similarity, 3)}${only}. Это не вероятность.`
}

export function SemanticIdentityWorkbench(props: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  return <SemanticIdentityWorkbenchInner key={props.corpusId} {...props} />
}

function SemanticIdentityWorkbenchInner({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  const queryClient = useQueryClient()
  const mountedRef = useRef(true)
  const cardRef = useRef<HTMLElement>(null)
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  const [featureSetId, setFeatureSetId] = useState('')
  const [featureRunId, setFeatureRunId] = useState('')
  const [selectedRunId, setSelectedRunId] = useState('')
  const [scope, setScope] = useState('')
  const [selectedPairId, setSelectedPairId] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [relation, setRelation] = useState<SemanticIdentityRelationType>('SEMANTICALLY_EQUIVALENT')
  const [splitTarget, setSplitTarget] = useState<{
    runId: string
    scope: Scope
    cluster: SemanticIdentityCluster
  } | null>(null)
  const [splitReviewer, setSplitReviewer] = useState('')
  const [splitRationale, setSplitRationale] = useState('')
  const [splitContesting, setSplitContesting] = useState('')

  const runsQuery = useQuery({
    queryKey: ['semantic-identity-runs', corpusId],
    queryFn: ({ signal }) => fetchSemanticIdentityRuns(corpusId, signal),
    retry: false,
  })
  const identity = useQuery({
    queryKey: ['semantic-identity', corpusId, selectedRunId],
    queryFn: () => fetchSemanticIdentity(corpusId, selectedRunId || undefined),
    retry: false,
  })
  const create = useMutation({
    mutationFn: (vars: { corpusId: string; featureSetId: string; featureRunId: string }) =>
      createSemanticIdentityRun(vars.corpusId, {
        ...(vars.featureSetId.trim() ? { feature_set_id: vars.featureSetId.trim() } : {}),
        ...(vars.featureRunId.trim() ? { feature_run_id: vars.featureRunId.trim() } : {}),
      }),
    onSuccess: async (data, vars) => {
      queryClient.setQueryData(['semantic-identity', vars.corpusId, ''], data)
      if (mountedRef.current) setSelectedRunId('')
      await queryClient.invalidateQueries({ queryKey: ['semantic-identity-runs', vars.corpusId] })
    },
  })
  const review = useMutation({
    mutationFn: (vars: {
      corpusId: string
      candidateId: string
      reviewer: string
      decision: Decision
      relation?: SemanticIdentityRelationType
    }) =>
      reviewSemanticIdentityCandidate(vars.candidateId, {
        reviewer: vars.reviewer.trim(),
        decision: vars.decision,
        relation_type: vars.relation,
      }),
    onSuccess: (_, vars) =>
      queryClient.invalidateQueries({ queryKey: ['semantic-identity', vars.corpusId] }),
  })
  const split = useMutation({
    mutationFn: (vars: {
      corpusId: string
      runId: string
      scope: Scope
      clusterId: string
      reviewer: string
      rationale: string
      contestingReviewId: string
    }) =>
      (vars.scope === 'proposition' ? splitPropositionCluster : splitConceptCluster)(
        vars.corpusId,
        vars.clusterId,
        {
          reviewer: vars.reviewer.trim(),
          rationale: vars.rationale.trim(),
          ...(vars.contestingReviewId.trim()
            ? { contesting_review_id: vars.contestingReviewId.trim() }
            : {}),
        },
      ),
    onSuccess: async (data, vars) => {
      queryClient.setQueryData(['semantic-identity', vars.corpusId, vars.runId], data)
      if (mountedRef.current) {
        setSplitTarget(null)
        setSplitRationale('')
        setSplitContesting('')
      }
      await queryClient.invalidateQueries({ queryKey: ['semantic-identity', vars.corpusId] })
    },
  })

  const data = identity.data
  const pairs = useMemo(() => data?.candidate_pairs ?? [], [data?.candidate_pairs])
  const pairScopes = useMemo(() => [...new Set(pairs.map((pair) => pair.source_scope))].sort().reverse(), [pairs])
  const shownScope = pairScopes.includes(scope) ? scope : (pairScopes[0] ?? '')
  const scopedPairs = useMemo(
    () => pairs.filter((pair) => pair.source_scope === shownScope),
    [pairs, shownScope],
  )
  const pairsByMention = useMemo(() => {
    const result = new Map<string, Candidate[]>()
    for (const pair of pairs)
      for (const id of [pair.source_id, pair.target_id]) {
        const list = result.get(id)
        if (list) list.push(pair)
        else result.set(id, [pair])
      }
    return result
  }, [pairs])
  const mentionText = useMemo(() => {
    const result = new Map<string, string>()
    for (const pair of pairs) {
      if (pair.source_text) result.set(pair.source_id, pair.source_text)
      if (pair.target_text) result.set(pair.target_id, pair.target_text)
    }
    for (const item of data?.chronological_mentions ?? []) result.set(item.id, item.text)
    for (const item of data?.chronological_concept_mentions ?? []) result.set(item.id, item.exact_text)
    return result
  }, [data, pairs])
  const clusters = useMemo(
    () => [
      ...(data?.proposition_clusters ?? []).map((cluster) => ({ scope: 'proposition' as Scope, cluster })),
      ...(data?.concept_clusters ?? []).map((cluster) => ({ scope: 'concept' as Scope, cluster })),
    ],
    [data?.concept_clusters, data?.proposition_clusters],
  )
  const pairPage = usePagedItems(scopedPairs, 10)
  const conceptPage = usePagedItems(data?.chronological_concept_mentions ?? [])
  const clusterPage = usePagedItems(clusters)
  const mentions = useMore(data?.chronological_mentions ?? [], 5, 20)
  const pair = scopedPairs.find((item) => item.id === selectedPairId) ?? scopedPairs[0] ?? null
  const mentionOf = (id: string) =>
    data?.chronological_mentions.find((item) => item.id === id) ??
    data?.chronological_concept_mentions.find((item) => item.id === id)
  const { messages } = useRevisionMessages(corpusId, data?.run.snapshot_id, [
    ...mentions.shown.map((mention) => mention.revision_id),
    ...(pair ? [mentionOf(pair.source_id), mentionOf(pair.target_id)] : []).map(
      (mention) => mention?.revision_id,
    ),
  ])

  const selectRun = (id: string) => {
    setSelectedRunId(id)
    setSelectedPairId('')
    setSplitTarget(null)
    split.reset()
  }
  const runs = runsQuery.data ?? []

  if (identity.isLoading) return <MethodLoading label={LABEL}>Загружаем пары…</MethodLoading>
  if (!data || identity.error)
    return (
      <MethodEmpty
        label={LABEL}
        title={selectedRunId ? 'Этот расчёт недоступен' : 'Реплики ещё не сравнивали'}
        text="Покажет, где разные реплики говорят об одном. Похожесть сама по себе ничего не объединит: решает человек."
        kind="identity"
        caption="Три ступени: точное совпадение, проверка человеком и предварительная похожесть."
        action={
          <RunButton
            primary
            pending={create.isPending}
            onRun={() => create.mutate({ corpusId, featureSetId, featureRunId })}
          >
            Сравнить реплики
          </RunButton>
        }
      >
        <MethodError error={create.error} />
        {identity.error &&
        (selectedRunId || !/not found|has not been built/i.test(String(identity.error))) ? (
          <p className="mt-error" role="alert">
            {identity.error.message}
          </p>
        ) : null}
        <RunPicker
          runs={runs}
          current={null}
          selected={selectedRunId}
          onSelect={selectRun}
          error={runsQuery.error}
        />
        <AnalysisPreflight corpusId={corpusId} runType="semantic-identity" />
        <Fold title="Точные входные данные">
          <div className="vw-form">
            <label>
              Набор векторов
              <input
                className="vw-in"
                value={featureSetId}
                onChange={(event) => setFeatureSetId(event.target.value)}
              />
              <small>Идентификатор набора. Можно не указывать.</small>
            </label>
            <label>
              Расчёт, который создал векторы
              <input
                className="vw-in"
                value={featureRunId}
                onChange={(event) => setFeatureRunId(event.target.value)}
              />
              <small>Идентификатор расчёта. Можно не указывать.</small>
            </label>
          </div>
        </Fold>
      </MethodEmpty>
    )

  const active = clusters.filter(({ cluster }) => cluster.is_active !== false)
  const groups = (level: string) =>
    active.filter(({ cluster }) => cluster.identity_level === level).length
  const reviews = pairs.flatMap((pair) => pair.reviews)
  const reviewSummary = (Object.keys(DECISIONS) as Decision[])
    .map((decision) => ({
      decision,
      count: reviews.filter((item) => item.decision === decision).length,
    }))
    .filter((item) => item.count)
    .map((item) => `${DECISIONS[item.decision]}: ${intRu(item.count)}`)
    .join(', ')
  // An abstention is a look without a decision, so such a pair is still open.
  const undecided = pairs.filter((pair) =>
    pair.reviews.every((item) => item.decision === 'ABSTAIN'),
  ).length
  const steps = [
    {
      name: 'Точное совпадение',
      count: countRu(groups('EXACT_IDENTITY'), 'группа', 'группы', 'групп'),
      text: 'Один и тот же текст после приведения к общему виду',
    },
    {
      name: 'Проверено человеком',
      count: countRu(groups('REVIEWED_SEMANTIC_IDENTITY'), 'группа', 'группы', 'групп'),
      text: reviewSummary ? `Решения людей: ${reviewSummary}` : 'Решений людей пока нет',
    },
    {
      name: 'Похоже',
      count: `${countRu(undecided, 'пара', 'пары', 'пар')} без решения`,
      text: 'Числовая близость. Не объединяет и не передаётся по цепочке',
    },
  ]
  const speaker = (mentionId: string) => {
    const mention = mentionOf(mentionId)
    const message = mention ? messages.get(mention.revision_id) : undefined
    return { name: message?.sender_name, at: mention?.occurred_at, messageId: mention?.message_id }
  }
  const busy = review.isPending || split.isPending
  const decide = (decision: Decision) =>
    review.mutate({
      corpusId,
      candidateId: pair!.id,
      reviewer,
      decision,
      ...(decision === 'CONFIRMED' ? { relation } : {}),
    })
  const splitting = splitTarget?.runId === selectedRunId ? splitTarget : null
  const namesOf = (cluster: SemanticIdentityCluster) =>
    cluster.members.map((member) => {
      const id = String(member.proposition_id ?? member.mention_id ?? '')
      return mentionText.get(id) ?? `упоминание ${id.slice(0, 8)}`
    })
  const missingSignals = pairs[0]
    ? signalsOf(pairs[0])
        .filter(([, signal]) => signal.raw_similarity === null)
        .map(([name]) => `«${name}»`)
    : []

  return (
    <MethodPage
      label={LABEL}
      title="Идентичность понятий"
      lead="Об одном ли говорят две реплики. Похожесть сама по себе ничего не объединяет."
    >
      <RunPicker
        runs={runs}
        current={data.run}
        selected={selectedRunId}
        onSelect={selectRun}
        error={runsQuery.error}
      />
      <MethodFigure
        title={
          <>
            Три ступени, и только две из них объединяют <MethodTip tip="semanticIdentity" />
          </>
        }
        cap="Если А похоже на Б, а Б на В, это не значит, что А похоже на В. Поэтому пары не склеиваются в группы автоматически."
      >
        <ol className="id-steps">
          {steps.map((step) => (
            <li key={step.name}>
              <b>{step.name}</b>
              <strong>{step.count}</strong>
              <p>{step.text}</p>
            </li>
          ))}
        </ol>
      </MethodFigure>

      <div className="vw-two id-two">
        <section className="ov-sec" aria-label="Пары на проверку">
          <h2>Пары на проверку</h2>
          {pairScopes.length > 1 ? (
            <div className="vw-seg" role="group" aria-label="Что сравнивать">
              {pairScopes.map((item) => (
                <button
                  key={item}
                  type="button"
                  aria-pressed={item === shownScope}
                  onClick={() => {
                    setScope(item)
                    setSelectedPairId('')
                    pairPage.setPage(0)
                  }}
                >
                  {item === 'PROPOSITION_MENTION' ? 'Утверждения' : 'Понятия'} (
                  {intRu(pairs.filter((candidate) => candidate.source_scope === item).length)})
                </button>
              ))}
            </div>
          ) : null}
          {pairPage.total ? (
            <div className="vw-picks">
              {pairPage.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-current={item.id === pair?.id}
                  onClick={() => {
                    setSelectedPairId(item.id)
                    review.reset()
                    revealCard(cardRef.current)
                  }}
                >
                  <span className="vw-pick-text id-pair">
                    <span>{item.source_text ?? item.source_id}</span>
                    <span>{item.target_text ?? item.target_id}</span>
                    <small>
                      близость {numRu(item.raw_similarity, 3)}
                      {item.review_conflict?.status === 'CONTESTED'
                        ? ', решения спорят'
                        : item.reviews.length
                          ? `, решений: ${item.reviews.length}`
                          : ''}
                    </small>
                  </span>
                </button>
              ))}
            </div>
          ) : (
            <p>Похожих пар нет.</p>
          )}
          <CollectionPagination label="пары на проверку" pagination={pairPage} />
        </section>

        <section className="hx-fig" aria-label="Одно и то же или нет?" ref={cardRef}>
          <h2>Одно и то же или нет?</h2>
          {pair ? (
            <>
              <div className="id-sides">
                <SourceQuote
                  {...speaker(pair.source_id)}
                  text={pair.source_text ?? pair.source_id}
                  onOpenEvidence={onOpenEvidence}
                />
                <SourceQuote
                  {...speaker(pair.target_id)}
                  text={pair.target_text ?? pair.target_id}
                  onOpenEvidence={onOpenEvidence}
                />
              </div>
              <div className="mt-bars">
                {signalsOf(pair).map(([name, signal]) => (
                  <div key={name}>
                    <span>{name}</span>
                    {signal.raw_similarity === null ? (
                      <>
                        <span className="mt-cap" />
                        <span className="ov-note" title={signal.reason ?? undefined}>
                          недоступно
                        </span>
                      </>
                    ) : (
                      <>
                        <span className="mt-bar accent">
                          <i style={{ width: `${Math.max(1, Math.min(100, signal.raw_similarity * 100))}%` }} />
                        </span>
                        <b>{numRu(signal.raw_similarity, 3)}</b>
                      </>
                    )}
                  </div>
                ))}
              </div>
              <p className="ov-note">{closeness(pair)}</p>
              {pair.alternatives.length > 1 ? (
                <Fold title={`На первую реплику похожи и другие: ${pair.alternatives.length}`}>
                  <ol className="id-other">
                    {pair.alternatives.map((other) => (
                      <li key={`${other.rank}:${other.target_id}`}>
                        <span className="mt-serif">{other.target_text ?? other.target_id}</span>{' '}
                        <small>близость {numRu(other.raw_similarity, 3)}</small>
                      </li>
                    ))}
                  </ol>
                </Fold>
              ) : null}
              <div className="id-review">
                {pair.review_conflict?.status === 'CONTESTED' ? (
                  <p role="status">
                    <span className="vw-chip warn">Решения спорят</span> Одни подтвердили связь, другие
                    отклонили. Группу нужно разделить вручную, сама она не распадётся.
                  </p>
                ) : null}
                {pair.reviews.length ? (
                  <ul className="mt-limits">
                    {pair.reviews.map((item) => (
                      <li key={item.id}>
                        {item.reviewer}, {dateRu(item.reviewed_at)}:{' '}
                        {DECISIONS[item.decision as Decision] ?? item.decision}
                        {item.relation_type ? `, ${RELATIONS[item.relation_type].toLowerCase()}` : ''}
                      </li>
                    ))}
                  </ul>
                ) : null}
                <div className="vw-form mt-form">
                  <label>
                    Проверяющий
                    <input
                      className="vw-in"
                      value={reviewer}
                      onChange={(event) => setReviewer(event.target.value)}
                      placeholder="Имя"
                    />
                  </label>
                  <label>
                    Если связь есть, какая
                    <select
                      value={relation}
                      onChange={(event) =>
                        setRelation(event.target.value as SemanticIdentityRelationType)
                      }
                    >
                      {Object.entries(RELATIONS).map(([code, name]) => (
                        <option key={code} value={code}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <div className="vw-acts">
                  {(
                    [
                      ['CONFIRMED', 'Подтвердить'],
                      ['REJECTED', 'Отклонить'],
                      ['DISPUTED', 'Спорно'],
                      ['ABSTAIN', 'Воздержаться'],
                    ] as const
                  ).map(([decision, name]) => (
                    <button
                      key={decision}
                      type="button"
                      className={`vw-btn${decision === 'CONFIRMED' ? ' primary' : ''}`}
                      disabled={!reviewer.trim() || busy}
                      onClick={() => decide(decision)}
                    >
                      {name}
                    </button>
                  ))}
                </div>
                <p className="ov-note">
                  {reviewer.trim() ? null : 'Укажите имя проверяющего. '}
                  {pair.reviews.length ? null : 'Решений по этой паре ещё нет. '}
                  Группу создаёт только «То же самое другими словами».
                </p>
                {review.error ? (
                  <p className="mt-error" role="alert">
                    Решение не сохранено: {review.error.message}
                  </p>
                ) : null}
              </div>
            </>
          ) : (
            <p>Выбирать не из чего: похожих пар нет.</p>
          )}
        </section>
      </div>

      <MethodSection
        title="История утверждений"
        sub={`${countRu(data.chronological_mentions.length, 'утверждение', 'утверждения', 'утверждений')} и ${countRu(data.chronological_concept_mentions.length, 'упоминание понятия', 'упоминания понятий', 'упоминаний понятий')} по порядку появления.`}
      >
        <ul className="id-mentions">
          {mentions.shown.map((mention) => {
            const near = pairsByMention.get(mention.id) ?? []
            const reasons = mention.exact_identity?.unavailable_reasons ?? []
            return (
              <li key={mention.id}>
                <SourceQuote
                  name={messages.get(mention.revision_id)?.sender_name}
                  text={mention.text}
                  at={mention.occurred_at}
                  messageId={mention.message_id}
                  onOpenEvidence={onOpenEvidence}
                />
                <p className="ov-note">
                  {mention.identity_reference
                    ? `Входит в группу, версия ${mention.identity_reference.cluster_version}. `
                    : 'Ни в какую группу не входит. '}
                  {reasons.length ? `Точно сравнить нельзя: ${reasons.map(reasonRu).join(', ')}. ` : null}
                  {near.length ? `Похожих пар: ${near.length}.` : 'Похожих пар нет.'}
                </p>
              </li>
            )
          })}
        </ul>
        <MoreButton list={mentions} />
        {conceptPage.total ? (
          <Fold title={`Упоминания понятий: ${intRu(conceptPage.total)}`}>
            <MethodTable
              head={['Понятие', 'Вид', 'Когда', 'Группа', 'Похожих пар', 'Источник']}
              numeric={[4]}
              minWidth={680}
              rows={conceptPage.items.map((mention) => ({
                key: mention.id,
                cells: [
                  <span className="mt-serif">{mention.exact_text}</span>,
                  MENTION_KIND[mention.mention_kind] ?? mention.mention_kind,
                  dateRu(mention.occurred_at),
                  mention.identity_reference
                    ? `версия ${mention.identity_reference.cluster_version}`
                    : 'нет',
                  intRu(pairsByMention.get(mention.id)?.length ?? 0),
                  <button
                    type="button"
                    className="ov-link"
                    onClick={() => onOpenEvidence(mention.message_id)}
                  >
                    Открыть реплику
                  </button>,
                ],
              }))}
            />
            <CollectionPagination label="упоминания понятий" pagination={conceptPage} />
          </Fold>
        ) : null}
      </MethodSection>

      <MethodSection
        title={`Группы: ${intRu(clusters.length)}`}
        sub="Объединение и разделение создают новую версию. Старая остаётся в истории."
      >
        {clusterPage.total ? (
          <MethodTable
            head={['Что в группе', 'Как возникла', 'Состав', 'Научная проверка', 'Состояние', 'Действие']}
            minWidth={860}
            rows={clusterPage.items.map(({ scope: kind, cluster }) => ({
              key: cluster.id,
              cells: [
                <>
                  <span className="mt-serif">{namesOf(cluster).slice(0, 3).join(' / ')}</span>
                  <div className="ov-note">
                    {kind === 'proposition' ? 'утверждения' : 'понятия'},{' '}
                    {cluster.identity_level === 'EXACT_IDENTITY' ? 'точное совпадение' : 'решение человека'}
                  </div>
                </>,
                `версия ${cluster.version}, ${HISTORY[cluster.decision_type] ?? cluster.decision_type}`,
                countRu(cluster.members.length, 'упоминание', 'упоминания', 'упоминаний'),
                cluster.validation_status === 'UNEVALUATED' ? 'не оценивалась' : cluster.validation_status,
                cluster.support_status
                  ? (SUPPORT[cluster.support_status] ?? cluster.support_status)
                  : 'нет данных',
                cluster.is_active !== false && cluster.members.length >= 2 ? (
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={split.isPending}
                    onClick={() => {
                      split.reset()
                      setSplitTarget({ runId: selectedRunId, scope: kind, cluster })
                      setSplitReviewer(reviewer)
                      setSplitContesting(cluster.contesting_review_ids?.[0] ?? '')
                    }}
                  >
                    Разделить
                  </button>
                ) : (
                  '—'
                ),
              ],
            }))}
          />
        ) : (
          <p>Групп нет: точных совпадений не нашлось, а подтверждённых человеком связей пока нет.</p>
        )}
        <CollectionPagination label="группы" pagination={clusterPage} />
        {splitting ? (
          <section className="hx-fig" aria-label="Разделение группы">
            <h3>
              Разделить группу из{' '}
              {countRu(splitting.cluster.members.length, 'упоминания', 'упоминаний', 'упоминаний')}?
            </h3>
            <p>
              Каждое упоминание станет отдельной группой: {namesOf(splitting.cluster).join(' / ')}. Прежняя
              версия сохранится.
            </p>
            <div className="vw-form">
              <label>
                Кто разделяет
                <input
                  className="vw-in"
                  value={splitReviewer}
                  onChange={(event) => setSplitReviewer(event.target.value)}
                />
              </label>
              <label>
                Почему
                <textarea
                  className="vw-in"
                  value={splitRationale}
                  onChange={(event) => setSplitRationale(event.target.value)}
                />
              </label>
              <label>
                Решение, которое оспорило связь
                <input
                  className="vw-in"
                  value={splitContesting}
                  onChange={(event) => setSplitContesting(event.target.value)}
                />
                <small>Идентификатор. Можно не указывать.</small>
              </label>
            </div>
            <div className="vw-acts">
              <button
                type="button"
                className="vw-btn primary"
                disabled={split.isPending || !splitReviewer.trim() || !splitRationale.trim()}
                onClick={() =>
                  split.mutate({
                    corpusId,
                    runId: selectedRunId,
                    scope: splitting.scope,
                    clusterId: splitting.cluster.id,
                    reviewer: splitReviewer,
                    rationale: splitRationale,
                    contestingReviewId: splitContesting,
                  })
                }
              >
                {split.isPending ? 'Разделяем…' : 'Разделить группу'}
              </button>
              <button
                type="button"
                className="vw-btn"
                disabled={split.isPending}
                onClick={() => {
                  split.reset()
                  setSplitTarget(null)
                }}
              >
                Отмена
              </button>
            </div>
            {split.error ? (
              <p className="mt-error" role="alert">
                Группа не разделена: {split.error.message}
              </p>
            ) : null}
          </section>
        ) : null}
      </MethodSection>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.run.completed_at}
        limits={[
          'Подтверждение человеком не равно научной проверке.',
          data.temporal_scope?.predictive_eligible
            ? 'Расчёт опирается только на то, что уже было известно к выбранному моменту.'
            : 'Проверка сделана задним числом: во время разговора этих связей никто не знал.',
          ...(missingSignals.length
            ? [`Нет признаков ${missingSignals.join(' и ')}: близость посчитана без них.`]
            : []),
        ]}
        tech={[
          ['Метод', String(data.run.configuration.analysis_version ?? '—')],
          ['Объединяют', data.identity_contract.accepted_grouping_levels.join(', ')],
          ['Не объединяют', data.identity_contract.non_union_relations.join(', ')],
          ['Данные на момент события', data.temporal_scope?.availability_status ?? 'UNKNOWN'],
        ]}
      />
    </MethodPage>
  )
}
