import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { ConversationGraphWorkbench } from './ConversationGraphWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('keeps deterministic reply features inspectable and unavailable dependencies explicit', async () => {
  const graph = {
    run: {
      id: 'run-1', snapshot_id: 'snapshot-1', run_type: 'conversation-graph',
      status: 'completed', progress: 1,
      configuration: { analysis_version: 'conversation-graph-rules-ru@0.7.0' },
      started_at: null, completed_at: null, error: null,
      tasks: [
        { id: 'task-1', task_key: 'encoder_challenger', status: 'disabled', progress: 1, checkpoint: {}, error: null },
      ],
    },
    validity_report: {},
    messages: [
      { id: 'm1', conversation_id: 'c1', external_id: '1', revision_id: 'r1', sender_id: 'p1', sender_name: 'Анна', sent_at: '2025-01-01T09:00:00Z', text: 'Вопрос?', text_hash: 'a'.repeat(64) },
      { id: 'm2', conversation_id: 'c1', external_id: '2', revision_id: 'r2', sender_id: 'p2', sender_name: 'Борис', sent_at: '2025-01-01T09:02:00Z', text: 'Да, ответ.', text_hash: 'b'.repeat(64) },
    ],
    explicit_replies: [],
    response_candidates: [
      {
        id: 'edge-1', annotation_id: 'annotation-1', source_message_id: 'm2', target_message_id: 'm1',
        source_revision_id: 'r2', target_revision_id: 'r1', method: 'lexical-cosine-ru@0.1.0',
        rank: 1, raw_score: 0.42, score_semantics: 'uncalibrated_similarity',
        proposal_eligible: true, eligibility_reasons: ['rank_1'], status: 'provisional', review: null,
        measurement_uncertainty: {
          schema_version: 'measurement-uncertainty-input@0.1.0', source: {}, review: null,
          validity_state: 'PROVISIONAL', score_semantics: 'uncalibrated_similarity', raw_score: 0.42,
          calibrated_probability: null, calibration_identity: null, alternatives: [{}],
          endpoint_state: 'NO_LINK_ALLOWED', dependencies: [], sampling_contract: null,
        },
        probability_status: { status: 'unavailable' },
        sampling_eligibility: { status: 'unavailable' },
        candidate_features: {
          schema: 'hetaira.reply-candidate-features.v1',
          policy_version: 'reply-candidate-features@0.1.0',
          candidate_policy_version: 'strict-prior-reply-candidates@0.2.0',
          role: 'challenger_features_only', ranking_effect: 'none',
          historical_cutoff: 'strictly_before_source_timestamp',
          features: {
            time_gap: {
              value: { seconds: 120, hours: 1 / 30 },
              availability: { status: 'AVAILABLE', reason: null },
              provenance: { producer: 'resolved_timestamp_difference@1' },
            },
            topic_context_similarity: {
              value: null,
              availability: {
                status: 'UNAVAILABLE',
                reason: 'pinned_per_message_topic_feature_contract_not_defined',
              },
              provenance: { producer: 'topic-context-similarity' },
            },
          },
        },
      },
    ],
    discourse_relations: [],
    page: { offset: 0, limit: 250 },
    guardrail: 'Provisional only.',
  }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const payload = url.includes('/annotation-sets') ? [] : graph
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ConversationGraphWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  const summary = await screen.findByText(
    'Challenger features · reply-candidate-features@0.1.0 · ranking effect none',
  )
  fireEvent.click(summary)
  expect(screen.getByText('time_gap')).toBeVisible()
  expect(screen.getByText('topic_context_similarity')).toBeVisible()
  expect(screen.getByText('pinned_per_message_topic_feature_contract_not_defined')).toBeVisible()
  expect(screen.getByText(/uncertainty PROVISIONAL · endpoint NO_LINK_ALLOWED/)).toBeVisible()
})
