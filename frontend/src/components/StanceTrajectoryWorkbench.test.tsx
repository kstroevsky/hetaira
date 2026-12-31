import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'

import { makeValidityReport } from '../test/validity'
import { techValue } from '../test/tech'
import { StanceTrajectoryWorkbench } from './StanceTrajectoryWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const artifact = {
  artifact_id: 'artifact-1',
  content_hash: 'content-hash',
  run: { id: 'run-1', configuration: {} },
  validity_report: makeValidityReport({
    unavailable_reasons: ['identity_clusters_are_not_independently_validated'],
  }),
  analysis_version: 'stance-trajectories@0.4.0',
  corpus_id: 'corpus-1',
  snapshot_id: 'snapshot-1',
  dependencies: {
    foundation_run_id: 'foundation-1',
    semantic_identity_run_id: 'identity-1',
    semantic_identity_state_hash: '1234567890abcdef',
    observation_state_hash: 'observation-hash',
  },
  state_specification: { carry_forward_policy: 'NONE', carry_forward_is_observed: false },
  participants: [
    { id: 'anna', display_name: 'Анна', pseudonym: 'p1' },
    { id: 'boris', display_name: 'Борис', pseudonym: 'p2' },
  ],
  stance_events: [
    { id: 's1', source_message_id: 'message-s1', source_revision_id: 'revision-s1' },
    { id: 's2', source_message_id: 'message-s2', source_revision_id: 'revision-s2' },
  ],
  epistemic_events: [
    {
      id: 'epistemic-1', channel: 'EPISTEMIC', annotation_id: 'a2', holder_id: 'boris',
      occurred_at: '2026-01-01T09:03:00+00:00', source_message_id: 'message-epistemic',
      source_revision_id: 'revision-epistemic', polarity: 'accept', commitment: 0.78,
      certainty: 0.78, evidential_basis: 'reported', attributed_source_id: 'anna',
      resolution_status: 'RESOLVED', review_state: 'PROVISIONAL',
      target: { proposition_id: 'p1', text: 'План готов', comparison_key: 'proposition:p1', comparison_basis: 'EXACT_PROPOSITION_MENTION', identity_reference: null },
      speaker_position_eligible: false,
      speaker_position_ineligibility_reason: 'attributed_view_not_speaker_position',
    },
  ],
  trajectories: [
    {
      channel: 'STANCE', holder_id: 'boris', comparison_key: 'proposition:p1',
      target: { proposition_id: 'p1', text: 'План готов', comparison_key: 'proposition:p1', comparison_basis: 'EXACT_PROPOSITION_MENTION', identity_reference: null },
      observation_ids: ['s1', 's2'], observations: 2,
      transitions: [{
        from_event_id: 's1', to_event_id: 's2', from_state: { position: 'support' },
        to_state: { position: 'oppose' },
        from_uncertainty: {
          validity_state: 'PROVISIONAL', endpoint_state: 'RESOLVED',
          score_semantics: 'rule_evidence_not_probability', calibrated_probability: null,
        },
        to_uncertainty: {
          validity_state: 'DISPUTED', endpoint_state: 'DISPUTED',
          score_semantics: 'human_confirmation_not_probability', calibrated_probability: null,
        },
        observed_endpoint_difference: true, elapsed_seconds: 240,
        gap: { status: 'UNOBSERVED_INTERVAL', start_at: '2026-01-01T09:00:00+00:00', end_at: '2026-01-01T09:04:00+00:00', carry_forward_applied: false },
      }],
      carry_forward_policy: 'NONE',
    },
  ],
  unresolved_observations: [
    {
      id: 'stance-abstain', holder_id: 'boris', resolution_status: 'ABSTAIN', review_state: 'DISPUTED',
      source_message_id: 'message-abstain', source_revision_id: 'revision-abstain',
      source_text: 'Согласен, это важно.',
      alternatives: [{
        target: { proposition_id: 'p1', text: 'План готов', comparison_key: 'proposition:p1', comparison_basis: 'EXACT_PROPOSITION_MENTION', identity_reference: null },
        weight: 0.5, calibrated_probability: null,
      }],
    },
  ],
  agreement_graph: {
    status: 'UNAVAILABLE', reason: 'time_support_policy_not_declared', layer: 'STANCE_POSITION_ONLY',
    time_support_policy: { policy: 'UNDECLARED', max_gap_seconds: null },
    comparison_candidates: [{
      comparison_key: 'proposition:p1',
      target: { proposition_id: 'p1', text: 'План готов', comparison_key: 'proposition:p1', comparison_basis: 'EXACT_PROPOSITION_MENTION', identity_reference: null },
      left_event_id: 's1', right_event_id: 's3', left_holder_id: 'anna', right_holder_id: 'boris',
      left_position: 'support', right_position: 'oppose', gap_seconds: 180,
      time_support_status: 'OUTSIDE_OR_UNDECLARED_TIME_SUPPORT',
      position_support_status: 'SIGNED_COMPARABLE',
    }],
    edges: [],
    missingness: {
      unresolved_or_disputed_stance_observations: 1,
      speaker_position_ineligible_observations: 1,
      observed_target_position_observations: 2,
      observed_unsigned_position_observations: 0,
      eligible_stance_observations: 2,
      shared_target_candidate_pairs: 1,
      signed_shared_target_candidate_pairs: 1,
    },
    interpretation: 'descriptive_agreement_primitives_only', coalition_status: 'GATED', persuasion_status: 'GATED',
  },
  guardrails: [],
}

