import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { techValue } from '../test/tech'
import { RecoveryLabWorkbench } from './RecoveryLabWorkbench'

afterEach(() => cleanup())

function makePreflight(allowed = true) {
  return {
    execution_class: 'SMALL-N RESEARCH', allowed,
    refusal_reason: allowed ? null : 'workload exceeds configured cap',
    snapshot_id: 's1', snapshot_manifest_hash: 'b'.repeat(64),
    estimated_input: {
      units: 288, unit: 'synthetic_work_units', messages: null, snapshot_messages: 0,
      text_codepoints: 0, text_bytes_upper_bound: 0,
      basis: 'synthetic_time_points_times_declared_repetitions',
    },
    estimated_output: {
      rows: 576, rows_per_input_assumption: 2, input_unit: 'synthetic_work_units',
      rows_per_message_assumption: null, bytes: 589824, bytes_per_row_assumption: 1024,
      basis: 'conservative_registry_heuristic',
    },
    peak_memory_strategy: 'Synthetic arrays are bounded by the frozen scenario.',
    configured_resource_caps: { max_input_units: 10000 }, bounded_state: {},
    benchmark_status: 'cap_enforced',
  }
}

it('shows recovery boundaries and keeps held-out execution contract-gated', async () => {
  const template = {
    id: 'hmm-two-state-weak',
    engine: 'hmm',
    scenario_version: 'recovery-scenario@0.2.0',
    conditions: ['weak_effects'],
    dgp_parameters: { time_points: 36 },
    observation_process: { missing_time_points: [] },
    estimator_configuration: { method: 'two_state_diagonal_gaussian_hmm_hard_em_diagnostic' },
    truth: { state_count: 2 },
    repetitions: 8,
    development_seed_schedule: [10, 20],
    held_out_seed_schedule_hash: 'abcdef1234567890',
    held_out_seed_values_exposed: false,
  }
  const report = {
    id: 'report-development', corpus_id: 'c1', snapshot_id: 's1', analysis_run_id: 'r1',
    report_kind: 'simulation_result', report_version: 'recovery-report@0.2.0', engine: 'hmm',
    manifest_role: 'DEVELOPMENT', simulation_run_ids: ['sr1'], source_report_ids: [],
    metrics: { availability_rate: 1, state_recovery_accuracy_mean: 0.81 },
    eligibility_observations: { time_points: 36 }, recovery_tolerances: {},
    sample_eligibility_rules: {}, contract_evaluation: { status: 'unavailable' },
    evidence_status: 'development_measurement_only',
    interpretation_scope: { scientific_fit_gate_updated: false }, content_hash: 'f'.repeat(64),
    scenarios: [], created_at: '2026-09-27T05:00:00Z',
  }
  const contract = {
    ...report,
    id: 'contract-hmm', analysis_run_id: 'contract-run', report_kind: 'recovery_contract',
    report_version: 'recovery-contract@0.2.0', simulation_run_ids: ['sr1'],
    source_report_ids: ['report-development'], metrics: {},
    recovery_tolerances: { availability_rate: { operator: '>=', value: 0 } },
    sample_eligibility_rules: { time_points: { operator: '>=', value: 6 } },
    evidence_status: 'frozen_development_contract',
    interpretation_scope: {
      scientific_fit_gate_updated: false,
      development_grid_coverage: 'partial',
      held_out_manifest: { content_hash: 'abcdef1234567890abcdef1234567890' },
    },
    content_hash: 'e'.repeat(64),
  }
  const heldOutEvaluation = {
    ...report,
    id: 'held-out-evaluation', analysis_run_id: 'held-out-run',
    report_kind: 'held_out_manifest_evaluation', manifest_role: 'HELD_OUT_EVALUATION',
    source_report_ids: [contract.id], evidence_status: 'held_out_manifest_passed',
  }
  const family = {
    id: 'family-1', corpus_id: 'c1', snapshot_id: 's1', population_manifest_id: 'p1',
    source_family_id: null, family_key: 'semantic-change-window-family', family_version: '0.1.0',
    manifest_role: 'CHALLENGE', estimand: 'contextual message-proxy APD change', budget: 4,
    dimensions: { window_policy: ['adjacent', 'quarterly', 'rolling', 'balanced'] },
    members: [
      { member_id: 'adjacent', status: 'bound', specification: { role: 'baseline' } },
      { member_id: 'quarterly', status: 'unavailable', specification: { role: 'sensitivity' } },
    ],
    selection_policy: { best_result_selection: 'forbidden' },
    dependence_policy: { correlated_specifications_are_independent_replications: false },
    negative_control_policy: { same_source_constraints_required: true },
    population_hash: '1'.repeat(64), content_hash: '2'.repeat(64), evaluation: null,
  }
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/api/recovery-lab/templates')) {
      return new Response(JSON.stringify([template]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/recovery-lab/preflights')) {
      return new Response(JSON.stringify({ [template.id]: makePreflight() }), { status: 200 })
    }
    if (url.endsWith('/recovery-lab/reports')) {
      return new Response(JSON.stringify([report, contract]), { status: 200 })
    }
    if (url.endsWith('/specification-families')) {
      return new Response(JSON.stringify([family]), { status: 200 })
    }
    if (url.endsWith('/recovery-lab/runs') && init?.method === 'POST') {
      return new Response(JSON.stringify(report), { status: 201 })
    }
    if (url.endsWith('/recovery-lab/held-out-manifests') && init?.method === 'POST') {
      return new Response(JSON.stringify(heldOutEvaluation), { status: 201 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(
    <QueryClientProvider client={client}>
      <RecoveryLabWorkbench corpusId="c1" />
    </QueryClientProvider>,
  )

  expect(await screen.findByRole('row', { name: /^hmm-two-state-weak Скрытые состояния слабый эффект 288, повторов 8/ })).toBeVisible()
  expect(screen.getByRole('row', { name: 'Скрытые состояния Сценарий есть, не запускался' })).toBeVisible()
  expect(screen.getByText('Хеш контрольного набора: abcdef123456')).toBeVisible()
  expect(screen.getByText(/Допусков: 1. Требований к данным: 1. При разработке пройдены не все сценарии/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Провести контрольный прогон' })).toBeEnabled()
  expect(screen.getByText(/Рабочий порог не менялся/)).toBeVisible()
  fireEvent.click(screen.getByText('Все показатели: 2'))
  expect(screen.getByRole('row', { name: 'state_recovery_accuracy_mean 0,810' })).toBeVisible()
  expect(screen.getByText('Окна для семантического сдвига')).toBeVisible()
  expect(screen.getByText(/Посчитано вариантов: 1 из 2. Недоступно: 1/)).toBeVisible()
  expect(screen.getByText(/Ни один метод пока не прошёл контрольную проверку/)).toBeVisible()
  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('semantic-change-window-family@0.1.0')).toMatch(/выбор лучшего: forbidden/)
  expect(screen.getByText('Валидность: не оценена')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Запустить hmm-two-state-weak' }))
  await waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/corpora/c1/recovery-lab/runs',
      expect.objectContaining({ method: 'POST' }),
    )
  })
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')
  expect(JSON.parse(String(post?.[1]?.body))).toEqual({
    template_id: 'hmm-two-state-weak',
    manifest_role: 'DEVELOPMENT',
  })

  fireEvent.click(screen.getByRole('button', { name: 'Провести контрольный прогон' }))
  await waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/corpora/c1/recovery-lab/held-out-manifests',
      expect.objectContaining({ method: 'POST' }),
    )
  })
  const heldOutPost = fetchMock.mock.calls.find(([input, init]) => (
    String(input).endsWith('/recovery-lab/held-out-manifests') && init?.method === 'POST'
  ))
  expect(JSON.parse(String(heldOutPost?.[1]?.body))).toEqual({
    recovery_contract_report_id: 'contract-hmm',
  })
})

it('disables recovery execution when the server preflight blocks the template', async () => {
  const template = {
    id: 'hmm-two-state-weak', engine: 'hmm', scenario_version: 'recovery-scenario@0.2.0',
    conditions: ['weak_effects'], dgp_parameters: { time_points: 36 }, observation_process: {},
    estimator_configuration: {}, truth: {}, repetitions: 8, development_seed_schedule: [10, 20],
    held_out_seed_schedule_hash: 'abcdef1234567890', held_out_seed_values_exposed: false,
  }
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/recovery-lab/templates')) {
      return new Response(JSON.stringify([template]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/recovery-lab/preflights')) {
      return new Response(JSON.stringify({ [template.id]: makePreflight(false) }), { status: 200 })
    }
    if (url.endsWith('/recovery-lab/reports') || url.endsWith('/specification-families')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(
    <QueryClientProvider client={client}>
      <RecoveryLabWorkbench corpusId="c1" />
    </QueryClientProvider>,
  )

  expect(await screen.findByText('workload exceeds configured cap')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Запустить hmm-two-state-weak' })).toBeDisabled()
  expect(screen.queryByRole('button', { name: 'Провести контрольный прогон' })).not.toBeInTheDocument()
})
