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
import type { SemanticIdentityCluster, SemanticIdentityRelationType } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { GhostPreviewSvg, MethodPageHeader } from './charts/MethodChrome'
import { CollectionPagination } from './CollectionPagination'
import { usePagedItems } from './pagedCollection'
import { MethodTip } from './MethodTip'
import { pluralRu } from './ui/pluralRu'
import { SourceEvidenceButton } from './SourceEvidenceButton'

const relationTypes: SemanticIdentityRelationType[] = [
  'SEMANTICALLY_EQUIVALENT',
  'REFINES',
  'SPECIALIZES',
  'REVISES',
  'CONTRADICTS',
  'RELATED',
]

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
  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  const [featureSetId, setFeatureSetId] = useState('')
  const [featureRunId, setFeatureRunId] = useState('')
  const [selectedRunId, setSelectedRunId] = useState('')

  const runsQuery = useQuery({
    queryKey: ['semantic-identity-runs', corpusId],
    queryFn: ({ signal }) => fetchSemanticIdentityRuns(corpusId, signal),
    retry: false,
  })
  const identityQuery = useQuery({
    queryKey: ['semantic-identity', corpusId, selectedRunId],
    queryFn: () => fetchSemanticIdentity(corpusId, selectedRunId || undefined),
    retry: false,
  })
  const createMutation = useMutation({
    mutationFn: (vars: { corpusId: string; featureSetId: string; featureRunId: string }) =>
      createSemanticIdentityRun(vars.corpusId, {
        ...(vars.featureSetId.trim() ? { feature_set_id: vars.featureSetId.trim() } : {}),
        ...(vars.featureRunId.trim() ? { feature_run_id: vars.featureRunId.trim() } : {}),
      }),
    onSuccess: async (data, vars) => {
      queryClient.setQueryData(['semantic-identity', vars.corpusId, ''], data)
      if (mountedRef.current) {
        setSelectedRunId('')
      }
      await queryClient.invalidateQueries({ queryKey: ['semantic-identity-runs', vars.corpusId] })
    },
  })
  const [selectedCandidateId, setSelectedCandidateId] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [relationType, setRelationType] = useState<SemanticIdentityRelationType>(
    'SEMANTICALLY_EQUIVALENT',
  )
  const [splitTarget, setSplitTarget] = useState<{
    corpusId: string
    runId: string
    scope: 'proposition' | 'concept'
    cluster: SemanticIdentityCluster
  } | null>(null)
  const [splitReviewer, setSplitReviewer] = useState('')
  const [splitRationale, setSplitRationale] = useState('')
  const [splitContestingReviewId, setSplitContestingReviewId] = useState('')

  const activeSplitTarget =
    splitTarget && splitTarget.corpusId === corpusId && splitTarget.runId === selectedRunId
      ? splitTarget
      : null

  const reviewMutation = useMutation({
    mutationFn: ({
      corpusId: targetCorpusId,
      candidateId,
      reviewerName,
      decision,
      relation,
    }: {
      corpusId: string
      candidateId: string
      reviewerName: string
      decision: 'CONFIRMED' | 'REJECTED' | 'DISPUTED' | 'ABSTAIN'
      relation?: SemanticIdentityRelationType
    }) =>
      reviewSemanticIdentityCandidate(candidateId, {
        reviewer: reviewerName.trim(),
        decision,
        relation_type: relation,
      }).then((res) => ({ res, targetCorpusId })),
    onSuccess: async ({ targetCorpusId }) => {
      await queryClient.invalidateQueries({ queryKey: ['semantic-identity', targetCorpusId] })
    },
  })

  const splitMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      runId: string
      scope: 'proposition' | 'concept'
      clusterId: string
      reviewer: string
      rationale: string
      contestingReviewId: string
    }) => {
      const payload = {
        reviewer: vars.reviewer.trim(),
        rationale: vars.rationale.trim(),
        ...(vars.contestingReviewId.trim()
          ? { contesting_review_id: vars.contestingReviewId.trim() }
          : {}),
      }
      const req =
        vars.scope === 'proposition'
          ? splitPropositionCluster(vars.corpusId, vars.clusterId, payload)
          : splitConceptCluster(vars.corpusId, vars.clusterId, payload)
      return req.then((data) => ({ data, vars }))
    },
    onSuccess: async ({ data, vars }) => {
      queryClient.setQueryData(['semantic-identity', vars.corpusId, vars.runId], data)
      if (mountedRef.current) {
        setSplitTarget(null)
        setSplitRationale('')
        setSplitContestingReviewId('')
      }
      await queryClient.invalidateQueries({ queryKey: ['semantic-identity', vars.corpusId] })
    },
  })

  const candidates = useMemo(
    () => identityQuery.data?.candidate_pairs ?? [],
    [identityQuery.data?.candidate_pairs],
  )
  const selectedCandidate = useMemo(
    () =>
      candidates.find((item) => item.id === selectedCandidateId) ?? candidates[0] ?? null,
    [candidates, selectedCandidateId],
  )
  const candidatesByMention = useMemo(() => {
    const result = new Map<string, typeof candidates>()
    for (const candidate of candidates) {
      for (const mentionId of [candidate.source_id, candidate.target_id]) {
        const current = result.get(mentionId) ?? []
        result.set(mentionId, [...current, candidate])
      }
    }
    return result
  }, [candidates])

  const candidatePage = usePagedItems(candidates)
  const propositionMentionPage = usePagedItems(identityQuery.data?.chronological_mentions ?? [])
  const conceptMentionPage = usePagedItems(identityQuery.data?.chronological_concept_mentions ?? [])
  const propositionClusterPage = usePagedItems(identityQuery.data?.proposition_clusters ?? [])
  const conceptClusterPage = usePagedItems(identityQuery.data?.concept_clusters ?? [])

  const availableRuns = runsQuery.data ?? []

  if (identityQuery.isLoading) {
    return <main className="semantic-identity-workbench"><p>Загружаем semantic identity…</p></main>
  }
  if (identityQuery.error || !identityQuery.data) {
    const showEmptyRunSelector = availableRuns.length > 0 || Boolean(selectedRunId)
    const missingSelectedInList = Boolean(
      selectedRunId && !availableRuns.some((item) => item.id === selectedRunId),
    )
    return (
      <main className="semantic-identity-workbench semantic-identity-empty hx-method-page">
        <div className="hx-ghost-empty">
          <div className="hx-ghost-empty-copy">
            <span className="hx-chip">DOM-01 · REVERSIBLE IDENTITY</span>
            <h1>Идентичность понятий и пропозиций</h1>
            <p>
              {selectedRunId
                ? 'Выбранный исторический запуск недоступен.'
                : 'Запуск ещё не создан для активного снимка корпуса. Похожесть сама по себе ничего не объединяет.'}
            </p>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
              <button
                className="primary-btn"
                disabled={createMutation.isPending}
                onClick={() => createMutation.mutate({ corpusId, featureSetId, featureRunId })}
                type="button"
              >
                {createMutation.isPending ? 'Строим…' : 'Построить identity run'}
              </button>
              <MethodTip tip="semanticIdentity" />
            </div>
          </div>
          <figure className="hx-ghost-empty-preview">
            <GhostPreviewSvg kind="identity" />
            <figcaption>Три ступени: точное совпадение, проверка человеком и предварительная похожесть.</figcaption>
          </figure>
        </div>
        <div className="hx-method-body">
          {identityQuery.error &&
          (selectedRunId || !/not found|has not been built/i.test(String(identityQuery.error))) ? (
            <p role="alert">{String(identityQuery.error)}</p>
          ) : null}
          {runsQuery.error ? <p role="alert">{String(runsQuery.error)}</p> : null}
          {showEmptyRunSelector ? (
            <label>
              Запуск semantic identity
              <select
                aria-label="Запуск semantic identity"
                value={selectedRunId}
                onChange={(event) => {
                  setSelectedRunId(event.target.value)
                  setSelectedCandidateId('')
                  setSplitTarget(null)
                }}
              >
                <option value="">Последний снимок (не построен)</option>
                {missingSelectedInList ? (
                  <option value={selectedRunId}>{selectedRunId.slice(0, 8)} · выбран</option>
                ) : null}
                {availableRuns.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.id.slice(0, 8)} · снимок {item.snapshot_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {selectedRunId ? (
            <button
              type="button"
              onClick={() => {
                setSelectedRunId('')
                setSelectedCandidateId('')
                setSplitTarget(null)
              }}
            >
              Вернуться к последнему запуску
            </button>
          ) : null}
          <AnalysisPreflight corpusId={corpusId} runType="semantic-identity" />
          <label>Embedding feature-set ID
            <input
              value={featureSetId}
              onChange={(event) => setFeatureSetId(event.target.value)}
              placeholder="опционально: точный FeatureSetManifest"
            />
          </label>
          <label>Embedding producer run ID
            <input
              value={featureRunId}
              onChange={(event) => setFeatureRunId(event.target.value)}
              placeholder="опционально: точный AnalysisRun производителя"
            />
          </label>
          {createMutation.error ? <p role="alert">{String(createMutation.error)}</p> : null}
        </div>
      </main>
    )
  }

  const artifact = identityQuery.data
  const currentRunMissingFromList = !availableRuns.some((item) => item.id === artifact.run.id)
  const showActiveRunSelector =
    availableRuns.length > 1 ||
    (availableRuns.length >= 1 && currentRunMissingFromList) ||
    Boolean(selectedRunId)
  const activeClusters = [...artifact.proposition_clusters, ...artifact.concept_clusters].filter(
    (c) => c.is_active !== false,
  )
  const exactClusterCount = activeClusters.filter((c) => c.identity_level === 'EXACT_IDENTITY').length
  const reviewedClusterCount = activeClusters.filter(
    (c) => c.identity_level === 'REVIEWED_SEMANTIC_IDENTITY',
  ).length
  const reviews = candidates.flatMap((c) => c.reviews)
  const reviewSummary = (
    [
      ['CONFIRMED', 'связь подтверждена'],
      ['REJECTED', 'отклонено'],
      ['DISPUTED', 'оспорено'],
      ['ABSTAIN', 'воздержались'],
    ] as const
  )
    .map(([decision, label]) => ({
      label,
      count: reviews.filter((review) => review.decision === decision).length,
    }))
    .filter((item) => item.count > 0)
    .map((item) => `${item.label}: ${item.count.toLocaleString('ru-RU')}`)
    .join(', ')
  // An abstention is a look without a decision, so such a pair is still open.
  const undecidedCount = candidates.filter((c) =>
    c.reviews.every((review) => review.decision === 'ABSTAIN'),
  ).length
  return (
    <main className="semantic-identity-workbench hx-method-page">
      <MethodPageHeader
        title="Идентичность понятий и пропозиций"
        lead="Об одном ли говорят две реплики. Exact и reviewed grouping отделены от provisional similarity; human review сам по себе не повышает научную валидность."
        statusBadge={
          <span className="hx-chip">
            DOM-01 · {artifact.run.configuration.analysis_version as string}
          </span>
        }
        actions={<MethodTip tip="semanticIdentity" />}
      />

      <div className="hx-method-body">
        <section className="hx-fig" aria-label="Три ступени группировки">
          <header className="hx-fig-head">
            <h3>Три ступени, и только две из них объединяют</h3>
          </header>
          <div className="hx-identity-funnel">
            <div className="hx-funnel-step solid">
              <b>Точное совпадение</b>
              <span className="hx-funnel-num">
                {exactClusterCount.toLocaleString('ru-RU')}{' '}
                {pluralRu(exactClusterCount, 'группа', 'группы', 'групп')}
              </span>
              <p>Один и тот же нормализованный текст (EXACT_IDENTITY)</p>
            </div>
            <div className="hx-funnel-step solid">
              <b>Проверено человеком</b>
              <span className="hx-funnel-num">
                {reviewedClusterCount.toLocaleString('ru-RU')}{' '}
                {pluralRu(reviewedClusterCount, 'группа', 'группы', 'групп')}
              </span>
              <p>Человек подтвердил, что смысл совпадает (REVIEWED_SEMANTIC_IDENTITY)</p>
              <p>{reviewSummary ? `Решения людей — ${reviewSummary}` : 'Решений людей пока нет'}</p>
            </div>
            <div className="hx-funnel-step dashed">
              <b>Похоже — не объединяет</b>
              <span className="hx-funnel-num">
                {undecidedCount.toLocaleString('ru-RU')}{' '}
                {pluralRu(undecidedCount, 'пара', 'пары', 'пар')} без решения
              </span>
              <p>Числовая близость, не передаётся по цепочке (PROVISIONAL)</p>
            </div>
          </div>
          <p className="hx-cap">
            Если А похоже на Б, а Б на В, это не значит, что А похоже на В. Поэтому пары не
            склеиваются в группы автоматически.
          </p>
        </section>

      <section className="semantic-identity-contract" aria-label="Identity contract">
        <strong>Identity boundary</strong>
        <span>accepted: {artifact.identity_contract.accepted_grouping_levels.join(' · ')}</span>
        <span>similarity transitive: no</span>
        <span>human confirmation validated: no</span>
        {artifact.temporal_scope ? (
          <span>
            availability: {artifact.temporal_scope.availability_status ?? 'UNKNOWN'} ·{' '}
            {artifact.temporal_scope.predictive_eligible ? 'predictive' : 'retrospective only'}
          </span>
        ) : null}
        {runsQuery.error ? <p role="alert">{String(runsQuery.error)}</p> : null}
        {showActiveRunSelector ? (
          <>
            <label>
              Запуск semantic identity
              <select
                aria-label="Запуск semantic identity"
                value={selectedRunId || artifact.run.id}
                onChange={(event) => {
                  setSelectedRunId(event.target.value)
                  setSelectedCandidateId('')
                  setSplitTarget(null)
                  splitMutation.reset()
                }}
              >
                {currentRunMissingFromList ? (
                  <option value={artifact.run.id}>
                    {artifact.run.id.slice(0, 8)} · снимок {artifact.run.snapshot_id.slice(0, 8)} · текущий
                  </option>
                ) : null}
                {availableRuns.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.id.slice(0, 8)} · снимок {item.snapshot_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            {selectedRunId ? (
              <button
                type="button"
                onClick={() => {
                  setSelectedRunId('')
                  setSelectedCandidateId('')
                  setSplitTarget(null)
                  splitMutation.reset()
                }}
              >
                К последнему снимку
              </button>
            ) : null}
          </>
        ) : null}
      </section>

      <div className="semantic-identity-grid">
        <section aria-label="Candidate pair review">
          <div className="semantic-identity-section-title">
            <div>
              <span>CANDIDATE PAIRS</span>
              <h2>Пары для review</h2>
            </div>
            <small>{candidates.length} candidates</small>
          </div>
          <div className="semantic-identity-candidates">
            {candidatePage.total ? candidatePage.items.map((candidate) => (
              <button
                className={selectedCandidate?.id === candidate.id ? 'identity-candidate selected' : 'identity-candidate'}
                key={candidate.id}
                onClick={() => setSelectedCandidateId(candidate.id)}
                type="button"
              >
                <span>{candidate.candidate_state}</span>
                <small>{candidate.source_scope}</small>
                <p>{candidate.source_text ?? candidate.source_id}</p>
                <small>↔ {candidate.target_text ?? candidate.target_id}</small>
                <strong>
                  similarity {candidate.raw_similarity === null ? 'unavailable' : candidate.raw_similarity.toFixed(3)}
                </strong>
              </button>
            )) : <p>Нет candidate pairs в bounded neighborhood.</p>}
          </div>
          <CollectionPagination label="semantic identity candidates" pagination={candidatePage} />
        </section>

        <section aria-label="Candidate evidence">
          <div className="semantic-identity-section-title">
            <div>
              <span>PAIR EVIDENCE</span>
              <h2>Evidence и alternatives</h2>
            </div>
          </div>
          {selectedCandidate ? (
            <div className="identity-evidence-card">
              <p><strong>Source</strong> {selectedCandidate.source_text}</p>
              <p><strong>Target</strong> {selectedCandidate.target_text}</p>
              <p className="identity-score-semantics">{selectedCandidate.score_semantics}</p>
              <div className="identity-signals">
                {([
                  ['lexical', selectedCandidate.lexical_signal],
                  ['lemma', selectedCandidate.lemma_signal],
                  ['entity', selectedCandidate.entity_signal],
                  ['SRL', selectedCandidate.srl_signal],
                  ['encoder', selectedCandidate.encoder_signal],
                ] as const).map(([name, signal]) => (
                  <div key={name}>
                    <span>{name}</span>
                    {signal.raw_similarity === null ? (
                      <span className="hx-sig-track hatched" aria-hidden="true" />
                    ) : (
                      <span className="hx-sig-track" aria-hidden="true">
                        <i style={{ width: `${Math.max(2, Math.min(100, signal.raw_similarity * 100))}%` }} />
                      </span>
                    )}
                    <strong>{signal.status}</strong>
                    <small>
                      {signal.raw_similarity === null ? signal.reason : signal.raw_similarity.toFixed(3)}
                    </small>
                  </div>
                ))}
              </div>
              <div className="identity-alternatives">
                <strong>Alternatives / counterexamples</strong>
                {selectedCandidate.alternatives.map((alternative) => (
                  <span key={`${alternative.rank}:${alternative.target_id}`}>
                    #{alternative.rank} {alternative.target_text ?? alternative.target_id.slice(0, 8)} ·{' '}
                    {alternative.raw_similarity?.toFixed(3) ?? 'unavailable'}
                  </span>
                ))}
              </div>
              <div className="identity-review-history">
                <strong>Review history</strong>
                {selectedCandidate.review_conflict?.status === 'CONTESTED' ? (
                  <span role="status" className="identity-conflict-badge">
                    CONTESTED: competing judgments require explicit cluster split/retraction
                  </span>
                ) : null}
                {selectedCandidate.reviews.length ? selectedCandidate.reviews.map((review) => (
                  <span key={review.id}>
                    #{review.sequence} {review.decision} {review.relation_type ?? ''} · {review.reviewer}
                  </span>
                )) : <span>Нет human review.</span>}
              </div>
              <div className="identity-review-form">
                <input
                  aria-label="Reviewer"
                  onChange={(event) => setReviewer(event.target.value)}
                  placeholder="Reviewer identity"
                  value={reviewer}
                />
                <select
                  aria-label="Semantic relation"
                  onChange={(event) => setRelationType(event.target.value as SemanticIdentityRelationType)}
                  value={relationType}
                >
                  {relationTypes.map((relation) => <option key={relation}>{relation}</option>)}
                </select>
                <button
                  disabled={!reviewer.trim() || reviewMutation.isPending}
                  onClick={() => reviewMutation.mutate({
                    corpusId,
                    candidateId: selectedCandidate.id,
                    reviewerName: reviewer,
                    decision: 'CONFIRMED',
                    relation: relationType,
                  })}
                  type="button"
                >
                  Confirm typed relation
                </button>
                <button
                  disabled={!reviewer.trim() || reviewMutation.isPending}
                  onClick={() => reviewMutation.mutate({
                    corpusId,
                    candidateId: selectedCandidate.id,
                    reviewerName: reviewer,
                    decision: 'REJECTED',
                  })}
                  type="button"
                >
                  Reject
                </button>
                <button
                  disabled={!reviewer.trim() || reviewMutation.isPending}
                  onClick={() => reviewMutation.mutate({
                    corpusId,
                    candidateId: selectedCandidate.id,
                    reviewerName: reviewer,
                    decision: 'DISPUTED',
                  })}
                  type="button"
                >
                  Disputed
                </button>
                <button
                  disabled={!reviewer.trim() || reviewMutation.isPending}
                  onClick={() => reviewMutation.mutate({
                    corpusId,
                    candidateId: selectedCandidate.id,
                    reviewerName: reviewer,
                    decision: 'ABSTAIN',
                  })}
                  type="button"
                >
                  Abstain
                </button>
              </div>
              {reviewMutation.error ? <p role="alert">{String(reviewMutation.error)}</p> : null}
            </div>
          ) : <p>Выберите candidate pair.</p>}
        </section>
      </div>

      <section aria-label="Chronological mention browser">
        <div className="semantic-identity-section-title">
          <div>
            <span>CHRONOLOGICAL MENTIONS</span>
            <h2>История пропозиций</h2>
          </div>
          <small>
            {artifact.chronological_mentions.length} proposition ·{' '}
            {artifact.chronological_concept_mentions.length} concept mentions
          </small>
        </div>
        <div className="identity-mention-browser">
          {propositionMentionPage.items.map((mention) => {
            const mentionCandidates = candidatesByMention.get(mention.id) ?? []
            const producer = mention.producer.model
              ?? mention.producer.pipeline_version
              ?? mention.producer.analysis_run_id
            return (
              <article key={mention.id}>
                <time>{new Date(mention.occurred_at).toLocaleString('ru-RU')}</time>
                <p>{mention.text}</p>
                <div>
                  <span>exact: {mention.exact_identity?.status ?? 'unavailable'}</span>
                  <span>
                    cluster: {mention.identity_reference
                      ? `${mention.identity_reference.identity_level} · v${mention.identity_reference.cluster_version}`
                      : 'none'}
                  </span>
                  <span>
                    validation: {mention.identity_reference?.validation_status ?? 'UNEVALUATED'}
                  </span>
                </div>
                <small>
                  source {mention.revision_id.slice(0, 8)} · span {mention.start_codepoint}–{mention.end_codepoint}
                  {' · '}{mention.language} · producer {producer}
                </small>
                <SourceEvidenceButton
                  messageId={mention.message_id}
                  revisionId={mention.revision_id}
                  onOpenEvidence={onOpenEvidence}
                />
                {mention.exact_identity?.unavailable_reasons.length ? (
                  <small>{mention.exact_identity.unavailable_reasons.join(' · ')}</small>
                ) : null}
                <div className="identity-alternatives">
                  <strong>Candidate alternatives / counterexamples</strong>
                  {mentionCandidates.length ? mentionCandidates.map((candidate) => {
                    const isSource = candidate.source_id === mention.id
                    const counterpart = isSource
                      ? candidate.target_text ?? candidate.target_id
                      : candidate.source_text ?? candidate.source_id
                    return (
                      <span key={candidate.id}>
                        {counterpart} · similarity{' '}
                        {candidate.raw_similarity?.toFixed(3) ?? 'unavailable'}
                      </span>
                    )
                  }) : <span>Нет bounded identity candidates.</span>}
                </div>
              </article>
            )
          })}
          <CollectionPagination label="proposition mentions" pagination={propositionMentionPage} />
          {conceptMentionPage.items.map((mention) => {
            const mentionCandidates = candidatesByMention.get(mention.id) ?? []
            return (
              <article key={mention.id}>
                <time>{new Date(mention.occurred_at).toLocaleString('ru-RU')}</time>
                <p>{mention.exact_text}</p>
                <div>
                  <span>concept: {mention.mention_kind}</span>
                  <span>
                    cluster: {mention.identity_reference
                      ? `${mention.identity_reference.identity_level} · v${mention.identity_reference.cluster_version}`
                      : 'none'}
                  </span>
                  <span>
                    validation: {mention.identity_reference?.validation_status ?? 'UNEVALUATED'}
                  </span>
                </div>
                <small>
                  source {mention.revision_id.slice(0, 8)} · span {mention.start_codepoint}–{mention.end_codepoint}
                  {' · '}{mention.language} · producer {mention.producer}
                </small>
                <SourceEvidenceButton
                  messageId={mention.message_id}
                  revisionId={mention.revision_id}
                  onOpenEvidence={onOpenEvidence}
                />
                <div className="identity-alternatives">
                  <strong>Candidate alternatives / counterexamples</strong>
                  {mentionCandidates.length ? mentionCandidates.map((candidate) => {
                    const isSource = candidate.source_id === mention.id
                    const counterpart = isSource
                      ? candidate.target_text ?? candidate.target_id
                      : candidate.source_text ?? candidate.source_id
                    return (
                      <span key={candidate.id}>
                        {counterpart} · similarity{' '}
                        {candidate.raw_similarity?.toFixed(3) ?? 'unavailable'}
                      </span>
                    )
                  }) : <span>Нет bounded identity candidates.</span>}
                </div>
              </article>
            )
          })}
          <CollectionPagination label="concept mentions" pagination={conceptMentionPage} />
        </div>
      </section>

      <section aria-label="Cluster history">
        <div className="semantic-identity-section-title">
          <div>
            <span>REVERSIBLE CLUSTERS</span>
            <h2>Version history</h2>
          </div>
          <small>
            {artifact.proposition_clusters.length} proposition · {artifact.concept_clusters.length} concept clusters
          </small>
        </div>
        <div className="identity-cluster-list">
          {propositionClusterPage.items.map((cluster) => (
            <article key={cluster.id}>
              <strong>PROPOSITION · {cluster.identity_level} · v{cluster.version}</strong>
              <span>{cluster.decision_type} · {cluster.members.length} members</span>
              <span>validation {cluster.validation_status}</span>
              {cluster.support_status ? (
                <span>
                  status {cluster.support_status}
                  {cluster.support_status === 'CONTESTED'
                    ? ' · требуется явное разделение (SPLIT)'
                    : ''}
                </span>
              ) : null}
              <small>
                predecessors {cluster.predecessor_ids.length ? cluster.predecessor_ids.join(', ') : 'none'}
              </small>
              {cluster.is_active !== false && cluster.members.length >= 2 ? (
                <button
                  type="button"
                  onClick={() => {
                    splitMutation.reset()
                    setSplitTarget({ corpusId, runId: selectedRunId, scope: 'proposition', cluster })
                    setSplitReviewer(reviewer || '')
                    setSplitContestingReviewId(cluster.contesting_review_ids?.[0] ?? '')
                  }}
                >
                  Разделить / отозвать кластер (SPLIT)
                </button>
              ) : null}
            </article>
          ))}
          <CollectionPagination label="proposition clusters" pagination={propositionClusterPage} />
          {conceptClusterPage.items.map((cluster) => (
            <article key={cluster.id}>
              <strong>CONCEPT · {cluster.identity_level} · v{cluster.version}</strong>
              <span>{cluster.decision_type} · {cluster.members.length} members</span>
              <span>validation {cluster.validation_status}</span>
              {cluster.support_status ? (
                <span>
                  status {cluster.support_status}
                  {cluster.support_status === 'CONTESTED'
                    ? ' · требуется явное разделение (SPLIT)'
                    : ''}
                </span>
              ) : null}
              <small>
                predecessors {cluster.predecessor_ids.length ? cluster.predecessor_ids.join(', ') : 'none'}
              </small>
              {cluster.is_active !== false && cluster.members.length >= 2 ? (
                <button
                  type="button"
                  onClick={() => {
                    splitMutation.reset()
                    setSplitTarget({ corpusId, runId: selectedRunId, scope: 'concept', cluster })
                    setSplitReviewer(reviewer || '')
                    setSplitContestingReviewId(cluster.contesting_review_ids?.[0] ?? '')
                  }}
                >
                  Разделить / отозвать кластер (SPLIT)
                </button>
              ) : null}
            </article>
          ))}
          <CollectionPagination label="concept clusters" pagination={conceptClusterPage} />
        </div>
        {activeSplitTarget ? (
          <div className="identity-split-form" aria-label="Разделение кластера">
            <h3>
              Разделить {activeSplitTarget.scope === 'proposition' ? 'пропозиционный' : 'концептуальный'}{' '}
              кластер {activeSplitTarget.cluster.id.slice(0, 8)}… ({activeSplitTarget.cluster.members.length}{' '}
              участников → одиночные версии SPLIT)
            </h3>
            <label>
              Ревьюер разделения
              <input
                aria-label="Ревьюер разделения"
                value={splitReviewer}
                onChange={(event) => setSplitReviewer(event.target.value)}
              />
            </label>
            <label>
              Обоснование разделения
              <textarea
                aria-label="Обоснование разделения"
                value={splitRationale}
                onChange={(event) => setSplitRationale(event.target.value)}
              />
            </label>
            <label>
              ID оспаривающего review (опционально)
              <input
                aria-label="ID оспаривающего review"
                value={splitContestingReviewId}
                onChange={(event) => setSplitContestingReviewId(event.target.value)}
              />
            </label>
            <button
              type="button"
              disabled={
                splitMutation.isPending ||
                !splitReviewer.trim() ||
                !splitRationale.trim()
              }
              onClick={() =>
                splitMutation.mutate({
                  corpusId,
                  runId: selectedRunId,
                  scope: activeSplitTarget.scope,
                  clusterId: activeSplitTarget.cluster.id,
                  reviewer: splitReviewer,
                  rationale: splitRationale,
                  contestingReviewId: splitContestingReviewId,
                })
              }
            >
              {splitMutation.isPending ? 'Разделяем…' : 'Подтвердить SPLIT'}
            </button>
            <button
              type="button"
              onClick={() => {
                splitMutation.reset()
                setSplitTarget(null)
              }}
            >
              Отмена
            </button>
            {splitMutation.error ? <p role="alert">{String(splitMutation.error)}</p> : null}
          </div>
        ) : null}
      </section>

      <ArtifactDetails value={artifact} />
      </div>
    </main>
  )
}