function renderWorkbench(onOpenEvidence = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    onOpenEvidence,
    ...render(
      <QueryClientProvider client={client}>
        <StanceTrajectoryWorkbench corpusId="corpus-1" onOpenEvidence={onOpenEvidence} />
      </QueryClientProvider>,
    ),
  }
}

test('shows evidence gaps and sends only an explicitly entered time-support specification', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    requests.push({ url, init })
    return new Response(JSON.stringify(artifact), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))

  const { onOpenEvidence } = renderWorkbench()

  expect(await screen.findByText('Согласие пар пока не считается')).toBeVisible()
  expect(screen.getByText('Повторные высказывания об одном: 1')).toBeVisible()
  const change = screen.getByText('За → против').closest('li')!
  expect(change).toHaveTextContent(/через 4 мин/)
  expect(change).toHaveTextContent(
    /Первая позиция: предварительно\. Вторая: оспорено\. Перенос вперёд не применялся/,
  )
  expect(
    screen.getByRole('row', { name: 'План готов Анна: за Борис: против 3 мин правило не задано' }),
  ).toBeVisible()
  expect(screen.getByText('Без знака')).toBeVisible()
  const unclear = screen.getByText('Согласен, это важно.').closest('li')!
  expect(unclear).toHaveTextContent(/0,5 План готов/)
  expect(screen.getByText('передаёт слова: Анна, не своя позиция')).toBeVisible()
  expect(screen.getByText('Коалиции и убеждение не выводятся.')).toBeVisible()
  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Коалиции')).toBe('GATED')
  expect(techValue('Убеждение')).toBe('GATED')
  expect(techValue('Перенос вперёд')).toBe('NONE')
  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Первая реплика' }))
  fireEvent.click(
    within(screen.getByRole('row', { name: /считает верным/ })).getByRole('button', {
      name: 'Открыть реплику',
    }),
  )
  expect(onOpenEvidence).toHaveBeenCalledWith('message-s1')
  expect(onOpenEvidence).toHaveBeenCalledWith('message-epistemic')

  const build = screen.getByRole('button', { name: 'Построить с этим правилом' })
  expect(build).toBeDisabled()
  fireEvent.change(screen.getByLabelText('Наибольший разрыв, секунд'), { target: { value: '900' } })
  fireEvent.click(build)

  await waitFor(() => {
    expect(requests.some(({ url }) => url.endsWith('/stance-trajectory-runs'))).toBe(true)
  })
  const post = requests.find(({ url }) => url.endsWith('/stance-trajectory-runs'))
  expect(post?.init?.method).toBe('POST')
  expect(JSON.parse(String(post?.init?.body))).toEqual({ time_support_seconds: 900 })
})
