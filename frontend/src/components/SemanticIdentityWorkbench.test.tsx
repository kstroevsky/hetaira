import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { makeValidityReport } from '../test/validity'
import { SemanticIdentityWorkbench } from './SemanticIdentityWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function identityArtifact() {
  return {
    run: {
      id: 'run-identity',
      snapshot_id: 'snapshot-1',
      run_type: 'semantic-identity',
      status: 'completed',
      progress: 1,
      configuration: { analysis_version: 'semantic-identity@0.1.0' },
      started_at: '2026-09-27T06:00:00Z',
      completed_at: '2026-09-27T06:01:00Z',
      error: null,
    },
    validity_report: makeValidityReport({
      unavailable_reasons: ['semantic_identity_not_independently_validated'],
    }),
    identity_contract: {
      levels: [
        'EXACT_IDENTITY',
        'REVIEWED_SEMANTIC_IDENTITY',
        'PROVISIONAL_SEMANTIC_NEIGHBORHOOD',
      ],
      accepted_grouping_levels: ['EXACT_IDENTITY', 'REVIEWED_SEMANTIC_IDENTITY'],
      provisional_neighborhoods_are_clusters: false,
      similarity_is_transitive: false,
      identity_union_relations: ['SEMANTICALLY_EQUIVALENT'],
      non_union_relations: ['REFINES', 'SPECIALIZES', 'REVISES', 'CONTRADICTS', 'RELATED'],
      human_confirmation_is_scientific_validation: false,
    },
    proposition_mentions: [],
    concept_mentions: [],
    candidate_pairs: [
      {
        id: 'candidate-1',
        source_scope: 'PROPOSITION_MENTION',
        source_id: 'prop-a',
        source_text: 'Анна отправит отчёт.',
        target_scope: 'PROPOSITION_MENTION',
        target_id: 'prop-b',
        target_text: 'Борис отправит отчёт.',
        lexical_signal: signal('bounded_token_jaccard', 0.7),
        lemma_signal: signal('bounded_lemma_jaccard', 0.8),
        entity_signal: signal('resolved_entity_overlap', 0),
        srl_signal: unavailableSignal('semantic_role_signature_overlap'),
        encoder_signal: unavailableSignal('pinned_message_embedding_cosine_context_proxy'),
        raw_similarity: 0.5,
        calibrated_probability: null,
        score_semantics: 'operational_similarity_evidence_not_probability',
        candidate_state: 'PROVISIONAL_SEMANTIC_NEIGHBORHOOD',
        alternatives: [
          { target_id: 'prop-b', target_text: 'Борис отправит отчёт.', rank: 1, raw_similarity: 0.5 },
          { target_id: 'prop-c', target_text: 'Отчёт уже отправлен.', rank: 2, raw_similarity: 0.4 },
        ],
        reviews: [],
      },
    ],
    proposition_clusters: [
      {
        id: 'cluster-1',
        cluster_key: 'key-1',
        version: 1,
        predecessor_ids: [],
        decision_type: 'CREATE',
        identity_level: 'EXACT_IDENTITY',
        identity_key_version: 'proposition-exact-identity@0.1.0',
        validation_status: 'UNEVALUATED',
        validation_evidence: {},
        members: [{ proposition_id: 'prop-c' }],
      },
    ],
    concept_clusters: [
      {
        id: 'concept-cluster-1',
        cluster_key: 'concept-key-1',
        version: 2,
        predecessor_ids: ['concept-cluster-0'],
        decision_type: 'SPLIT',
        identity_level: 'REVIEWED_SEMANTIC_IDENTITY',
        identity_key_version: 'concept-exact-identity@0.1.0',
        validation_status: 'UNEVALUATED',
        validation_evidence: {},
        members: [{ mention_id: 'concept-a' }],
      },
    ],
    relations: [],
    chronological_mentions: [
      {
        id: 'prop-a',
        source_annotation_id: 'annotation-a',
        message_id: 'message-a',
        revision_id: 'revision-a',
        start_codepoint: 0,
        end_codepoint: 21,
        text: 'Анна отправит отчёт.',
        language: 'ru',
        proposition_type: 'claim',
        producer: {
          analysis_run_id: 'foundation-run',
          pipeline_version: 'foundation@0.1.0',
          model_provider: 'deterministic',
          model: 'rules-ru-v1',
        },
        occurred_at: '2026-09-27T05:00:00Z',
        exact_identity: {
          status: 'unavailable',
          identity_level: null,
          identity_key: null,
          key_version: 'proposition-exact-identity@0.1.0',
          structure: {},
          unavailable_reasons: ['predicate_arguments_unresolved'],
          scientific_status: 'provisional_until_independent_identity_validation',
        },
        identity_reference: null,
      },
    ],
    chronological_concept_mentions: [
      {
        id: 'concept-a',
        message_id: 'message-a',
        revision_id: 'revision-a',
        start_codepoint: 0,
        end_codepoint: 4,
        exact_text: 'Анна',
        normalized_text: 'анна',
        mention_kind: 'ENTITY',
        language: 'ru',
        producer: 'linguistic-entity-baseline',
        evidence: [],
        occurred_at: '2026-09-27T05:00:00Z',
        identity_reference: {
          identity_level: 'REVIEWED_SEMANTIC_IDENTITY',
          cluster_id: 'concept-cluster-1',
          cluster_key: 'concept-key-1',
          cluster_version: 2,
          identity_key_version: 'concept-exact-identity@0.1.0',
          exact_identity_key: null,
          validation_status: 'UNEVALUATED',
        },
      },
    ],
    guardrails: [],
  }
}

