import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'

import { makeValidityReport } from '../test/validity'
import { OutcomeWorkbench } from './OutcomeWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const artifact = {
  schema: 'hetaira.outcome-events.v1',
  analysis_version: 'outcome-events@0.2.0',
  run: { id: 'outcome-run', snapshot_id: 'snapshot-1', run_type: 'outcome-events', status: 'completed', progress: 1, configuration: {} },
  validity_report: makeValidityReport({
    unavailable_reasons: ['outcome_endpoints_and_state_judgments_are_not_independently_validated'],
  }),
  dependencies: {
    segmentation_run_id: 'segmentation-1234',
    segmentation_fingerprint: 'segmentation-hash',
    foundation_run_id: 'foundation-1',
    semantic_identity_run_id: 'identity-1',
    semantic_identity_state_hash: '1234567890abcdef',
  },
  outcome_vocabulary: {
    QUESTION: ['open', 'answered', 'partially_answered', 'abandoned'],
    PROPOSAL: ['proposed', 'discussed', 'accepted', 'rejected', 'superseded'],
    DECISION: ['reached', 'reversed'],
    COMMITMENT: ['made', 'completed', 'failed', 'unknown'],
    DISAGREEMENT: ['unresolved', 'repaired', 'converged'],
  },
  participants: [{ id: 'anna', display_name: 'Анна', pseudonym: 'p1' }],
  objects: [
    {
      id: 'proposal-1',
      object_type: 'PROPOSAL',
      episode_id: 'episode-1',
      segmentation_run_id: 'segmentation-1234',
      source: {
        message_id: 'message-1', revision_id: 'revision-1', annotation_id: 'annotation-1',
        start_codepoint: 0, end_codepoint: 24, exact_text: 'Нужно три проверки сегодня.',
        exact_text_hash: 'abcdef1234567890',
      },
      endpoint: { status: 'AVAILABLE', kind: 'PROPOSITION', proposition_id: 'p1', text: 'Нужно три проверки сегодня.' },
      producer: 'outcome-events@0.2.0:deterministic-dialogue-act-candidate',
      discovery_basis: 'DETERMINISTIC_PROPOSAL', record_status: 'PROVISIONAL_CANDIDATE',
      review: { state: 'PROVISIONAL' }, evidence: [], alternatives: [],
      participants: [{ participant_id: 'anna', role: 'AUTHOR', evidence: [] }],
      accepted_status: null, candidate_status: 'accepted',
      reviewed_outcome_observation: { state: 'UNKNOWN', latest_confirmed_event_id: null, missing_evidence_does_not_imply_status: true },
      disputed_event_ids: ['event-2'],
      events: [
        {
          id: 'event-1', sequence: 1, episode_id: 'episode-1', status: 'proposed', observation_state: 'OBSERVED',
          occurred_at: '2026-01-01T09:00:00+00:00', observed_at: '2026-01-01T10:00:00+00:00',
          source_message_id: 'message-1', source_revision_id: 'revision-1', actor_id: 'anna', endpoint: {},
          producer: 'rules', review: { state: 'PROVISIONAL' }, evidence: [], alternatives: [],
        },
        {
          id: 'event-2', sequence: 2, episode_id: 'episode-1', status: 'accepted', observation_state: 'OBSERVED',
          occurred_at: '2026-01-01T09:02:00+00:00', observed_at: '2026-01-01T10:02:00+00:00',
          source_message_id: null, source_revision_id: null, actor_id: null, endpoint: {}, producer: 'human-review',
          review: { state: 'DISPUTED', reviewer: 'r1' },
          evidence: [{ kind: 'human_review_note', text: 'competing interpretations' }],
          alternatives: [{ status: 'discussed', basis: 'r2' }, { status: 'rejected', basis: 'r3' }],
        },
      ],
    },
  ],
  episode_goal_vocabulary: ['brainstorming', 'decision', 'planning', 'technical_debugging', 'learning', 'social_bonding', 'support', 'negotiation'],
  episode_goals: [
    {
      id: 'goal-1', episode_id: 'episode-1', sequence: 1, goal: 'planning', action: 'ADD',
      basis: 'PROVISIONALLY_INFERRED', occurred_at: '2026-01-01T09:00:00+00:00',
      observed_at: '2026-01-01T10:00:00+00:00', producer: 'goal-rules@0.1.0', review: { state: 'PROVISIONAL' },
      evidence: [{ kind: 'planning-language' }], alternatives: [],
    },
  ],
  active_episode_goals: {
    'episode-1': { human_declared: ['decision'], provisionally_inferred: ['planning'] },
  },
  guardrails: [
    'a reply edge does not answer or resolve a question by itself',
    'silence does not reject a proposal',
    'proposal acceptance does not establish commitment completion',
  ],
}

