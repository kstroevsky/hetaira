import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'

import {
  createSemanticIdentityRun,
  fetchSemanticIdentity,
  reviewSemanticIdentityCandidate,
} from '../api/client'
import type { SemanticIdentityRelationType } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { CollectionPagination } from './CollectionPagination'
import { usePagedItems } from './pagedCollection'
import { MethodTip } from './MethodTip'
import { SourceEvidenceButton } from './SourceEvidenceButton'

const relationTypes: SemanticIdentityRelationType[] = [
  'SEMANTICALLY_EQUIVALENT',
  'REFINES',
  'SPECIALIZES',
  'REVISES',
  'CONTRADICTS',
  'RELATED',
]

export function SemanticIdentityWorkbench({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  const queryClient = useQueryClient()
  const [featureSetId, setFeatureSetId] = useState('')
  const [featureRunId, setFeatureRunId] = useState('')
  const identityQuery = useQuery({
    queryKey: ['semantic-identity', corpusId],
    queryFn: () => fetchSemanticIdentity(corpusId),
    retry: false,
  })
  const createMutation = useMutation({
    mutationFn: () => createSemanticIdentityRun(corpusId, {
      ...(featureSetId.trim() ? { feature_set_id: featureSetId.trim() } : {}),
      ...(featureRunId.trim() ? { feature_run_id: featureRunId.trim() } : {}),
    }),
    onSuccess: (data) => {
      queryClient.setQueryData(['semantic-identity', corpusId], data)
    },
  })
  const [selectedCandidateId, setSelectedCandidateId] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [relationType, setRelationType] = useState<SemanticIdentityRelationType>(
    'SEMANTICALLY_EQUIVALENT',
  )
  const reviewMutation = useMutation({
    mutationFn: ({
      candidateId,
      decision,
      relation,
    }: {
      candidateId: string
      decision: 'CONFIRMED' | 'REJECTED' | 'DISPUTED' | 'ABSTAIN'
      relation?: SemanticIdentityRelationType
    }) =>
      reviewSemanticIdentityCandidate(candidateId, {
        reviewer: reviewer.trim(),
        decision,
        relation_type: relation,
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['semantic-identity', corpusId] })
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

  if (identityQuery.isLoading) {
    return <main className="semantic-identity-workbench"><p>Загружаем semantic identity…</p></main>
  }
  if (identityQuery.error || !identityQuery.data) {
    return (
      <main className="semantic-identity-workbench semantic-identity-empty">
        <header>
          <div>
            <span>DOM-01 · REVERSIBLE IDENTITY</span>
            <h1>Идентичность понятий и пропозиций</h1>
            <p>Запуск ещё не создан для активного снимка корпуса.</p>
          </div>
          <MethodTip tip="semanticIdentity" />
        </header>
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
        <button
          className="primary-button"
          disabled={createMutation.isPending}
          onClick={() => createMutation.mutate()}
          type="button"
        >
          {createMutation.isPending ? 'Строим…' : 'Построить identity run'}
        </button>
        {createMutation.error ? <p>{String(createMutation.error)}</p> : null}
      </main>
    )
  }

  const artifact = identityQuery.data
  return (
    <main className="semantic-identity-workbench">
      <header>
        <div>
          <span>DOM-01 · {artifact.run.configuration.analysis_version as string}</span>
          <h1>Идентичность понятий и пропозиций</h1>
          <p>
            Exact и reviewed grouping отделены от provisional similarity; human review сам по себе
            не повышает научную валидность.
          </p>
        </div>
        <MethodTip tip="semanticIdentity" />
      </header>

      <section className="semantic-identity-contract" aria-label="Identity contract">
        <strong>Identity boundary</strong>
        <span>accepted: {artifact.identity_contract.accepted_grouping_levels.join(' · ')}</span>
        <span>similarity transitive: no</span>
        <span>human confirmation validated: no</span>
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
                    candidateId: selectedCandidate.id,
                    decision: 'CONFIRMED',
                    relation: relationType,
                  })}
                  type="button"
                >
                  Confirm typed relation
                </button>
                <button
                  disabled={!reviewer.trim() || reviewMutation.isPending}
                  onClick={() => reviewMutation.mutate({ candidateId: selectedCandidate.id, decision: 'DISPUTED' })}
                  type="button"
                >
                  Disputed
                </button>
                <button
                  disabled={!reviewer.trim() || reviewMutation.isPending}
                  onClick={() => reviewMutation.mutate({ candidateId: selectedCandidate.id, decision: 'ABSTAIN' })}
                  type="button"
                >
                  Abstain
                </button>
              </div>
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
              <small>
                predecessors {cluster.predecessor_ids.length ? cluster.predecessor_ids.join(', ') : 'none'}
              </small>
            </article>
          ))}
          <CollectionPagination label="proposition clusters" pagination={propositionClusterPage} />
          {conceptClusterPage.items.map((cluster) => (
            <article key={cluster.id}>
              <strong>CONCEPT · {cluster.identity_level} · v{cluster.version}</strong>
              <span>{cluster.decision_type} · {cluster.members.length} members</span>
              <span>validation {cluster.validation_status}</span>
              <small>
                predecessors {cluster.predecessor_ids.length ? cluster.predecessor_ids.join(', ') : 'none'}
              </small>
            </article>
          ))}
          <CollectionPagination label="concept clusters" pagination={conceptClusterPage} />
        </div>
      </section>

      <ArtifactDetails value={artifact} />
    </main>
  )
}
