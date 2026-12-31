import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { techValue } from '../test/tech'
import { NetworkSequenceWorkbench } from './NetworkSequenceWorkbench'

afterEach(() => cleanup())

it('submits exact snapshot and segmentation selectors for a new sequence analysis', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    requests.push({ url: String(input), init })
    if (init?.method === 'POST') {
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    return new Response('not built', { status: 404 })
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><NetworkSequenceWorkbench corpusId="c1" /></QueryClientProvider>)

  fireEvent.change(await screen.findByLabelText(/^Снимок/), {
    target: { value: 'snapshot-1' },
  })
  fireEvent.change(screen.getByLabelText(/^Сегментация/), {
    target: { value: 'segmentation-1' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Построить сети' }))

  await waitFor(() => {
    const request = requests.find((item) => item.init?.method === 'POST')
    expect(request).toBeDefined()
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      snapshot_id: 'snapshot-1',
      segmentation_run_id: 'segmentation-1',
    })
  })
})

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

  expect(await screen.findByText('Сравнения нет')).toBeVisible()
  expect(
    screen.getByText('Причина: случайные варианты почти не отличаются друг от друга.'),
  ).toBeVisible()
  expect(techValue('Случайная сеть: метод')).toBe('opportunity-receiver-label-permutation-v1')
  expect(techValue('Случайная сеть: принято перестановок')).toBe('0')
  expect(techValue('Случайная сеть: разных')).toBe('1')
  expect(techValue('Случайная сеть: повторов')).toBe('0')
  expect(techValue('Случайная сеть: семейство')).toBe(
    '2 проверок, holm, запланировано 200, наименьшее p —',
  )
  expect(techValue('Последовательности: семейство')).toBe('0 проверок, none')
  expect(techValue('Возбуждение: проверка на синтетике')).toBe('unavailable')
  expect(screen.getByText('Оценки нет')).toBeVisible()
  expect(screen.getByText('Причина: меньше 20 сообщений.')).toBeVisible()
})

