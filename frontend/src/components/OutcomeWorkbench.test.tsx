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

test('discloses CONFLICTED tied status, creates manual DECISION object, and switches historical runs', async () => {
  const conflictedArtifact = {
    ...artifact,
    run: { ...artifact.run, id: 'outcome-run-2', snapshot_id: 'snapshot-2' },
    state_ordering_policy: 'chronological_utc_occurred_at_tie_conflicted',
    objects: [
      {
        ...artifact.objects[0],
        id: 'proposal-conflicted',
        reviewed_outcome_observation: {
          state: 'CONFLICTED',
          latest_confirmed_event_id: null,
          tied_latest_confirmed_event_ids: ['e-acc', 'e-rej'],
          tied_latest_confirmed_statuses: ['accepted', 'rejected'],
          state_ordering_policy: 'occurred_at_then_sequence_conflict_on_distinct_status_tie',
          missing_evidence_does_not_imply_status: true,
        },
      },
    ],
  }
  const withDecisionArtifact = {
    ...conflictedArtifact,
    objects: [
      ...conflictedArtifact.objects,
      {
        ...artifact.objects[0],
        id: 'decision-new',
        object_type: 'DECISION',
        accepted_status: 'reached',
        candidate_status: 'reached',
        source: { ...artifact.objects[0].source, exact_text: 'Утверждаем план.' },
        endpoint: { status: 'AVAILABLE', kind: 'DECISION', text: 'Утверждаем план.' },
        reviewed_outcome_observation: {
          state: 'OBSERVED',
          latest_confirmed_event_id: 'e-dec',
          missing_evidence_does_not_imply_status: true,
        },
      },
    ],
  }
  const historicalArtifact = {
    ...artifact,
    analysis_version: 'outcome-events@0.1.0',
    run: { ...artifact.run, id: 'outcome-run-1', snapshot_id: 'snapshot-1' },
  }

  let currentLatest: Record<string, unknown> = conflictedArtifact
  const requests: Array<{ url: string; method: string; body: unknown }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    requests.push({ url, method, body })

    if (url.endsWith('/api/corpora/corpus-1/outcomes/runs')) {
      return new Response(JSON.stringify([
        { id: 'outcome-run-2', snapshot_id: 'snapshot-2', run_type: 'outcome-events', status: 'completed', started_at: null, completed_at: '2026-01-02T10:00:00Z' },
        { id: 'outcome-run-1', snapshot_id: 'snapshot-1', run_type: 'outcome-events', status: 'completed', started_at: null, completed_at: '2026-01-01T10:00:00Z' },
      ]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes?run_id=outcome-run-1')) {
      return new Response(JSON.stringify(historicalArtifact), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes/objects') && method === 'POST') {
      currentLatest = withDecisionArtifact
      return new Response(JSON.stringify(withDecisionArtifact), { status: 201 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes')) {
      return new Response(JSON.stringify(currentLatest), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  }))

  renderWorkbench()

  expect(await screen.findByText(/ordering: chronological_utc_occurred_at_tie_conflicted/)).toBeVisible()
  expect(screen.getByText(/observation CONFLICTED \(accepted \/ rejected\)/)).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent(/CONFLICTED:.*accepted \/ rejected/)

  // Non-QUESTION (DECISION) requires proposition_id client-side
  fireEvent.change(screen.getByLabelText('Ревьюер объекта'), { target: { value: 'reviewer-d' } })
  fireEvent.change(screen.getByLabelText('ID исходной ревизии'), { target: { value: 'rev-decision-1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Создать объект исхода' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/требуется proposition_id/)
  expect(requests.some((item) => item.url.endsWith('/outcomes/objects'))).toBe(false)

  // Invalid codepoint range rejected client-side
  fireEvent.change(screen.getByLabelText('ID пропозиции объекта'), { target: { value: 'prop-decision-1' } })
  fireEvent.change(screen.getByLabelText('Начало спана'), { target: { value: '12' } })
  fireEvent.change(screen.getByLabelText('Конец спана'), { target: { value: '5' } })
  fireEvent.click(screen.getByRole('button', { name: 'Создать объект исхода' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/диапазон кодовых точек/)
  expect(requests.some((item) => item.url.endsWith('/outcomes/objects'))).toBe(false)

  // Valid manual DECISION creation with required proposition_id
  fireEvent.change(screen.getByLabelText('Начало спана'), { target: { value: '0' } })
  fireEvent.change(screen.getByLabelText('Конец спана'), { target: { value: '18' } })
  fireEvent.change(screen.getByLabelText('Обоснование создания объекта'), {
    target: { value: 'Explicit team decision.' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Создать объект исхода' }))

  await waitFor(() => {
    const req = requests.find((item) => item.url.endsWith('/outcomes/objects'))
    expect(req?.body).toEqual({
      run_id: 'outcome-run-2',
      object_type: 'DECISION',
      source_revision_id: 'rev-decision-1',
      start_codepoint: 0,
      end_codepoint: 18,
      initial_status: 'reached',
      reviewer: 'reviewer-d',
      proposition_id: 'prop-decision-1',
      evidence: [{ kind: 'human_review_note', text: 'Explicit team decision.' }],
    })
  })
  expect(await screen.findByText('Утверждаем план.')).toBeVisible()

  // Switch historical run
  const runSelect = await screen.findByLabelText('Запуск outcome-events')
  fireEvent.change(runSelect, { target: { value: 'outcome-run-1' } })
  expect(await screen.findByText('DOM-03 · outcome-events@0.1.0')).toBeVisible()
  expect(requests.some((item) => item.url.endsWith('/outcomes?run_id=outcome-run-1'))).toBe(true)
})

test('allows manual QUESTION creation without proposition_id even when an outcome run has zero deterministic objects, and supports empty-state historical access', async () => {
  const emptyObjectsArtifact = { ...artifact, objects: [] }
  const requests: Array<{ url: string; method: string; body: unknown }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    requests.push({ url, method, body })
    if (url.endsWith('/api/corpora/corpus-1/outcomes/runs')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes/objects') && method === 'POST') {
      return new Response(JSON.stringify(artifact), { status: 201 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes')) {
      return new Response(JSON.stringify(emptyObjectsArtifact), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-2/outcomes/runs')) {
      return new Response(JSON.stringify([
        { id: 'outcome-hist-1', snapshot_id: 'snap-1', run_type: 'outcome-events', status: 'completed', started_at: null, completed_at: '2026-01-01T10:00:00Z' },
      ]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-2/outcomes?run_id=outcome-hist-1')) {
      return new Response(JSON.stringify({ ...artifact, analysis_version: 'outcome-events@0.1.0', run: { ...artifact.run, id: 'outcome-hist-1' } }), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  }))

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
  const { rerender } = render(
    <QueryClientProvider client={client}>
      <OutcomeWorkbench corpusId="corpus-1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )
  expect(await screen.findByText(/0 objects/)).toBeVisible()
  fireEvent.change(screen.getByLabelText('Тип объекта исхода'), { target: { value: 'QUESTION' } })
  fireEvent.change(screen.getByLabelText('Ревьюер объекта'), { target: { value: 'solo-reviewer' } })
  fireEvent.change(screen.getByLabelText('ID исходной ревизии'), { target: { value: 'rev-solo' } })
  fireEvent.click(screen.getByRole('button', { name: 'Создать объект исхода' }))

  await waitFor(() => {
    const req = requests.find((item) => item.url.endsWith('/outcomes/objects'))
    expect(req?.body).toMatchObject({
      run_id: 'outcome-run',
      object_type: 'QUESTION',
      initial_status: 'open',
      source_revision_id: 'rev-solo',
      reviewer: 'solo-reviewer',
    })
    expect((req?.body as Record<string, unknown>).proposition_id).toBeUndefined()
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['knowledge-flow', 'corpus-1'] })
  })

  // Switch to corpus-2 whose latest snapshot has no run yet, and open historical snapshot-1 run
  rerender(
    <QueryClientProvider client={client}>
      <OutcomeWorkbench corpusId="corpus-2" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )
  const emptyRunSelect = await screen.findByLabelText('Запуск outcome-events')
  fireEvent.change(emptyRunSelect, { target: { value: 'outcome-hist-1' } })
  expect(await screen.findByText('DOM-03 · outcome-events@0.1.0')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'К последнему снимку' }))
  expect(await screen.findByRole('button', { name: 'Построить outcome candidates' })).toBeVisible()
})

test('renders temporal_scope availability, unknown reasons, and consumption_manifest state hash', async () => {
  const withScopeAndManifest = {
    ...artifact,
    temporal_scope: {
      mode: 'RETROSPECTIVE_SNAPSHOT',
      availability_status: 'UNKNOWN',
      available_at: null,
      predictive_eligible: false,
      unknown_reasons: ['source_revision_availability_unknown'],
    },
    consumption_manifest: {
      schema: 'hetaira.outcome-consumption.v1',
      outcome_run_id: 'outcome-run',
      snapshot_id: 'snapshot-1',
      segmentation_run_id: 'segmentation-1234',
      semantic_identity_run_id: 'identity-1',
      semantic_identity_state_hash: '1234567890abcdef',
      state_ordering_policy: 'occurred_at_then_sequence_conflict_on_distinct_status_tie',
      episode_goal_ordering_policy: 'occurred_at_then_sequence',
      object_count: 1,
      participant_count: 1,
      event_count: 2,
      episode_goal_count: 1,
      content_hash: 'abcdef1234567890abcdef1234567890',
    },
    objects: [
      {
        ...artifact.objects[0],
        availability: {
          availability_status: 'UNKNOWN',
          available_at: null,
          reason: 'object_source_revision_unknown',
        },
        events: [
          {
            ...artifact.objects[0].events[0],
            availability: {
              availability_status: 'UNKNOWN',
              available_at: null,
              reason: 'source_revision_availability_unknown',
            },
          },
        ],
      },
    ],
    episode_goals: [
      {
        ...artifact.episode_goals[0],
        availability: {
          availability_status: 'KNOWN',
          available_at: '2026-01-01T10:00:00+00:00',
          reason: null,
        },
      },
    ],
  }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/runs')) return new Response(JSON.stringify([]), { status: 200 })
    return new Response(JSON.stringify(withScopeAndManifest), { status: 200 })
  }))

  renderWorkbench()
  expect(
    await screen.findByText(/availability: UNKNOWN · retrospective only \(source_revision_availability_unknown\)/),
  ).toBeVisible()
  expect(screen.getByText(/state hash: abcdef123456… \(2 events · 1 goals\)/)).toBeVisible()
  expect(screen.getByText(/observation UNKNOWN · availability UNKNOWN/)).toBeVisible()
  expect(
    screen.getByText(/object availability UNKNOWN · object_source_revision_unknown/),
  ).toBeVisible()
  expect(screen.getByText(/availability UNKNOWN · source_revision_availability_unknown/)).toBeVisible()
  expect(screen.getByText(/availability KNOWN ·/)).toBeVisible()
})
