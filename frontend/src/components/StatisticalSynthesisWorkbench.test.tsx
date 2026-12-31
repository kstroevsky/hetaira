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

it('shows the registered family, exposure, raw p, and Holm-adjusted p', async () => {
  const payload = {
    null_models: {
      status: 'available',
      null: 'opportunity-receiver-label-permutation-v1',
      family_size: 2,
      minimum_attainable_p: 1 / 201,
      accepted_draws: 200,
      distinct_worlds: 7,
      duplicate_draws: 193,
      rejected_proposals: 4,
      hypothesis_family: {
        id: 'family', family_key: 'dyad-receiver-counts@1',
        selection_rule: 'opportunity exposure', statistic: 'reply count', direction: 'greater',
        estimand: 'conditional receiver count', null_sampler_version: 'null-v1', test_universe: [{ id: 'h1', label: 'a → b', metadata: {} }, { id: 'h2', label: 'a → c', metadata: {} }],
        monte_carlo: { decision_level: 0.05, requested_p_resolution: 0.005, family_first_step_threshold: 0.025, target_min_attainable_p: 0.005, requested_draws: 200, execution_draws: 200, draw_cap: 50000, minimum_attainable_p: 1 / 201, proposal_cap: 100000, seed_schedule: [42], precision_status: 'ready' },
        correction: { method: 'holm', rationale: 'dependent tests' },
      },
      tests: [{ source_id: 'source-a', target_id: 'target-b', family_member_id: 'h1', opportunity_exposure: 8, event_count: 0, observed: 0, null_mean: 0.2, null_sd: 0.4, z_score: -0.5, one_sided_p: 0.2, raw_p: 0.2, adjusted_p: 0.4, correction: 'holm', valid_null_draws: 200 }],
    },
    regularized_group_effects_reply_model: {
      status: 'available', method: 'regularized_group_effects_logistic_map', sample_size: 60,
      fixed_effects: { question: { log_odds: 0.2, odds_ratio: 1.221 } },
      participant_group_offsets: { participantA: 0.1 },
      conversation_group_offsets: { conversationA: -0.1 },
      controls: ['message_length', 'question', 'hour', 'participant', 'conversation'],
      fit_eligibility: {
        scientific_eligibility: { status: 'diagnostic_only', reason: 'LAB-01_recovery_contract_not_evaluated' },
        recovery_eligibility: { status: 'unavailable', required_contract: 'LAB-01', reason: 'LAB-01_recovery_contract_not_evaluated' },
      },
    },
    guardrail: 'Associational only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><StatisticalSynthesisWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText(/family 2 · holm · planned B 200 · p-min 0.00498/)).toBeVisible()
  expect(screen.getByText(/n 0 \/ exposure 8 .* raw p 0.200 · holm p 0.400/)).toBeVisible()
  expect(screen.getByText('Regularized group-effects reply MAP')).toBeVisible()
  expect(screen.getByText(/scientific diagnostic_only · recovery unavailable/)).toBeVisible()
  expect(screen.getByText('Participant group offsets')).toBeVisible()
  expect(screen.getByText('Conversation group offsets')).toBeVisible()
})
