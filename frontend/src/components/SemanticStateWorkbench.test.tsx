import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { techValue } from '../test/tech'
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

  fireEvent.change(await screen.findByLabelText('Снимок'), {
    target: { value: 'snapshot-1' },
  })
  fireEvent.change(screen.getByLabelText('Сегментация'), {
    target: { value: 'segmentation-1' },
  })
  fireEvent.change(await screen.findByLabelText('Представление текста'), {
    target: { value: 'sentence_embedding' },
  })
  fireEvent.change(screen.getByLabelText('Набор признаков'), {
    target: { value: 'feature-set-1' },
  })
  fireEvent.change(screen.getByLabelText('Расчёт признаков'), {
    target: { value: 'feature-run-1' },
  })
  fireEvent.change(screen.getByLabelText('Отчёт проверки: сдвиг слов'), {
    target: { value: 'recovery-report-1' },
  })
  fireEvent.change(screen.getByLabelText('Отчёт проверки: скрытые состояния'), {
    target: { value: 'hmm-recovery-report-1' },
  })
  fireEvent.change(screen.getByLabelText('Скользящее окно, месяцев'), {
    target: { value: '3' },
  })
  fireEvent.change(screen.getByLabelText('Употреблений слова на окно'), {
    target: { value: '8' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Построить модели' }))

  await waitFor(() => {
    const request = requests.find((item) => item.init?.method === 'POST')
    expect(request).toBeDefined()
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      representation: 'sentence_embedding',
      snapshot_id: 'snapshot-1',
      segmentation_run_id: 'segmentation-1',
      feature_set_id: 'feature-set-1',
      feature_run_id: 'feature-run-1',
      semantic_window_recovery_report_id: 'recovery-report-1',
      latent_state_recovery_report_id: 'hmm-recovery-report-1',
      window_sensitivity: {
        rolling_window_months: 3,
        occurrence_balanced_target_occurrences: 8,
      },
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

  expect(await screen.findByText('Темы не посчитаны')).toBeVisible()
  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Представление текста')).toBe('не записано (старая версия расчёта)')
})

it('shows semantic discovery separately from LAB-04 reliability diagnostics', async () => {
  const emptyFamily = (familyKey: string) => ({
    id: `${familyKey}-id`, family_key: familyKey, test_universe: [],
    correction: { method: 'none', rationale: 'discovery only', discovery_flag_policy: 'disabled', promotion_flag_policy: 'disabled' },
  })
  const payload = {
    artifact_id: 'semantic-artifact', content_hash: 'semantic-hash',
    corpus_id: 'corpus-1', snapshot_id: 'snapshot-1',
    resolved_dependencies: { representation: 'tfidf_context', version: 'sklearn-tfidf-v1' },
    semantic_change: {
      status: 'available', representation: 'tfidf_lexical_message_proxy',
      representation_role: 'lexical_message_proxy', terms: [],
      window_policy: {
        policy: 'per_conversation_adjacent_calendar_months',
        version: 'adjacent-calendar-months@0.1.0',
        timezone_policy: 'persisted_message.resolved_timestamp_with_recorded_source_timezone_assumption',
        empty_month_policy: 'retain_explicitly_without_converting_unknown_coverage_to_zero',
      },
      eligibility_policy: {
        status: 'unavailable', required_contract: 'LAB-01',
        reason: 'LAB-01_held_out_semantic_APD_recovery_not_bound',
        thresholds: { minimum_occurrences: null, minimum_distinct_messages: null, minimum_distinct_participants: null },
      },
      occurrence_level_change: {
        status: 'unavailable',
        required_contract: 'pinned_local_encoder_exact_token_offsets_layer_and_pooling_metadata',
        reason: 'token_occurrence_encoder_contract_not_defined',
      },
      boundary_family: {
        schema: 'hetaira.semantic-window-boundary-family.v1',
        version: 'semantic-window-boundary-family@0.1.0',
        content_hash: '0123456789abcdef',
        automatic_fallback: false,
        outcome_dependent_selection: 'forbidden',
        members: {},
      },
      sensitivity_specifications: {
        calendar_quarters: {
          status: 'available', policy: 'calendar_quarters', scientific_status: 'unavailable',
          realized_boundary_manifest_hash: 'abcdef0123456789', window_inventory: [{ month: '2025-Q1' }], comparisons: [],
        },
        rolling_calendar_windows: {
          status: 'unavailable', reason: 'rolling_window_width_not_predeclared',
          policy: 'rolling_calendar_windows', scientific_status: 'unavailable', window_inventory: [], comparisons: [],
        },
      },
      comparisons: [{
        conversation_id: 'conversation-1', status: 'available', reason: null,
        scientific_status: 'unavailable',
        scientific_reason: 'LAB-01_held_out_semantic_APD_recovery_not_bound',
        left: { month: '2025-01', observed_message_count: 3, coverage: { status: 'UNKNOWN' } },
        right: { month: '2025-02', observed_message_count: 4, coverage: { status: 'UNKNOWN' } },
        terms: [{
          term: 'команда', status: 'available', average_pairwise_cosine_distance: 0.24,
          support: {
            left: { occurrences: 3, distinct_messages: 3, distinct_participants: 2 },
            right: { occurrences: 4, distinct_messages: 4, distinct_participants: 2 },
          },
          scientific_eligibility: { status: 'unavailable', required_contract: 'LAB-01' },
        }],
      }],
      descriptive_only: true, inference_status: 'unavailable',
      inference_reason: 'outcome_dependent_term_ranking_requires_registered_evaluation_family_or_selection_aware_null',
      hypothesis_family: emptyFamily('semantic-change-term-inference@2'),
    },
    topic_challengers: {
      models: {}, agreement: null,
      reliability: {
        schema: 'hetaira.topic-reliability-report.v2', status: 'available',
        scientific_status: 'diagnostic_only', scientific_reason: 'LAB-01_recovery_contract_not_evaluated',
        seed_stability: {},
        bootstrap_stability: { status: 'available', resampling_unit: 'conversation', unique_resampling_units: 4, methods: {} },
        topic_count_sensitivity: { status: 'available', baseline_topic_count: 2 },
        preprocessing_sensitivity: { status: 'available' },
        method_disagreement: { status: 'available', methods: ['nmf', 'lda'], adjusted_rand_index: 0.6 },
        coverage: { requested_fits: 16, successful_fits: 15, failed_or_unavailable_fits: 1 },
        failures: [],
      },
    },
    change_points: {
      message_activity: [], descriptive_only: false, inference_status: 'available',
      inference_reason: null,
      calendar_timeline: [
        { month: '2025-01', status: 'observed_nonzero', message_activity: 3 },
        { month: '2025-02', status: 'observed_nonzero', message_activity: 4 },
      ],
      hypothesis_family: {
        id: 'change-point-inference@2-id', family_key: 'change-point-inference@2',
        test_universe: [{ id: 'message_activity', label: 'Monthly message activity', metadata: { series: 'message_activity' } }],
        correction: { method: 'holm', rationale: 'familywise control' },
      },
      search_aware_inference: {
        status: 'available', reason: null, family_size: 1, available_tests: 1,
        unavailable_tests: 0, correction_status: 'complete',
        tests: [{
          member_id: 'message_activity', label: 'Monthly message activity', metadata: { series: 'message_activity' },
          status: 'available', decision: 'no_change', raw_p: 0.42, adjusted_p: 0.42,
          correction: 'holm', decision_level: 0.05,
          observed: { month: '2025-02', score: 0.2, absolute_mean_shift: 1.0, standardized_mean_shift: 0.4 },
          scientific_change_claim: { status: 'unavailable', reason: 'LAB-01_recovery_and_effect_threshold_contract_not_evaluated' },
        }],
      },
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
      reliability: {
        schema: 'hetaira.latent-state-reliability.v1', status: 'available', reason: null,
        scientific_status: 'diagnostic_only',
        scientific_state_estimates: { status: 'unavailable', reason: 'LAB-01_recovery_contract_not_evaluated' },
        held_out_policy: {
          status: 'available', reason: null, training_fraction: 0.75,
          minimum_training_time_points: 6, minimum_held_out_time_points: 2,
          future_rows_allowed_in_fit: false,
        },
        models: {
          '1': {
            status: 'available', state_count: 1, role: 'no_latent_structure_baseline', initializations: [],
            held_out_likelihood: { status: 'available', fit_scope: 'chronological_training_prefix', mean_log_likelihood_per_time_point: -2.1 },
            information_criteria: { status: 'diagnostic_hard_em_likelihood_approximation', parameter_count: 10, aic: 40, bic: 45 },
          },
          '2': {
            status: 'available', state_count: 2, role: 'latent_state_challenger', initializations: [],
            held_out_likelihood: { status: 'available', fit_scope: 'chronological_training_prefix', mean_log_likelihood_per_time_point: -1.8 },
            information_criteria: { status: 'diagnostic_hard_em_likelihood_approximation', parameter_count: 22, aic: 38, bic: 50 },
            bootstrap_stability: { status: 'available', successful_draws: 3, requested_draws: 3, mean_aligned_assignment_agreement: 0.82 },
          },
          '3': {
            status: 'available', state_count: 3, role: 'latent_state_challenger', initializations: [],
            held_out_likelihood: { status: 'available', fit_scope: 'chronological_training_prefix', mean_log_likelihood_per_time_point: -1.9 },
            information_criteria: { status: 'diagnostic_hard_em_likelihood_approximation', parameter_count: 36, aic: 44, bic: 60 },
            bootstrap_stability: { status: 'available', successful_draws: 3, requested_draws: 3, mean_aligned_assignment_agreement: 0.71 },
          },
        },
      },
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

  expect(await screen.findByText('Переломов не нашли')).toBeVisible()
  expect(screen.getByText(/Доступно проверок: 1 из 1/)).toBeVisible()
  expect(screen.getByRole('row', { name: 'Число реплик перелома нет 0,420' })).toBeVisible()
  expect(screen.getByText(/Даже найденный перелом пока не научный вывод/)).toBeVisible()

  expect(screen.getByText('янв. → февр.')).toBeVisible()
  expect(screen.getByText('сильнее всего «команда», 0,240')).toBeVisible()
  expect(screen.getByText(/Отчёт проверки на синтетике к этому расчёту не привязан/)).toBeVisible()

  expect(screen.getByRole('row', { name: 'Январь 2025 № 1' })).toBeVisible()
  expect(screen.getByText(/диагностика, а не вывод: метод не проверен на синтетике/)).toBeVisible()
  fireEvent.click(screen.getByText('Сколько состояний лучше подходит'))
  expect(screen.getByRole('row', { name: '2 −1,800 50,0 0,820' })).toBeVisible()
  expect(screen.getByRole('row', { name: '1 −2,100 45,0 —' })).toBeVisible()

  expect(
    screen.getByRole('row', { name: 'Календарные кварталы посчитано 1 ничего: 0 сравнений' }),
  ).toBeVisible()
  expect(
    screen.getByRole('row', { name: 'Скользящее окно недоступно 0 Задать ширину заранее' }),
  ).toBeVisible()
  expect(screen.getByText('Подгонок сошлось: 15 из 16.')).toBeVisible()

  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Темы: научный статус')).toBe(
    'diagnostic_only, LAB-01_recovery_contract_not_evaluated',
  )
  expect(techValue('Сдвиг слов: окна')).toBe('adjacent-calendar-months@0.1.0')
  expect(techValue('Сдвиг слов: семейство окон')).toBe(
    'semantic-window-boundary-family@0.1.0, 0123456789ab, автоматическая замена запрещена',
  )
  expect(techValue('Сдвиг слов: по употреблениям')).toBe(
    'unavailable, token_occurrence_encoder_contract_not_defined',
  )
  expect(techValue('Сдвиг слов: пригодность')).toBe('unavailable, требуется LAB-01')
  expect(techValue('Сдвиг слов: вывод')).toMatch(/^unavailable, outcome_dependent_term_ranking/)
  expect(techValue('Переломы: семейство')).toBe('1 проверок, holm, complete')
  expect(techValue('Скрытые состояния')).toMatch(/будущие месяцы в подгонке запрещены/)
  expect(techValue('Скрытые состояния: пригодность')).toBe(
    'научная diagnostic_only, проверка на синтетике unavailable',
  )
})
