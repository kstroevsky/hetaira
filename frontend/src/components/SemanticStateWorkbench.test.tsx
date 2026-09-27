import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { SemanticStateWorkbench } from './SemanticStateWorkbench'

afterEach(() => cleanup())

it('submits an explicit pinned embedding feature-set selector', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    requests.push({ url: String(input), init })
    if (init?.method === 'POST') {
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    return new Response('not built', { status: 404 })
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticStateWorkbench corpusId="corpus-1" />
    </QueryClientProvider>,
  )

  fireEvent.change(await screen.findByLabelText('Репрезентация'), {
    target: { value: 'sentence_embedding' },
  })
  fireEvent.change(screen.getByLabelText('ID набора признаков'), {
    target: { value: 'feature-set-1' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Построить модели' }))

  await waitFor(() => {
    const request = requests.find((item) => item.init?.method === 'POST')
    expect(request).toBeDefined()
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      representation: 'sentence_embedding',
      feature_set_id: 'feature-set-1',
    })
  })
})

it('labels a legacy artifact without dependency identity instead of crashing', async () => {
  const legacy = {
    artifact_id: 'legacy-artifact',
    content_hash: 'legacy-hash',
    analysis_version: 'semantic-state-dynamics@0.1.0',
    corpus_id: 'corpus-1',
    snapshot_id: 'snapshot-1',
    semantic_change: { status: 'unavailable', terms: [] },
    topic_challengers: { models: {}, agreement: null },
    change_points: { message_activity: [] },
    conversation_states: { status: 'unavailable' },
    guardrail: 'Legacy result.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(legacy), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticStateWorkbench corpusId="corpus-1" />
    </QueryClientProvider>,
  )

  expect(await screen.findByText('Зависимость: legacy_unresolved')).toBeVisible()
})

it('labels outcome-selected semantic and change-point rankings as discovery only', async () => {
  const emptyFamily = (familyKey: string) => ({
    id: `${familyKey}-id`, family_key: familyKey, test_universe: [],
    correction: { method: 'none', rationale: 'discovery only', discovery_flag_policy: 'disabled', promotion_flag_policy: 'disabled' },
  })
  const payload = {
    artifact_id: 'semantic-artifact', content_hash: 'semantic-hash',
    corpus_id: 'corpus-1', snapshot_id: 'snapshot-1',
    resolved_dependencies: { representation: 'tfidf_context', version: 'sklearn-tfidf-v1' },
    semantic_change: {
      status: 'available', representation: 'tfidf_context_fallback', terms: [],
      descriptive_only: true, inference_status: 'unavailable',
      inference_reason: 'outcome_dependent_term_ranking_requires_registered_evaluation_family_or_selection_aware_null',
      hypothesis_family: emptyFamily('semantic-change-term-inference@1'),
    },
    topic_challengers: { models: {}, agreement: null },
    change_points: {
      message_activity: [], descriptive_only: true, inference_status: 'unavailable',
      inference_reason: 'search_aware_no_change_null_not_implemented_until_LAB-04',
      hypothesis_family: emptyFamily('change-point-inference@1'),
    },
    conversation_states: {
      status: 'available', method: 'two_state_diagonal_gaussian_hmm_hard_em_diagnostic',
      inference_mode: 'FULL_SERIES_VITERBI_SMOOTHING', predictive_eligible: false,
      sequence: [{ month: '2025-01', state: 'state_0' }],
      fit_eligibility: {
        scientific_eligibility: { status: 'diagnostic_only', reason: 'LAB-01_recovery_contract_not_evaluated' },
        recovery_eligibility: { status: 'unavailable', required_contract: 'LAB-01', reason: 'LAB-01_recovery_contract_not_evaluated' },
      },
      scientific_state_estimates: { status: 'unavailable', reason: 'LAB-01_recovery_contract_not_evaluated' },
    },
    guardrail: 'Discovery representations only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticStateWorkbench corpusId="corpus-1" />
    </QueryClientProvider>,
  )

  expect(await screen.findAllByText(/descriptive discovery only · family 0 · none · inference unavailable/)).toHaveLength(2)
  expect(screen.getByText('outcome_dependent_term_ranking_requires_registered_evaluation_family_or_selection_aware_null')).toBeVisible()
  expect(screen.getByText('search_aware_no_change_null_not_implemented_until_LAB-04')).toBeVisible()
  expect(screen.getByText('Hard-EM latent-state diagnostic')).toBeVisible()
  expect(screen.getByText(/scientific diagnostic_only · recovery unavailable/)).toBeVisible()
  expect(screen.getByText(/scientific state estimates unavailable: LAB-01_recovery_contract_not_evaluated/)).toBeVisible()
})
