import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'

import type { KnowledgeFlowArtifact } from '../api/types'
import { makeValidityReport } from '../test/validity'
import { KnowledgeFlowWorkbench } from './KnowledgeFlowWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const identity = {
  scope: 'PROPOSITION',
  identity_level: 'EXACT_IDENTITY',
  cluster_id: 'cluster-1234567890',
  cluster_key: 'key-1234567890abcdef',
  cluster_version: 2,
}

const artifact: KnowledgeFlowArtifact = {
  schema: 'hetaira.knowledge-flow.v1',
  analysis_version: 'knowledge-flow@0.2.0',
  run: {
    id: 'knowledge-run',
    snapshot_id: 'snapshot-1',
    run_type: 'knowledge-flow',
    status: 'completed',
    progress: 1,
    configuration: {},
    started_at: '2026-01-01T10:00:00+00:00',
    completed_at: '2026-01-01T10:01:00+00:00',
    error: null,
  },
  validity_report: makeValidityReport({
    unavailable_reasons: [
      'knowledge_flow_is_provisional_until_independent_event_and_exposure_evaluation',
    ],
  }),
  dependencies: {
    segmentation_run_id: 'segmentation-1',
    segmentation_fingerprint: 'segmentation-hash-1234567890',
    semantic_identity_run_id: 'identity-1',
    semantic_identity_state_hash: 'identity-hash-1234567890',
    opportunity_set_id: 'opportunity-1',
    opportunity_set_hash: 'opportunity-hash-1234567890',
    outcome_run_id: 'outcome-1',
  },
  event_types: [
    'INTRODUCED',
    'EXPOSED',
    'ACKNOWLEDGED',
    'REUSED',
    'ENDORSED',
    'TRANSMITTED',
    'INCORPORATED_INTO_DECISION',
  ],
  exposure_levels: ['OBSERVED', 'LIKELY', 'POTENTIAL', 'UNKNOWN'],
  events: [],
  exposure_evidence: [],
  traces: [
    {
      identity_reference: identity,
      events: [
        {
          id: 'event-1',
          event_type: 'INTRODUCED',
          subject_scope: 'PROPOSITION_MENTION',
          subject_id: 'proposition-1',
          identity_reference: identity,
          actor_id: 'anna',
          source_participant_id: null,
          recipient_id: null,
          source_message_id: 'message-1',
          source_revision_id: 'revision-1',
          source_start_codepoint: 0,
          source_end_codepoint: 20,
          decision_outcome_object_id: null,
          event_at: '2026-01-01T09:00:00+00:00',
          observed_at: '2026-01-01T10:00:00+00:00',
          exposure_level: 'UNKNOWN',
          exposure_basis: { kind: 'FIRST_OBSERVED_IN_SELECTED_WINDOW' },
          uncertainty: { global_intellectual_origin: 'NOT_ESTABLISHED' },
          producer: 'knowledge-flow@0.2.0',
          review: { state: 'PROVISIONAL' },
          evidence: [],
          alternatives: [
            { kind: 'INDEPENDENT_REINVENTION', status: 'POSSIBLE' },
            { kind: 'UNOBSERVED_EXTERNAL_SOURCE', status: 'POSSIBLE' },
          ],
        },
        {
          id: 'event-2',
          event_type: 'REUSED',
          subject_scope: 'PROPOSITION_MENTION',
          subject_id: 'proposition-2',
          identity_reference: identity,
          actor_id: 'boris',
          source_participant_id: null,
          recipient_id: null,
          source_message_id: 'message-2',
          source_revision_id: 'revision-2',
          source_start_codepoint: 0,
          source_end_codepoint: 20,
          decision_outcome_object_id: null,
          event_at: '2026-01-01T09:03:00+00:00',
          observed_at: '2026-01-01T10:00:00+00:00',
          exposure_level: 'UNKNOWN',
          exposure_basis: { kind: 'UNKNOWN_PRIOR_EXPOSURE' },
          uncertainty: { source_attribution: 'UNKNOWN' },
          producer: 'knowledge-flow@0.2.0',
          review: { state: 'PROVISIONAL' },
          evidence: [],
          alternatives: [{ kind: 'POSSIBLE_PRIOR_SOURCE' }],
        },
      ],
      opportunities_and_exposure: [
        {
          identity_reference: identity,
          subject_id: 'proposition-1',
          source_message_id: 'message-1',
          participant_id: 'boris',
          exposure_level: 'OBSERVED',
          concept_exposure_level: 'UNKNOWN',
          basis: 'SOURCE_NATIVE_MESSAGE_INTERACTION_ONLY',
          concept_read_status: 'UNKNOWN',
          creates_exposed_event: false,
          read_receipt_claim: false,
          endorsement_claim: false,
          reply_message_id: 'message-reply',
        },
        {
          identity_reference: identity,
          subject_id: 'proposition-1',
          source_message_id: 'message-1',
          participant_id: 'carla',
          exposure_level: 'LIKELY',
          concept_exposure_level: 'LIKELY',
          basis: 'ACTIVE_EPISODE_PARTICIPATION_BRACKETS_SOURCE',
          concept_read_status: 'UNKNOWN',
          creates_exposed_event: false,
          read_receipt_claim: false,
          endorsement_claim: false,
        },
      ],
      gaps: [
        'concept_specific_observed_exposure_unavailable',
        'prior_exposure_unknown_for_reuse',
        'source_attribution_unknown_for_reuse',
      ],
      alternatives: [
        { kind: 'INDEPENDENT_REINVENTION', status: 'POSSIBLE' },
        { kind: 'UNOBSERVED_EXTERNAL_SOURCE', status: 'POSSIBLE' },
      ],
    },
  ],
  uptake_summaries: [
    {
      identity_reference: identity,
      introduced_event_id: 'event-1',
      population_definition: 'actor×concept pairs with declared exposure provenance',
      observation_horizon: {
        start_at: '2026-01-01T09:00:00+00:00',
        window_start_at: '2026-01-01T08:00:00+00:00',
        window_end_at: '2026-01-01T18:00:00+00:00',
        censor_at: '2026-01-01T18:00:00+00:00',
        observation_window_id: 'window-1',
        basis: 'PINNED_OPPORTUNITY_OBSERVATION_PROFILE',
      },
      prior_uptake_exclusion: 'exclude actors with observed prior uptake',
      prior_uptake_excluded_actor_count: 0,
      introducing_actor_excluded: true,
      censoring: {
        policy: 'pinned ObservationWindow.censor_at',
        unknown_prior_history_retained: true,
        post_censor_reuse_excluded: 0,
      },
      uptake_event: 'REUSED',
      strata: [
        {
          exposure_level: 'OBSERVED', denominator: 0, first_uptake: 0, repeat_uptake: 0,
          first_uptake_rate: null,
          rate_semantics: 'DESCRIPTIVE_OBSERVED_REUSE_RATE_NOT_INFLUENCE_PROBABILITY',
        },
        {
          exposure_level: 'LIKELY', denominator: 1, first_uptake: 0, repeat_uptake: 0,
          first_uptake_rate: 0,
          rate_semantics: 'DESCRIPTIVE_OBSERVED_REUSE_RATE_NOT_INFLUENCE_PROBABILITY',
        },
        {
          exposure_level: 'POTENTIAL', denominator: 1, first_uptake: 0, repeat_uptake: 0,
          first_uptake_rate: 0,
          rate_semantics: 'DESCRIPTIVE_OBSERVED_REUSE_RATE_NOT_INFLUENCE_PROBABILITY',
        },
        {
          exposure_level: 'UNKNOWN', denominator: 1, first_uptake: 1, repeat_uptake: 1,
          first_uptake_rate: 1,
          rate_semantics: 'DESCRIPTIVE_OBSERVED_REUSE_RATE_NOT_INFLUENCE_PROBABILITY',
        },
      ],
    },
  ],
  guardrails: [
    'knowledge events are independently evidenced and never imply funnel stages',
    'a source-native reply proves message interaction, not concept read or understanding',
  ],
}

