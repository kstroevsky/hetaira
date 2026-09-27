import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { StatisticalSynthesisWorkbench } from './StatisticalSynthesisWorkbench'

afterEach(() => cleanup())

it('shows constrained-null diagnostics and the unavailable reason', async () => {
  const payload = {
    null_models: {
      status: 'unavailable',
      null: 'opportunity-receiver-label-permutation-v1',
      reason: 'no_meaningful_counterfactual_variability',
      accepted_draws: 0,
      distinct_worlds: 1,
      duplicate_draws: 0,
      rejected_proposals: 0,
      tests: [],
    },
    hierarchical_reply_model: { status: 'unavailable', reason: 'insufficient_data' },
    guardrail: 'Associational only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><StatisticalSynthesisWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText(/unavailable · opportunity-receiver-label-permutation-v1/)).toBeVisible()
  expect(screen.getByText('no_meaningful_counterfactual_variability')).toBeVisible()
  expect(screen.getByText(/valid 0 · distinct 1 · duplicates 0 · rejected 0/)).toBeVisible()
})
