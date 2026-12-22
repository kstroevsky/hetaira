import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { techValue } from '../test/tech'
import { InteractionDynamicsWorkbench } from './InteractionDynamicsWorkbench'

afterEach(() => cleanup())

it('renders coordination, censoring, relational-event gates, and full diagnostics', async () => {
  const payload = {
    run: { id: 'run', snapshot_id: 'snapshot', status: 'completed', progress: 1, configuration: { analysis_version: 'interaction-dynamics@0.11.0' } },
    measurements: {
      'retrospective-whole-snapshot-coordination@0.1.0': {
        estimate: [{ initiator_id: 'participant-a', responder_id: 'participant-b', events: 1, raw_reply_similarity: 0.7, whole_snapshot_baseline_similarity: 0.6, accommodation_delta: 0.1, lower: null, upper: null, interval_status: 'unavailable', interval_reason: 'legacy_retrospective_artifact_no_inferential_interval' }],
        sample_size: 1, denominator: 1, uncertainty: { status: 'unavailable', method: null, reason: 'legacy_retrospective_artifact_no_inferential_interval' }, missingness: {}, controls: ['snapshot baseline'],
        retrospective: true, uses_future_data_relative_to_event: true, baseline_scope: 'all_snapshot_messages_by_responder_across_conversations', baseline_includes_evaluated_reply: true, baseline_may_include_post_event_messages: true,
      },
      'directional-coordination@0.3.0': {
        estimate: [{ initiator_id: 'participant-a', responder_id: 'participant-b', events: 1, raw_reply_similarity: 0.7, pre_event_baseline_similarity: 0.5, accommodation_delta: 0.2, matched_adjusted_delta: 0.1, matched_events: 1, matching_coverage: 1, matched_control_status: 'available', matched_control_unavailable_reasons: {}, episode_cluster_count: 1, conversation_cluster_count: 1, lower: null, upper: null, interval_status: 'unavailable', interval_reason: 'fewer_than_2_episode_clusters', interval_method: 'episode_cluster_bootstrap_percentile' }],
        sample_size: 1, denominator: 1, uncertainty: { status: 'unavailable', method: 'episode_cluster_bootstrap_percentile' }, missingness: {}, controls: ['baseline'],
        matching: { matched_events: 1, eligible_events: 1, coverage: 1, time_policy: 'nearest', reply_policy: 'exclude replies', dialogue_act_dependency: {}, topic_dependency: {}, unavailable_control_reasons: {} },
        cluster_design: {}, sensitivity: {}, configuration: {},
      },
      'response-survival@0.6.0': {
        estimate: { median_minutes: null, median_status: 'unavailable', median_reason: 'survival_did_not_reach_half', survival_curve: [{ minutes: 12, survival: 0.5, variance: 0.04, lower: 0.2, upper: 0.8, interval_status: 'available', interval_reason: null, at_risk: 4, events: 2, replies: 2, censored: 1 }] },
        estimand: 'time_to_first_source_native_interpersonal_reply', opportunity_set_id: 'opp',
        sample_size: 4, numerator: 2, denominator: 4,
        uncertainty: { status: 'available', method: 'greenwood_log_log_pointwise', confidence_level: 0.95 },
        missingness: {}, controls: ['right_censor_at_pinned_observation_window'], censoring: {}, population_policy: {},
        sensitivity: {
          clustered_episode_or_conversation_bootstrap: {
            status: 'unavailable', reason: 'fewer_than_2_episode_clusters', method: 'episode_cluster_bootstrap_percentile', confidence_level: 0.95,
            cluster_design: { segmentation_run_id: 'seg', segmentation_fingerprint: 'seg-hash', unit: 'frozen_segmentation_episode_within_conversation', conversation_count: 1, episode_cluster_count: 1, clustered_sample_size: 4, bootstrap_repetitions: 1000, seed: 73129, resampling_policy: 'sample_episode_clusters_with_replacement_within_conversation' },
            missingness: { eligible_observations_without_episode_membership: 0 }, interpretation: 'dependence_sensitivity_separate_from_primary_greenwood_log_log_intervals', survival_curve: [],
            median: { status: 'unavailable', reason: 'fewer_than_2_episode_clusters', lower_minutes: null, upper_minutes: null },
          },
        },
        populations: {
          all_messages: { status: 'available', selected_count: 5, population_count: 4, exclusion_count: 1, denominator: 4, numerator: 2, missingness: {}, estimate: {}, uncertainty: {} },
          questions: { status: 'available', selected_count: 2, population_count: 2, exclusion_count: 0, denominator: 2, numerator: 1, missingness: {}, estimate: {}, uncertainty: {} },
          directly_addressed: { status: 'unavailable', reason: 'direct_addressee_annotation_dependency_not_available', denominator: null, numerator: null, missingness: {}, estimate: null, uncertainty: {} },
          proposals: { status: 'unavailable', reason: 'pinned_proposal_annotation_run_not_found', denominator: null, numerator: null, missingness: {}, estimate: null, uncertainty: {} },
        },
      },
      'relational-event-choice@0.3.0': {
        status: 'unavailable', method: 'sender_conditioned_relational_event_receiver_choice_regularized_fit',
        estimate: {}, sample_size: 2, denominator: 4,
        uncertainty: { method: 'not_estimated', reason: 'fewer_than_10_informative_risk_sets' },
        missingness: { uninformative: 2 }, controls: ['risk_set'], causal_status: 'associational', opportunity: {},
        fit_eligibility: {
          scientific_eligibility: { status: 'unavailable', reason: 'fewer_than_10_informative_risk_sets' },
          recovery_eligibility: { status: 'unavailable', required_contract: 'LAB-01', reason: 'LAB-01_recovery_contract_not_evaluated' },
        },
        measurement_sensitivity: {
          status: 'unavailable', reason: 'explicit_native_receiver_choice_baseline_unavailable',
          results: [
            { specification_id: 'explicit_native_only', status: 'unavailable', metrics: {}, reason: 'fewer_than_10_informative_risk_sets' },
            { specification_id: 'reviewed_edges', status: 'unavailable', metrics: {}, reason: 'endpoint_specific_review_contract_not_available' },
            { specification_id: 'alternative_ranking_threshold', status: 'unavailable', metrics: {}, reason: 'fewer_than_10_informative_risk_sets' },
            { specification_id: 'disputed_endpoint_sensitivity', status: 'unavailable', metrics: {}, reason: 'endpoint_specific_disputed_alternatives_not_available' },
          ],
          materiality_thresholds: null,
          interpretation: 'sensitivity_across_alternatives_not_posterior', pooling_policy: 'none',
        },
      },
    },
    validity_reports: {
      'response-survival@0.6.0': {
        scientific_validity: 'provisional',
        unavailable_reasons: [],
      },
    },
    guardrail: 'No causal claim.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><InteractionDynamicsWorkbench corpusId="c1" /></QueryClientProvider>)

  expect(await screen.findByText(/Почти все ответы приходят за 12 мин: 2 из 2/)).toBeVisible()
  expect(screen.getByRole('img', { name: /Без ответа: 2$/ })).toBeVisible()
  expect(screen.getByText(/назвать нельзя: ответов меньше половины/)).toBeVisible()
  expect(screen.getByRole('row', { name: 'Все 2 4 из 5' })).toBeVisible()
  expect(screen.getByRole('row', { name: 'Прямо адресованные — нет разметки' })).toBeVisible()
  expect(screen.getByText(/Интервала нет ни у одной пары/)).toBeVisible()
  fireEvent.click(screen.getByText('Пары без интервала: 1'))
  expect(screen.getByText('+0,200')).toBeVisible()
  expect(screen.getByText(/нашлось 1 из 1 \(100 %\)/)).toBeVisible()
  expect(screen.getByText(/Причина: меньше 10 ситуаций с выбором/)).toBeVisible()
  fireEvent.click(screen.getByText('То же кривой, с интервалом неопределённости'))
  expect(screen.getByText(/зависимость ответов внутри сессии нельзя: меньше двух сессий/)).toBeVisible()
  fireEvent.click(screen.getByText('Меняется ли ответ, если считать связи иначе'))
  expect(
    screen.getByRole('row', {
      name: 'Только связи, проверенные человеком недоступно человек ещё не проверял связи',
    }),
  ).toBeVisible()
  expect(screen.getByText(/считается существенной, заранее не объявили/)).toBeVisible()

  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Ожидание: интервалы')).toBe('greenwood_log_log_pointwise')
  expect(techValue('Ожидание: медиана')).toBe('survival_did_not_reach_half')
  expect(techValue('Ожидание: сессии как единицы')).toBe(
    'unavailable, fewer_than_2_episode_clusters, сессий 1, повторов 1000',
  )
  expect(techValue('Язык: старый расчёт по всему снимку')).toMatch(/сохранён отдельно/)
  expect(techValue('Выбор адресата: пригодность')).toBe(
    'научная unavailable, проверка на синтетике unavailable',
  )
  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  fireEvent.click(screen.getByText('Полный технический результат'))
  expect(screen.getByText(/"interaction-dynamics@0.11.0"/)).toBeVisible()
})

it('keeps stored response-survival v5 results readable', async () => {
  const payload = {
    run: { id: 'legacy-run', snapshot_id: 'snapshot', status: 'completed', progress: 1, configuration: { analysis_version: 'interaction-dynamics@0.10.0' } },
    measurements: {
      'directional-coordination@0.3.0': {
        estimate: [], sample_size: 0, denominator: 0, uncertainty: {}, missingness: {}, controls: [],
        matching: { matched_events: 0, eligible_events: 0, coverage: 0, time_policy: '', reply_policy: '', dialogue_act_dependency: {}, topic_dependency: {}, unavailable_control_reasons: {} },
        cluster_design: {}, sensitivity: {}, configuration: {},
      },
      'response-survival@0.5.0': {
        estimate: { median_minutes: 4, median_status: 'available', median_reason: null, survival_curve: [{ minutes: 4, survival: 0.5, variance: 0.02, lower: 0.2, upper: 0.8, interval_status: 'available', interval_reason: null, at_risk: 2, events: 1, replies: 1, censored: 0 }] },
        estimand: 'time_to_first_source_native_interpersonal_reply', opportunity_set_id: 'opp',
        sample_size: 2, numerator: 1, denominator: 2, uncertainty: { status: 'available' }, missingness: {}, controls: [], censoring: {}, population_policy: {}, sensitivity: {},
        populations: {},
      },
      'relational-event-choice@0.3.0': {
        status: 'unavailable', method: 'receiver-choice', estimate: {}, sample_size: 0, denominator: 0,
        uncertainty: { reason: 'insufficient_data' }, missingness: {}, controls: [], causal_status: 'associational', opportunity: {},
        fit_eligibility: { scientific_eligibility: { status: 'unavailable' }, recovery_eligibility: { status: 'unavailable' } },
      },
    },
    validity_reports: {},
    guardrail: 'No causal claim.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(payload), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><InteractionDynamicsWorkbench corpusId="legacy" /></QueryClientProvider>)

  expect(await screen.findByText(/Почти все ответы приходят за 4 мин: 1 из 1/)).toBeVisible()
  expect(screen.getByText(/не позже чем через 4 мин/)).toBeVisible()
  expect(screen.getByRole('row', { name: 'Все 1 2' })).toBeVisible()
  expect(screen.getByText('Сдвиг языка не посчитан')).toBeVisible()
  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Ожидание: сессии как единицы')).toBe('—')
})