it('shows LAB-05 lineage, held-out sequence, and conditional receiver diagnostics', async () => {
  const payload = {
    multilayer_communities: {
      layers: {},
      dynamic_interaction: [],
      community_lineage: {
        status: 'available', scientific_status: 'provisional',
        method: 'hungarian_maximum_overlap_with_explicit_split_merge_diagnostics',
        threshold_calibration: { status: 'unavailable', reason: 'requires_planted_churn_calibration' },
        resolution_sensitivity: { status: 'provisional', reason: 'not_yet_calibrated' },
        interpretation: 'interaction_communities_are_not_position_coalitions',
        events: [{ type: 'persist' }, { type: 'ambiguous_lineage' }],
        transitions: [{
          from_month: '2026-01', to_month: '2026-02', status: 'available',
          diagnostics: { shared_actor_count: 5, variation_of_information: 0.2, hungarian_overlap_fraction_of_shared_actors: 0.8 },
        }],
      },
      knowledge_flow: { status: 'unavailable', reason: 'unavailable' },
    },
    excitation_moment_baseline: {
      status: 'unavailable', method: 'exponential_excitation_moment_baseline', reason: 'fewer_than_20_message_events',
    },
    network_motifs: { status: 'unavailable', permutations: 0, motifs: {} },
    receiver_choice_gof: {
      status: 'available', method: 'opportunity-uniform-receiver-choice-gof-v1',
      family_size: 4, correction_status: 'complete', scientific_status: 'provisional',
      metrics: {
        receiver_hhi: {
          status: 'available', observed: 0.5, null_mean: 0.3, null_sd: 0.1,
          standardized_departure: 2, raw_p: 0.02, adjusted_p: 0.08, correction: 'holm', valid_null_draws: 200,
        },
      },
      temporal_gof: { status: 'unavailable', reason: 'receiver_choice_null_conditions_on_observed_event_times_and_does_not_generate_timing' },
    },
    dialogue_sequences: {
      status: 'available', frequent_patterns: [{ sequence: ['A', 'B'], count: 8, support: 0.75 }], transitions: [], descriptive_only: false,
      inference_status: 'available',
      episode_eligibility: {
        eligible_complete_episode_count: 10, development_episode_count: 8, held_out_episode_count: 2,
        descriptive_fallback_sequence_count: 0, rule: 'structural only',
      },
      primary_null: { method: 'within-episode-act-shuffle-v1', preserves: ['act marginals'], changes: 'order' },
      markov_specification: { method: 'development_fitted_first_order_markov_v1', role: 'challenger_specification_diagnostic', fit_population: 'development' },
      hypothesis_family: {
        id: 'sequence-family', family_key: 'dialogue-sequence-inference@2',
        test_universe: [{ id: 'ab', label: 'A → B', metadata: {} }],
        correction: { method: 'holm', rationale: 'family control' },
      },
      held_out_tests: {
        ab: {
          status: 'available', sequence: ['A', 'B'], eligible_episode_count: 2, support_episode_count: 1,
          support: 0.5, occurrence_count: 1, prefix: ['A'], next_act: 'B', prefix_opportunity_count: 2,
          confidence: 0.5, next_act_opportunity_count: 4, next_act_count: 2, next_act_base_rate: 0.5,
          lift: 1, expected_support_episode_count: 0.4, null_sd: 0.3, standardized_departure: 2,
          one_sided_p: 0.03, raw_p: 0.03, adjusted_p: 0.03, correction: 'holm', valid_null_draws: 200,
        },
      },
      outcome_association: { status: 'unavailable', reason: 'validated_episode_outcomes_not_defined' },
    },
    guardrail: 'Associational only.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><NetworkSequenceWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(
    await screen.findByText('Ни одно отличие от случайного выбора не подтвердилось'),
  ).toBeVisible()
  expect(screen.getByText('Сосредоточенность адресатов')).toBeVisible()
  expect(screen.getByText('0,500 против 0,300')).toBeVisible()
  expect(techValue('Выбор адресата: время')).toMatch(/does_not_generate_timing/)
  expect(screen.getByText('Искали в сессиях: 8. Отложили для проверки: 2.')).toBeVisible()
  expect(techValue('Последовательности: подходящих сессий')).toBe('10')
  // The held-out test: seen in 1 of 2 sessions, p after correction 0.03.
  expect(screen.getByText('чаще случайного')).toBeVisible()
  expect(
    screen
      .getByText('1 из 2')
      .closest('tr')
      ?.textContent,
  ).toBe('A → B1 из 20,5001,0000,400,030')
  expect(screen.getByText('Январь 2026 → Февраль 2026').closest('tr')?.textContent).toBe(
    'Январь 2026 → Февраль 2026580\u00a0%0,200',
  )
  expect(techValue('Преемственность групп')).toMatch(/событий 2, неоднозначных 1/)
})

it('does not show an act transition as absent when only the most frequent ones were returned', async () => {
  const transitions = Array.from({ length: 30 }, (_, i) => ({ from: `A${i}`, to: 'B', count: 30 - i }))
  const payload = {
    multilayer_communities: { layers: {}, dynamic_interaction: [], knowledge_flow: { reason: 'x' } },
    excitation_moment_baseline: { status: 'unavailable' },
    network_motifs: { status: 'unavailable', permutations: 0, motifs: {} },
    dialogue_sequences: { status: 'available', frequent_patterns: [], transitions },
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), { status: 200 })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { container } = render(<QueryClientProvider client={client}><NetworkSequenceWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText('Что обычно идёт за чем')).toBeVisible()
  expect(container.querySelectorAll('.hx-hmat-cell.zero')).toHaveLength(0)
  expect(container.querySelectorAll('.hx-hmat-cell.hatched')).toHaveLength(31 * 31 - 30)
})