function renderWorkbench(onOpenEvidence = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    onOpenEvidence,
    ...render(
      <QueryClientProvider client={client}>
        <KnowledgeFlowWorkbench corpusId="corpus-1" onOpenEvidence={onOpenEvidence} />
      </QueryClientProvider>,
    ),
  }
}

test('shows interaction evidence, evidence limits, alternatives and separated uptake strata', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(artifact), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })))

  const { onOpenEvidence } = renderWorkbench()

  expect(await screen.findByText(/OBSERVED message interaction · concept exposure UNKNOWN/i)).toBeVisible()
  expect(screen.getByText(/LIKELY concept-exposure proxy/i)).toBeVisible()
  expect(screen.getByText(/prior_exposure_unknown_for_reuse.*source_attribution_unknown_for_reuse/i)).toBeVisible()
  expect(screen.getByText(/INDEPENDENT_REINVENTION.*UNOBSERVED_EXTERNAL_SOURCE/i)).toBeVisible()
  expect(screen.getByText(/actor×concept pairs with declared exposure provenance/i)).toBeVisible()
  expect(screen.getByText(/descriptive observed reuse rate · not an influence probability/i)).toBeVisible()
  expect(screen.getByText(/validity: provisional/i)).toBeVisible()
  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()
  fireEvent.click(screen.getAllByRole('button', { name: /Открыть source evidence: message-1/i })[0])
  expect(onOpenEvidence).toHaveBeenCalledWith('message-1')
})

test('creates a knowledge-flow run when the current snapshot has none', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    requests.push({ url, init })
    if (init?.method === 'POST') {
      return new Response(JSON.stringify(artifact), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      })
    }
    return new Response(JSON.stringify({ detail: 'knowledge-flow run not found' }), {
      status: 404,
      headers: { 'Content-Type': 'application/json' },
    })
  }))

  renderWorkbench()
  fireEvent.click(await screen.findByRole('button', { name: /Построить knowledge-flow run/i }))

  await waitFor(() => {
    expect(requests.some(({ url, init }) => (
      url.endsWith('/knowledge-flow-runs') && init?.method === 'POST'
    ))).toBe(true)
  })
  expect(await screen.findByText(/OBSERVED message interaction/i)).toBeVisible()
})
