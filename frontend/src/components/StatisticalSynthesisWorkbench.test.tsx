import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { techValue } from '../test/tech'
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

  expect(await screen.findByText(/Сравнить пары со случайностью не удалось/)).toBeVisible()
  expect(
    screen.getByText('Причина: случайные варианты почти не отличаются друг от друга.'),
  ).toBeVisible()
  expect(techValue('Случайная модель')).toBe('opportunity-receiver-label-permutation-v1')
  expect(techValue('Принято перестановок')).toBe('0')
  expect(techValue('Разных')).toBe('1')
  expect(techValue('Повторов')).toBe('0')
  expect(techValue('Отклонено')).toBe('0')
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

  expect(await screen.findByText(/Чаще случайного отвечают в 0 из 1 пар/)).toBeVisible()
  expect(techValue('Проверок в семействе')).toBe('2')
  expect(techValue('Поправка')).toBe('holm')
  expect(techValue('Запланировано перестановок')).toBe('200')
  expect(techValue('Наименьшее возможное p')).toBe('0,00498')
  expect(screen.getByText('0 из 8')).toBeVisible()
  expect(screen.getByText('0,400').closest('tr')).toHaveTextContent('0,200')
  expect(screen.getByText('Реплика — вопрос')).toBeVisible()
  expect(screen.getByText('× 1,22')).toBeVisible()
  expect(techValue('Научная пригодность')).toBe('diagnostic_only')
  expect(techValue('Проверка восстановления')).toBe('unavailable')
  expect(screen.getByText(/Поправка на участника/)).toBeVisible()
  expect(screen.getByText(/Поправка на беседу одна, −0,100/)).toBeVisible()
})