function renderWorkbench(onOpenEvidence = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    onOpenEvidence,
    ...render(
      <QueryClientProvider client={client}>
        <OutcomeWorkbench corpusId="corpus-1" onOpenEvidence={onOpenEvidence} />
      </QueryClientProvider>,
    ),
  }
}

test('keeps candidate, accepted truth, disputes, unknown observation and goals visibly separate', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(artifact), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })))

  const { onOpenEvidence } = renderWorkbench()

  expect(await screen.findByText(/candidate accepted · accepted none · observation UNKNOWN/i)).toBeVisible()
  expect(screen.getByText(/DISPUTED/i)).toBeVisible()
  expect(screen.getByText(/alternatives:.*discussed.*rejected/i)).toBeVisible()
  expect(screen.getByText(/explicit evidence items 1/i)).toBeVisible()
  expect(screen.getByText(/evidence:.*competing interpretations/i)).toBeVisible()
  expect(screen.getByText(/human: decision/i)).toBeVisible()
  expect(screen.getByText(/provisional: planning/i)).toBeVisible()
  expect(screen.getAllByText(/PROVISIONALLY_INFERRED/i)).toHaveLength(2)
  expect(screen.getByText(/scientific validity: provisional/i)).toBeVisible()
  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()
  fireEvent.click(screen.getAllByRole('button', { name: /Открыть source evidence: message-1/i })[0])
  expect(onOpenEvidence).toHaveBeenCalledWith('message-1')
})

test('appends a reviewed transition only with explicit time and evidence', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    requests.push({ url, init })
    return new Response(JSON.stringify(url.endsWith('/events') ? { id: 'event-3' } : artifact), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }))

  renderWorkbench()
  await screen.findByText(/candidate accepted/i)
  fireEvent.change(screen.getByLabelText('Reviewer'), { target: { value: 'reviewer-a' } })
  fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'rejected' } })
  fireEvent.click(screen.getByRole('button', { name: /append reviewed event/i }))
  expect(await screen.findByText(/explicitly entered event time/i)).toBeVisible()
  expect(requests.some(({ url }) => url.endsWith('/events'))).toBe(false)

  fireEvent.change(screen.getByLabelText(/outcome event time/i), {
    target: { value: '2026-01-01T12:30' },
  })
  fireEvent.click(screen.getByRole('button', { name: /append reviewed event/i }))
  expect(await screen.findByText(/explicit review evidence/i)).toBeVisible()
  expect(requests.some(({ url }) => url.endsWith('/events'))).toBe(false)

  fireEvent.change(screen.getByLabelText(/outcome event evidence/i), {
    target: { value: 'Reviewer observed explicit rejection.' },
  })
  fireEvent.click(screen.getByRole('button', { name: /append reviewed event/i }))

  await waitFor(() => expect(requests.some(({ url }) => url.endsWith('/events'))).toBe(true))
  const post = requests.find(({ url }) => url.endsWith('/events'))
  const body = JSON.parse(String(post?.init?.body))
  expect(body.status).toBe('rejected')
  expect(body.reviewer).toBe('reviewer-a')
  expect(body.occurred_at).toMatch(/^2026-01-01T/)
  expect(body.source_revision_id).toBeUndefined()
  expect(body.evidence).toEqual([
    { kind: 'human_review_note', text: 'Reviewer observed explicit rejection.' },
  ])
})
