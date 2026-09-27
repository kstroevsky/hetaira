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
    excitation_moment_baseline: {
      status: 'unavailable', method: 'exponential_excitation_moment_baseline', reason: 'fewer_than_20_message_events',
      fit_eligibility: {
        scientific_eligibility: { status: 'unavailable', reason: 'fewer_than_20_message_events' },
        recovery_eligibility: { status: 'unavailable', required_contract: 'LAB-01', reason: 'LAB-01_recovery_contract_not_evaluated' },
      },
    },
    network_motifs: {
      status: 'unavailable',
      reason: 'no_meaningful_counterfactual_variability',
      method: 'opportunity-receiver-label-permutation-v1',
      permutations: 0,
      accepted_draws: 0,
      distinct_worlds: 1,
      duplicate_draws: 0,
      family_size: 2,
      minimum_attainable_p: null,
      hypothesis_family: {
        id: 'motif-family', family_key: 'network-motifs@1',
        test_universe: [{ id: 'reciprocal_dyads', label: 'Reciprocal dyads', metadata: {} }, { id: 'transitive_triads', label: 'Transitive triads', metadata: {} }],
        monte_carlo: { execution_draws: 200, minimum_attainable_p: 1 / 201, target_min_attainable_p: 0.005 },
        correction: { method: 'holm', rationale: 'dependent tests' },
      },
      motifs: {
        reciprocal_dyads: { status: 'unavailable', reason: 'no_meaningful_counterfactual_variability', raw_p: null, adjusted_p: null, correction: 'holm' },
        transitive_triads: { status: 'unavailable', reason: 'no_meaningful_counterfactual_variability', raw_p: null, adjusted_p: null, correction: 'holm' },
      },
    },
    dialogue_sequences: {
      frequent_patterns: [], transitions: [], descriptive_only: true,
      inference_status: 'unavailable',
      inference_reason: 'outcome_dependent_pattern_discovery_requires_registered_evaluation_family',
      hypothesis_family: {
        id: 'sequence-family', family_key: 'dialogue-sequence-inference@1', test_universe: [],
        correction: { method: 'none', rationale: 'discovery only', discovery_flag_policy: 'disabled', promotion_flag_policy: 'disabled' },
      },
    },
    guardrail: 'Associational only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><NetworkSequenceWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText(/unavailable · opportunity-receiver-label-permutation-v1/)).toBeVisible()
  expect(screen.getByText(/valid 0 · distinct 1 · duplicates 0/)).toBeVisible()
  expect(screen.getByText(/family 2 · holm · planned B 200 · p-min —/)).toBeVisible()
  expect(screen.getAllByText('no_meaningful_counterfactual_variability')).toHaveLength(3)
  expect(screen.getByText(/descriptive discovery only · family 0 · none · inference unavailable/)).toBeVisible()
  expect(screen.getByText('outcome_dependent_pattern_discovery_requires_registered_evaluation_family')).toBeVisible()
  expect(screen.getByText('Exponential excitation moment baseline')).toBeVisible()
  expect(screen.getByText(/scientific unavailable · recovery unavailable/)).toBeVisible()
})
