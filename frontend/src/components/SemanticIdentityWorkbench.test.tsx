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

it('keeps similarity provisional while exposing review and chronological identity evidence', async () => {
  const artifact = {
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