it('keeps similarity provisional while exposing review and chronological identity evidence', async () => {
  const artifact = identityArtifact()
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/api/corpora/c1/semantic-identity')) {
      return new Response(JSON.stringify(artifact), { status: 200 })
    }
    if (
      url.endsWith('/api/semantic-identity/candidates/candidate-1/reviews')
      && init?.method === 'POST'
    ) {
      return new Response(JSON.stringify({ id: 'review-1' }), { status: 201 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onOpenEvidence = vi.fn()

  render(
    <QueryClientProvider client={client}>
      <SemanticIdentityWorkbench corpusId="c1" onOpenEvidence={onOpenEvidence} />
    </QueryClientProvider>,
  )

  expect((await screen.findAllByText('Анна отправит отчёт.')).length).toBeGreaterThan(0)
  expect(screen.getByText('PROVISIONAL_SEMANTIC_NEIGHBORHOOD')).toBeVisible()
  expect(screen.getByText('PROPOSITION_MENTION')).toBeVisible()
  expect(screen.getByText(/CONCEPT · REVIEWED_SEMANTIC_IDENTITY · v2/)).toBeVisible()
  expect(screen.getByText(/1 proposition · 1 concept clusters/)).toBeVisible()
  expect(screen.getByText(/1 proposition · 1 concept mentions/)).toBeVisible()
  expect(screen.getByText('concept: ENTITY')).toBeVisible()
  expect(screen.getByText('operational_similarity_evidence_not_probability')).toBeVisible()
  expect(screen.getByText(/#2 Отчёт уже отправлен\. · 0.400/)).toBeVisible()
  expect(screen.getByText(/source revision · span 0–21 · ru · producer rules-ru-v1/)).toBeVisible()
  expect(screen.getByText(/Борис отправит отчёт\. · similarity 0.500/)).toBeVisible()
  expect(screen.getByText(/predicate_arguments_unresolved/)).toBeVisible()
  expect(screen.getByText(/human confirmation validated: no/)).toBeVisible()
  expect(screen.getAllByText(/validation UNEVALUATED/)).toHaveLength(2)
  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()
  fireEvent.click(screen.getAllByRole('button', { name: /Открыть source evidence: message-a/i })[0])
  expect(onOpenEvidence).toHaveBeenCalledWith('message-a')

  fireEvent.change(screen.getByLabelText('Reviewer'), { target: { value: 'reviewer-a' } })
  fireEvent.change(screen.getByLabelText('Semantic relation'), {
    target: { value: 'CONTRADICTS' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Confirm typed relation' }))

  await waitFor(() => {
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(post).toBeDefined()
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      reviewer: 'reviewer-a',
      decision: 'CONFIRMED',
      relation_type: 'CONTRADICTS',
    })
  })
})

it('shows resource preflight before creating a semantic identity run', async () => {
  const preflight = {
    execution_class: 'SMALL-N RESEARCH', allowed: true, refusal_reason: null,
    snapshot_id: 'snapshot-1', snapshot_manifest_hash: 'a'.repeat(64),
    estimated_input: {
      units: 12, unit: 'messages', messages: 12, snapshot_messages: 12,
      text_codepoints: 800, text_bytes_upper_bound: 3200,
      basis: 'frozen_snapshot_membership_and_revision_text',
    },
    estimated_output: {
      rows: 48, rows_per_input_assumption: 4, input_unit: 'messages',
      rows_per_message_assumption: 4, bytes: 49152, bytes_per_row_assumption: 1024,
      basis: 'conservative_registry_heuristic',
    },
    peak_memory_strategy: 'Bounded research workload.',
    configured_resource_caps: { max_input_messages: 10000 }, bounded_state: {},
    benchmark_status: 'cap_enforced',
  }
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/corpora/c1/semantic-identity')) {
      return new Response('not found', { status: 404 })
    }
    if (url.endsWith('/api/corpora/c1/analysis-preflight/semantic-identity')) {
      return new Response(JSON.stringify(preflight), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(
    <QueryClientProvider client={client}>
      <SemanticIdentityWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  expect(await screen.findByText('Построить identity run')).toBeVisible()
  expect(await screen.findByLabelText('Оценка ресурсов анализа')).toHaveTextContent('12 сообщений')
})

it('submits exact embedding dependency selectors when creating semantic identity', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    requests.push({ url, init })
    if (url.endsWith('/api/corpora/c1/semantic-identity') && !init?.method) {
      return new Response('not found', { status: 404 })
    }
    if (url.endsWith('/api/corpora/c1/analysis-preflight/semantic-identity')) {
      return new Response(JSON.stringify({
        execution_class: 'SMALL-N RESEARCH', allowed: true, refusal_reason: null,
        snapshot_id: 'snapshot-1', snapshot_manifest_hash: 'a'.repeat(64),
        estimated_input: { units: 1, unit: 'messages', messages: 1, snapshot_messages: 1, text_codepoints: 1, text_bytes_upper_bound: 4, basis: 'test' },
        estimated_output: { rows: 1, rows_per_input_assumption: 1, input_unit: 'messages', rows_per_message_assumption: 1, bytes: 1, bytes_per_row_assumption: 1, basis: 'test' },
        peak_memory_strategy: 'test', configured_resource_caps: {}, bounded_state: {}, benchmark_status: 'cap_enforced',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    if (url.endsWith('/api/corpora/c1/semantic-identity-runs') && init?.method === 'POST') {
      return new Response('fixture stops after request capture', { status: 422 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticIdentityWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  fireEvent.change(await screen.findByLabelText('Embedding feature-set ID'), {
    target: { value: 'feature-set-1' },
  })
  fireEvent.change(screen.getByLabelText('Embedding producer run ID'), {
    target: { value: 'feature-run-1' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Построить identity run' }))

  await waitFor(() => {
    const request = requests.find((item) => item.url.endsWith('/semantic-identity-runs'))
    expect(request).toBeDefined()
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      feature_set_id: 'feature-set-1',
      feature_run_id: 'feature-run-1',
    })
  })
})

function signal(method: string, rawSimilarity: number) {
  return {
    status: 'available',
    method,
    raw_similarity: rawSimilarity,
    calibrated_probability: null,
    score_semantics: 'similarity_evidence_not_probability',
    reason: null,
  }
}

function unavailableSignal(method: string) {
  return {
    status: 'unavailable',
    method,
    raw_similarity: null,
    calibrated_probability: null,
    score_semantics: 'similarity_evidence_not_probability',
    reason: 'required_structured_signal_unavailable',
  }
}

it('supports REJECTED review, CONTESTED disclosure, cluster SPLIT, temporal_scope, and historical runs', async () => {
  const baseArtifact = {
    run: {
      id: 'run-identity-2',
      snapshot_id: 'snapshot-2',
      run_type: 'semantic-identity',
      status: 'completed',
      progress: 1,
      configuration: { analysis_version: 'semantic-identity@0.2.0' },
      started_at: '2026-09-28T06:00:00Z',
      completed_at: '2026-09-28T06:01:00Z',
      error: null,
    },
    validity_report: makeValidityReport(),
    temporal_scope: {
      availability_status: 'KNOWN',
      predictive_eligible: false,
      snapshot_max_event_at: '2026-09-28T05:00:00Z',
    },
    identity_contract: {
      levels: ['EXACT_IDENTITY', 'REVIEWED_SEMANTIC_IDENTITY', 'PROVISIONAL_SEMANTIC_NEIGHBORHOOD'],
      accepted_grouping_levels: ['EXACT_IDENTITY', 'REVIEWED_SEMANTIC_IDENTITY'],
      provisional_neighborhoods_are_clusters: false,
      similarity_is_transitive: false,
      identity_union_relations: ['SEMANTICALLY_EQUIVALENT'],
      non_union_relations: ['REFINES', 'SPECIALIZES', 'REVISES', 'CONTRADICTS', 'RELATED'],
      human_confirmation_is_scientific_validation: false,
    },
    proposition_mentions: [],
    concept_mentions: [],
    candidate_pairs: [
      {
        id: 'candidate-contested',
        source_scope: 'PROPOSITION_MENTION',
        source_id: 'prop-1',
        source_text: 'План на пятницу.',
        target_scope: 'PROPOSITION_MENTION',
        target_id: 'prop-2',
        target_text: 'План на следующую неделю.',
        lexical_signal: signal('bounded_token_jaccard', 0.6),
        lemma_signal: signal('bounded_lemma_jaccard', 0.6),
        entity_signal: signal('resolved_entity_overlap', 0),
        srl_signal: unavailableSignal('srl'),
        encoder_signal: unavailableSignal('encoder'),
        raw_similarity: 0.6,
        calibrated_probability: null,
        score_semantics: 'operational_similarity_evidence_not_probability',
        candidate_state: 'REVIEWED_SEMANTIC_IDENTITY',
        alternatives: [],
        reviews: [
          { id: 'rev-1', sequence: 1, reviewer: 'r1', decision: 'CONFIRMED', relation_type: 'SEMANTICALLY_EQUIVALENT', evidence: [], reviewed_at: '2026-09-28T06:02:00Z' },
          { id: 'rev-reject-1', sequence: 2, reviewer: 'r2', decision: 'REJECTED', relation_type: null, evidence: [], reviewed_at: '2026-09-28T06:03:00Z' },
        ],
        review_conflict: {
          status: 'CONTESTED',
          contesting_review_ids: ['rev-reject-1'],
        },
      },
    ],
    proposition_clusters: [
      {
        id: 'cluster-contested',
        cluster_key: 'key-contested',
        version: 2,
        predecessor_ids: ['cluster-prev'],
        decision_type: 'MERGE',
        identity_level: 'REVIEWED_SEMANTIC_IDENTITY',
        identity_key_version: 'proposition-exact-identity@0.2.0',
        validation_status: 'UNEVALUATED',
        validation_evidence: {},
        members: [{ proposition_id: 'prop-1' }, { proposition_id: 'prop-2' }],
        is_active: true,
        support_status: 'CONTESTED',
        contesting_review_ids: ['rev-reject-1'],
      },
    ],
    concept_clusters: [
      {
        id: 'concept-cluster-2',
        cluster_key: 'concept-key-2',
        version: 2,
        predecessor_ids: [],
        decision_type: 'MERGE',
        identity_level: 'REVIEWED_SEMANTIC_IDENTITY',
        identity_key_version: 'concept-exact-identity@0.1.0',
        validation_status: 'UNEVALUATED',
        validation_evidence: {},
        members: [{ mention_id: 'c-1' }, { mention_id: 'c-2' }],
        is_active: true,
        support_status: 'UNCONTESTED',
      },
    ],
    relations: [],
    chronological_mentions: [],
    chronological_concept_mentions: [],
    guardrails: [],
  }

  const splitArtifact = {
    ...baseArtifact,
    proposition_clusters: [
      { ...baseArtifact.proposition_clusters[0], is_active: false, support_status: 'SUPERSEDED' },
      {
        id: 'cluster-split-1',
        cluster_key: 'key-split-1',
        version: 3,
        predecessor_ids: ['cluster-contested'],
        decision_type: 'SPLIT',
        identity_level: 'REVIEWED_SEMANTIC_IDENTITY',
        identity_key_version: 'proposition-exact-identity@0.2.0',
        validation_status: 'UNEVALUATED',
        validation_evidence: {},
        members: [{ proposition_id: 'prop-1' }],
        is_active: true,
        support_status: 'UNCONTESTED',
      },
    ],
  }

  const conceptSplitArtifact = {
    ...splitArtifact,
    concept_clusters: [
      { ...baseArtifact.concept_clusters[0], is_active: false, support_status: 'SUPERSEDED' },
      {
        id: 'concept-cluster-split-1',
        cluster_key: 'concept-key-split-1',
        version: 3,
        predecessor_ids: ['concept-cluster-2'],
        decision_type: 'SPLIT',
        identity_level: 'REVIEWED_SEMANTIC_IDENTITY',
        identity_key_version: 'concept-exact-identity@0.1.0',
        validation_status: 'UNEVALUATED',
        validation_evidence: {},
        members: [{ mention_id: 'c-1' }],
        is_active: true,
        support_status: 'UNCONTESTED',
      },
    ],
  }

  const historicalArtifact = {
    ...baseArtifact,
    run: { ...baseArtifact.run, id: 'run-identity-1', snapshot_id: 'snapshot-1', configuration: { analysis_version: 'semantic-identity@0.1.0' } },
    candidate_pairs: [],
  }

  let currentLatest: Record<string, unknown> = baseArtifact
  const requests: Array<{ url: string; method: string; body: unknown }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    requests.push({ url, method, body })

    if (url.endsWith('/api/corpora/c1/semantic-identity/runs')) {
      return new Response(JSON.stringify([
        { id: 'run-identity-2', snapshot_id: 'snapshot-2', run_type: 'semantic-identity', status: 'completed', started_at: null, completed_at: '2026-09-28T06:01:00Z' },
        { id: 'run-identity-1', snapshot_id: 'snapshot-1', run_type: 'semantic-identity', status: 'completed', started_at: null, completed_at: '2026-09-27T06:01:00Z' },
      ]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/semantic-identity?run_id=run-identity-1')) {
      return new Response(JSON.stringify(historicalArtifact), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/semantic-identity')) {
      return new Response(JSON.stringify(currentLatest), { status: 200 })
    }
    if (url.endsWith('/api/semantic-identity/candidates/candidate-contested/reviews') && method === 'POST') {
      return new Response(JSON.stringify({ id: 'rev-reject-2' }), { status: 201 })
    }
    if (url.endsWith('/api/corpora/c1/semantic-identity/proposition-clusters/cluster-contested/split') && method === 'POST') {
      currentLatest = splitArtifact
      return new Response(JSON.stringify(splitArtifact), { status: 201 })
    }
    if (url.endsWith('/api/corpora/c1/semantic-identity/concept-clusters/concept-cluster-2/split') && method === 'POST') {
      currentLatest = conceptSplitArtifact
      return new Response(JSON.stringify(conceptSplitArtifact), { status: 201 })
    }
    return new Response('not found', { status: 404 })
  }))

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticIdentityWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  expect(await screen.findByText(/availability: KNOWN · retrospective only/)).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent(/CONTESTED/)
  expect(screen.getByText(/status CONTESTED · требуется явное разделение \(SPLIT\)/)).toBeVisible()

  fireEvent.change(screen.getByLabelText('Reviewer'), { target: { value: 'reviewer-b' } })
  fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
  await waitFor(() => {
    const req = requests.find((item) => item.url.endsWith('/candidates/candidate-contested/reviews'))
    expect(req?.body).toEqual({ reviewer: 'reviewer-b', decision: 'REJECTED' })
  })

  const splitButtons = screen.getAllByRole('button', { name: 'Разделить / отозвать кластер (SPLIT)' })
  expect(splitButtons).toHaveLength(2)
  fireEvent.click(splitButtons[0])
  expect(screen.getByLabelText('ID оспаривающего review')).toHaveValue('rev-reject-1')
  fireEvent.change(screen.getByLabelText('Обоснование разделения'), {
    target: { value: 'Different temporal referents' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Подтвердить SPLIT' }))

  await waitFor(() => {
    const req = requests.find((item) =>
      item.url.endsWith('/proposition-clusters/cluster-contested/split'),
    )
    expect(req?.body).toEqual({
      reviewer: 'reviewer-b',
      rationale: 'Different temporal referents',
      contesting_review_id: 'rev-reject-1',
    })
  })
  expect(await screen.findByText(/SPLIT · 1 members/)).toBeVisible()

  // Also test concept cluster split and confirm updated concept SPLIT cluster renders
  fireEvent.click(screen.getByRole('button', { name: 'Разделить / отозвать кластер (SPLIT)' }))
  fireEvent.change(screen.getByLabelText('Обоснование разделения'), {
    target: { value: 'Distinct concepts' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Подтвердить SPLIT' }))
  await waitFor(() => {
    const req = requests.find((item) =>
      item.url.endsWith('/concept-clusters/concept-cluster-2/split'),
    )
    expect(req?.body).toEqual({
      reviewer: 'reviewer-b',
      rationale: 'Distinct concepts',
    })
  })
  await waitFor(() => {
    expect(screen.queryByRole('button', { name: 'Разделить / отозвать кластер (SPLIT)' })).not.toBeInTheDocument()
  })
  expect(screen.getByText(/CONCEPT · REVIEWED_SEMANTIC_IDENTITY · v3/)).toBeVisible()

  // Switch to historical run
  const runSelect = await screen.findByLabelText('Запуск semantic identity')
  fireEvent.change(runSelect, { target: { value: 'run-identity-1' } })
  expect(await screen.findByText('DOM-01 · semantic-identity@0.1.0')).toBeVisible()
  expect(requests.some((item) => item.url.endsWith('/semantic-identity?run_id=run-identity-1'))).toBe(true)
})

it('exposes historical runs from empty latest snapshot and resets form/error state across corpus switches', async () => {
  const historicalArtifact = {
    run: {
      id: 'run-snap1',
      snapshot_id: 'snap-1',
      run_type: 'semantic-identity',
      status: 'completed',
      progress: 1,
      configuration: { analysis_version: 'semantic-identity@0.2.0' },
      started_at: '2026-09-27T06:00:00Z',
      completed_at: '2026-09-27T06:01:00Z',
      error: null,
    },
    validity_report: makeValidityReport(),
    identity_contract: {
      levels: ['EXACT_IDENTITY', 'REVIEWED_SEMANTIC_IDENTITY', 'PROVISIONAL_SEMANTIC_NEIGHBORHOOD'],
      accepted_grouping_levels: ['EXACT_IDENTITY', 'REVIEWED_SEMANTIC_IDENTITY'],
      provisional_neighborhoods_are_clusters: false,
      similarity_is_transitive: false,
      identity_union_relations: ['SEMANTICALLY_EQUIVALENT'],
      non_union_relations: ['REFINES', 'SPECIALIZES', 'REVISES', 'CONTRADICTS', 'RELATED'],
      human_confirmation_is_scientific_validation: false,
    },
    proposition_mentions: [],
    concept_mentions: [],
    candidate_pairs: [],
    proposition_clusters: [],
    concept_clusters: [],
    relations: [],
    chronological_mentions: [],
    chronological_concept_mentions: [],
    guardrails: [],
  }

  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/corpora/c1/semantic-identity/runs')) {
      return new Response(JSON.stringify([
        { id: 'run-snap1', snapshot_id: 'snap-1', run_type: 'semantic-identity', status: 'completed', started_at: null, completed_at: '2026-09-27T06:01:00Z' },
      ]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/semantic-identity?run_id=run-snap1')) {
      return new Response(JSON.stringify(historicalArtifact), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c2/semantic-identity/runs')) {
      return new Response('upstream failure', { status: 500 })
    }
    return new Response('not found', { status: 404 })
  }))

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { rerender } = render(
    <QueryClientProvider client={client}>
      <SemanticIdentityWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  fireEvent.change(await screen.findByLabelText('Embedding feature-set ID'), {
    target: { value: 'c1-feature-set' },
  })
  const emptyRunSelect = await screen.findByLabelText('Запуск semantic identity')
  fireEvent.change(emptyRunSelect, { target: { value: 'run-snap1' } })
  expect(await screen.findByText('DOM-01 · semantic-identity@0.2.0')).toBeVisible()

  // Round-trip back from historical run to unbuilt latest snapshot screen
  fireEvent.click(screen.getByRole('button', { name: 'К последнему снимку' }))
  expect(await screen.findByRole('button', { name: 'Построить identity run' })).toBeVisible()

  // Switch to corpus c2 without changing key prop on parent — state must reset & /runs 500 must surface
  rerender(
    <QueryClientProvider client={client}>
      <SemanticIdentityWorkbench corpusId="c2" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )
  expect(await screen.findByLabelText('Embedding feature-set ID')).toHaveValue('')
  expect(await screen.findByRole('alert')).toHaveTextContent(/upstream failure/)
})

it('counts confirmed groups, not decisions, as human-verified identity', async () => {
  const artifact = identityArtifact()
  const review = (id: string, decision: string) => ({
    id,
    sequence: 1,
    reviewer: 'reviewer-a',
    decision,
    relation_type: null,
    evidence: [],
    reviewed_at: '2026-09-27T07:00:00Z',
  })
  const [candidate] = artifact.candidate_pairs
  const [concept] = artifact.concept_clusters
  const withReviews = {
    ...artifact,
    candidate_pairs: [
      { ...candidate, id: 'candidate-rejected', reviews: [review('r1', 'REJECTED')] },
      { ...candidate, id: 'candidate-abstained', reviews: [review('r2', 'ABSTAIN')] },
      { ...candidate, id: 'candidate-open', reviews: [] },
    ],
    // A replaced version of a confirmed group must not count either.
    concept_clusters: [{ ...concept, is_active: false }],
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.endsWith('/api/corpora/c1/semantic-identity')) {
        return new Response(JSON.stringify(withReviews), { status: 200 })
      }
      if (url.endsWith('/semantic-identity/runs')) {
        return new Response(JSON.stringify([]), { status: 200 })
      }
      return new Response('not found', { status: 404 })
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SemanticIdentityWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  const verified = (await screen.findByText('Проверено человеком')).closest('.hx-funnel-step')
  expect(verified).toHaveTextContent('0 групп')
  expect(verified).toHaveTextContent('отклонено: 1, воздержались: 1')
  expect(verified).not.toHaveTextContent('подтверждена')
  // The rejected pair is decided; the abstained one is still open.
  expect(screen.getByText('2 пары без решения')).toBeVisible()
})
