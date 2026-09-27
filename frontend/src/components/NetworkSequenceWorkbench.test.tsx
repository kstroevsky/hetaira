import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { NetworkSequenceWorkbench } from './NetworkSequenceWorkbench'

afterEach(() => cleanup())

it('shows motif null degeneracy instead of hiding it behind the sampler name', async () => {
  const payload = {
    multilayer_communities: {
      layers: {},
      dynamic_interaction: [],
      knowledge_flow: { reason: 'unavailable' },
    },
    hawkes: { status: 'unavailable', reason: 'insufficient_data' },
    network_motifs: {
      status: 'unavailable',
      reason: 'no_meaningful_counterfactual_variability',
      method: 'opportunity-receiver-label-permutation-v1',
      permutations: 0,
      accepted_draws: 0,
      distinct_worlds: 1,
      duplicate_draws: 0,
      motifs: {},
    },
    dialogue_sequences: { frequent_patterns: [], transitions: [] },
    guardrail: 'Associational only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><NetworkSequenceWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText(/unavailable · opportunity-receiver-label-permutation-v1/)).toBeVisible()
  expect(screen.getByText('no_meaningful_counterfactual_variability')).toBeVisible()
  expect(screen.getByText(/valid 0 · distinct 1 · duplicates 0/)).toBeVisible()
})
