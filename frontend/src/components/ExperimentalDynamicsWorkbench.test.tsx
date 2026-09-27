import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { ExperimentalDynamicsWorkbench } from './ExperimentalDynamicsWorkbench'

afterEach(() => cleanup())

it('renders the registered TE family and retained unavailable members', async () => {
  const payload = {
    semantic_information_dynamics: {
      status: 'available', representation: 'weekly_dominant_tfidf_kmeans_state',
      bias_warning: 'finite_sample_bias_and_discretization_sensitivity', family_size: 2,
      minimum_attainable_p: 1 / 201,
      hypothesis_family: {
        id: 'te-family', family_key: 'semantic-transfer-entropy@1',
        test_universe: [{ id: 'h1', label: 'a → b', metadata: {} }, { id: 'h2', label: 'b → a', metadata: {} }],
        monte_carlo: { execution_draws: 200, minimum_attainable_p: 1 / 201 },
        correction: { method: 'holm', rationale: 'dependent tests' },
      },
      transfer_entropy: [
        { source_id: 'source-a', target_id: 'target-b', status: 'available', complete_transitions: 30, transfer_entropy_bits: 0.12, raw_p: 0.02, adjusted_p: 0.04, correction: 'holm' },
        { source_id: 'target-b', target_id: 'source-a', status: 'unavailable', complete_transitions: 8, reason: 'fewer_than_20_complete_transitions', raw_p: null, adjusted_p: null, correction: 'holm' },
      ],
      partial_information: [],
    },
    linguistic_affect_dynamics: { status: 'available', messages: 0, messages_with_nonzero_signal: 0, interpretation: 'linguistic_affect_signal_not_internal_emotion', monthly_trajectory: [] },
    guardrail: 'Predictive association only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><ExperimentalDynamicsWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText(/family 2 · holm · planned B 200 · p-min 0.00498/)).toBeVisible()
  expect(screen.getByText(/0.120 bits · transitions 30 · raw p 0.020 · holm p 0.040/)).toBeVisible()
  expect(screen.getByText(/fewer_than_20_complete_transitions · transitions 8/)).toBeVisible()
})
