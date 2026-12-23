import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'

import type { KnowledgeFlowArtifact } from '../api/types'
import { makeValidityReport } from '../test/validity'
import { techValue } from '../test/tech'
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
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => new Response(JSON.stringify(
    String(input).endsWith('/revisions/lookup') ? { snapshot_id: 'snapshot-1', items: [] } : artifact,
  ), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })))

  const { onOpenEvidence } = renderWorkbench()

  expect(await screen.findByText('1 мысль, повторений: 1')).toBeVisible()
  expect(screen.getByRole('row', { name: /автор повторил вероятно$/ })).toBeVisible()
  expect(
    screen.getByRole('row', { name: / 0 1 1 1, повторили 1 1$/ }),
  ).toBeVisible()
  expect(screen.getByText(/Это описание снимка, а не мера влияния/)).toBeVisible()
  expect(screen.getByText('Придумали независимо.')).toBeVisible()
  expect(screen.getByText('Узнали вне чата.')).toBeVisible()
  fireEvent.click(await screen.findByText(/текст не загружен$/, { selector: 'summary' }))
  expect(screen.getByText(/ответил на реплику; прочёл ли мысль, неизвестно/)).toBeVisible()
  expect(screen.getByText(/вероятно видел/)).toBeVisible()
  expect(
    screen.getByText(/неизвестно, видел ли повторивший мысль раньше; неизвестно, откуда/),
  ).toBeVisible()
  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Кто учтён')).toBe('actor×concept pairs with declared exposure provenance')
  expect(screen.getByText('Валидность: предварительная')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Полный технический результат' })).toBeVisible()
  fireEvent.click(screen.getAllByRole('button', { name: 'Открыть реплику' })[0])
  expect(onOpenEvidence).toHaveBeenCalledWith('message-1')
})

test('creates a knowledge-flow run when the current snapshot has none', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.endsWith('/revisions/lookup')) return new Response(JSON.stringify({ snapshot_id: 'snapshot-1', items: [] }), { status: 200 })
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
  fireEvent.click(await screen.findByRole('button', { name: 'Проследить мысли' }))

  await waitFor(() => {
    expect(requests.some(({ url, init }) => (
      url.endsWith('/knowledge-flow-runs') && init?.method === 'POST'
    ))).toBe(true)
  })
  expect(await screen.findByText('1 мысль, повторений: 1')).toBeVisible()
})

test('supports outcome_run_id pinning/unpinning with idempotent run pinning, backend-valid manual events, and historical run switching', async () => {
  const kfRun2: KnowledgeFlowArtifact = {
    ...artifact,
    run: { ...artifact.run, id: 'kf-run-2', snapshot_id: 'snapshot-2' },
    dependencies: { ...artifact.dependencies, outcome_run_id: 'outcome-2' },
  }
  const kfRun1: KnowledgeFlowArtifact = {
    ...artifact,
    analysis_version: 'knowledge-flow@0.1.0',
    run: { ...artifact.run, id: 'kf-run-1', snapshot_id: 'snapshot-2' },
    dependencies: { ...artifact.dependencies, outcome_run_id: null },
  }

  const runsById: Record<string, KnowledgeFlowArtifact> = {
    'kf-run-2': kfRun2,
    'kf-run-1': kfRun1,
  }
  const requests: Array<{ url: string; method: string; body: unknown }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = init?.body ? JSON.parse(String(init.body)) : null
    if (url.endsWith('/revisions/lookup')) return new Response(JSON.stringify({ snapshot_id: 'snapshot-1', items: [] }), { status: 200 })
    requests.push({ url, method, body })

    if (url.endsWith('/api/corpora/corpus-1/knowledge-flow/runs')) {
      return new Response(JSON.stringify([
        { id: 'kf-run-2', snapshot_id: 'snapshot-2', run_type: 'knowledge-flow', status: 'completed', started_at: null, completed_at: '2026-01-02T10:05:00Z' },
        { id: 'kf-run-1', snapshot_id: 'snapshot-2', run_type: 'knowledge-flow', status: 'completed', started_at: null, completed_at: '2026-01-02T10:00:00Z' },
      ]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes/runs')) {
      return new Response(JSON.stringify([
        { id: 'outcome-2', snapshot_id: 'snapshot-2', run_type: 'outcome-events', status: 'completed', started_at: null, completed_at: '2026-01-02T09:00:00Z' },
        { id: 'outcome-1', snapshot_id: 'snapshot-1', run_type: 'outcome-events', status: 'completed', started_at: null, completed_at: '2026-01-01T09:00:00Z' },
      ]), { status: 200 })
    }
    if (url.includes('/api/corpora/corpus-1/knowledge-flow?run_id=')) {
      const requestedId = new URL(url, 'http://localhost').searchParams.get('run_id') ?? ''
      const found = runsById[requestedId]
      return found
        ? new Response(JSON.stringify(found), { status: 200 })
        : new Response('not found', { status: 404 })
    }
    if (url.endsWith('/api/corpora/corpus-1/knowledge-flow-runs') && method === 'POST') {
      const nextOutcomeId = (body as { outcome_run_id?: string } | null)?.outcome_run_id ?? null
      // Unpinning idempotently returns older kf-run-1 (matching backend behavior)
      const returned = nextOutcomeId === null ? kfRun1 : kfRun2
      return new Response(JSON.stringify(returned), { status: 201 })
    }
    if (url.endsWith('/api/corpora/corpus-1/knowledge-events') && method === 'POST') {
      const runId = String((body as { run_id?: string } | null)?.run_id ?? 'kf-run-2')
      return new Response(JSON.stringify(runsById[runId] ?? kfRun2), { status: 201 })
    }
    if (url.endsWith('/api/corpora/corpus-1/knowledge-flow')) {
      return new Response(JSON.stringify(kfRun2), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  }))

  renderWorkbench()

  const outcomeSelect = await screen.findByLabelText('Расчёт исходов')
  expect(outcomeSelect).toHaveValue('outcome-2')

  // 1. Default EXPOSED event emits CONCEPT_SPECIFIC_EXPOSURE + actor_id
  fireEvent.change(screen.getByLabelText('Идентификатор упоминания'), { target: { value: 'prop-1' } })
  fireEvent.change(screen.getByLabelText('Проверяющий'), { target: { value: 'reviewer-k' } })
  fireEvent.change(screen.getByLabelText('Участник'), { target: { value: 'boris' } })
  fireEvent.change(screen.getByLabelText('Обоснование'), {
    target: { value: 'Boris quoted concept explicitly.' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить событие' }))

  await waitFor(() => {
    const req = requests.find((item) => item.url.endsWith('/knowledge-events'))
    expect(req?.body).toEqual({
      run_id: 'kf-run-2',
      event_type: 'EXPOSED',
      subject_scope: 'PROPOSITION_MENTION',
      subject_id: 'prop-1',
      reviewer: 'reviewer-k',
      review_state: 'CONFIRMED',
      exposure_level: 'OBSERVED',
      actor_id: 'boris',
      evidence: [
        {
          kind: 'CONCEPT_SPECIFIC_EXPOSURE',
          concept_specific: true,
          text: 'Boris quoted concept explicitly.',
        },
      ],
    })
  })

  // 2. TRANSMITTED event resets exposure_level to UNKNOWN and does not leak prior actor_id
  fireEvent.change(screen.getByLabelText('Событие'), { target: { value: 'TRANSMITTED' } })
  fireEvent.change(screen.getByLabelText('Идентификатор упоминания'), { target: { value: 'prop-2' } })
  fireEvent.change(screen.getByLabelText('Кто передал'), { target: { value: 'anna' } })
  fireEvent.change(screen.getByLabelText('Кому'), { target: { value: 'boris' } })
  fireEvent.change(screen.getByLabelText('Обоснование'), {
    target: { value: 'Direct attributed transfer.' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить событие' }))

  await waitFor(() => {
    const posts = requests.filter((item) => item.url.endsWith('/knowledge-events'))
    const body = posts[1]?.body as Record<string, unknown>
    expect(body).toMatchObject({
      run_id: 'kf-run-2',
      event_type: 'TRANSMITTED',
      exposure_level: 'UNKNOWN',
      source_participant_id: 'anna',
      recipient_id: 'boris',
      evidence: [
        {
          kind: 'TRANSMISSION_ATTRIBUTION',
          source_participant_id: 'anna',
          recipient_id: 'boris',
          text: 'Direct attributed transfer.',
        },
      ],
    })
    expect(body.actor_id).toBeUndefined()
    expect(body.source_revision_id).toBeUndefined()
  })

  // 3. INCORPORATED_INTO_DECISION rejects missing event_at, then submits exact backend-valid payload
  fireEvent.change(screen.getByLabelText('Событие'), {
    target: { value: 'INCORPORATED_INTO_DECISION' },
  })
  fireEvent.change(screen.getByLabelText('Идентификатор упоминания'), { target: { value: 'prop-3' } })
  fireEvent.change(screen.getByLabelText('Идентификатор версии реплики'), { target: { value: 'rev-1' } })
  fireEvent.change(screen.getByLabelText('Начало фрагмента'), { target: { value: '0' } })
  fireEvent.change(screen.getByLabelText('Конец фрагмента'), { target: { value: '15' } })
  fireEvent.change(screen.getByLabelText('Идентификатор решения'), { target: { value: 'decision-1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить событие' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(/Укажите, когда мысль вошла в решение/)
  expect(requests.filter((item) => item.url.endsWith('/knowledge-events'))).toHaveLength(2)

  fireEvent.change(screen.getByLabelText('Когда'), {
    target: { value: '2026-01-01T12:30' },
  })
  fireEvent.change(screen.getByLabelText('Обоснование'), {
    target: { value: 'Adopted in decision.' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить событие' }))

  await waitFor(() => {
    const posts = requests.filter((item) => item.url.endsWith('/knowledge-events'))
    expect(posts).toHaveLength(3)
    const payload = posts[2]?.body as Record<string, unknown>
    expect(payload).toMatchObject({
      run_id: 'kf-run-2',
      event_type: 'INCORPORATED_INTO_DECISION',
      exposure_level: 'UNKNOWN',
      subject_scope: 'PROPOSITION_MENTION',
      subject_id: 'prop-3',
      reviewer: 'reviewer-k',
      source_revision_id: 'rev-1',
      source_start_codepoint: 0,
      source_end_codepoint: 15,
      decision_outcome_object_id: 'decision-1',
      evidence: [{ kind: 'human_review_note', text: 'Adopted in decision.' }],
    })
    expect(payload.actor_id).toBeUndefined()
    expect(String(payload.event_at)).toMatch(/^2026-01-01T.*Z$/)
  })

  // 4. Unpinning outcome run idempotently returns older kf-run-1 and keeps selectedRunId pinned to kf-run-1
  fireEvent.change(outcomeSelect, { target: { value: '' } })
  expect(outcomeSelect).toHaveValue('')
  fireEvent.click(screen.getByRole('button', { name: 'Пересобрать' }))

  expect(await screen.findByText('knowledge-flow@0.1.0')).toBeInTheDocument()
  const runSelect = await screen.findByLabelText('Какой расчёт показать')
  expect(runSelect).toHaveValue('kf-run-1')
  expect(requests.some((item) => item.url.endsWith('/knowledge-flow-runs') && JSON.stringify(item.body) === '{}')).toBe(true)

  // Subsequent REUSED event saved on pinned kf-run-1 defaults to UNKNOWN exposure and does NOT leak prior source_revision_id/span
  fireEvent.change(screen.getByLabelText('Событие'), { target: { value: 'REUSED' } })
  fireEvent.change(screen.getByLabelText('Идентификатор упоминания'), { target: { value: 'prop-4' } })
  fireEvent.change(screen.getByLabelText('Участник'), { target: { value: 'boris' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить событие' }))

  await waitFor(() => {
    const posts = requests.filter((item) => item.url.endsWith('/knowledge-events'))
    expect(posts).toHaveLength(4)
    const body = posts[3]?.body as Record<string, unknown>
    expect(body).toEqual({
      run_id: 'kf-run-1',
      event_type: 'REUSED',
      subject_scope: 'PROPOSITION_MENTION',
      subject_id: 'prop-4',
      reviewer: 'reviewer-k',
      review_state: 'CONFIRMED',
      exposure_level: 'UNKNOWN',
      actor_id: 'boris',
    })
  })
  expect(screen.getByText('knowledge-flow@0.1.0')).toBeInTheDocument()
  expect(screen.getByLabelText('Какой расчёт показать')).toHaveValue('kf-run-1')
})

test('allows inspecting historical knowledge-flow runs from empty latest snapshot', async () => {
  const historicalArtifact: KnowledgeFlowArtifact = {
    ...artifact,
    analysis_version: 'knowledge-flow@0.1.0',
    run: { ...artifact.run, id: 'kf-snap1', snapshot_id: 'snap-1' },
  }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/corpora/corpus-1/knowledge-flow/runs')) {
      return new Response(JSON.stringify([
        { id: 'kf-snap1', snapshot_id: 'snap-1', run_type: 'knowledge-flow', status: 'completed', started_at: null, completed_at: '2026-01-01T10:00:00Z' },
      ]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-1/outcomes/runs')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/corpus-1/knowledge-flow?run_id=kf-snap1')) {
      return new Response(JSON.stringify(historicalArtifact), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  }))

  renderWorkbench()
  const runSelect = await screen.findByLabelText('Какой расчёт показать')
  fireEvent.change(runSelect, { target: { value: 'kf-snap1' } })
  expect(await screen.findByText('knowledge-flow@0.1.0')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'К последнему снимку' }))
  expect(await screen.findByRole('button', { name: 'Проследить мысли' })).toBeVisible()
})

test('renders temporal_scope, future-bracket proxy tags, consumption_manifest, and decision incorporation bindings', async () => {
  const enriched: KnowledgeFlowArtifact = {
    ...artifact,
    temporal_scope: {
      mode: 'RETROSPECTIVE_SNAPSHOT',
      availability_status: 'KNOWN',
      available_at: '2026-01-01T10:00:00+00:00',
      predictive_eligible: false,
      retrospective_future_bracket_proxies_present: true,
      unknown_reasons: [],
    },
    consumption_manifest: {
      schema: 'hetaira.knowledge-consumption.v1',
      knowledge_run_id: 'knowledge-run',
      snapshot_id: 'snapshot-1',
      segmentation_run_id: 'segmentation-1',
      semantic_identity_run_id: 'identity-1',
      semantic_identity_state_hash: 'identity-hash-1234567890',
      opportunity_set_id: 'opportunity-1',
      opportunity_set_hash: 'opportunity-hash-1234567890',
      outcome_run_id: 'outcome-1',
      outcome_consumption_hash: 'out-hash-123456',
      event_count: 2,
      decision_incorporation_bindings: [
        {
          knowledge_event_id: 'inc-event-111111',
          knowledge_event_content_hash: 'a'.repeat(64),
          outcome_object_id: 'decision-111111',
          supporting_uptake_event_id: 'uptake-111111',
          supporting_uptake_content_hash: 'b'.repeat(64),
          legacy_provenance_unknown: false,
          interpretation_scope: 'event_time_incorporation_with_live_reversal_disclosure',
          decision_at_incorporation: {
            state: 'OBSERVED',
            status: 'reached',
            event_id: 'ev-reach',
            event_content_hash: 'c'.repeat(64),
            occurred_at: '2026-01-01T11:00:00+00:00',
            tied_statuses: [],
          },
          decision_current_state: {
            state: 'OBSERVED',
            status: 'reversed',
            event_id: 'ev-rev',
            event_content_hash: 'd'.repeat(64),
            occurred_at: '2026-01-01T13:00:00+00:00',
            tied_statuses: [],
            reversal_status: 'REVERSED',
            decision_currently_reversed: true,
            reversed_after_incorporation: true,
          },
        },
        {
          knowledge_event_id: 'inc-event-222222',
          knowledge_event_content_hash: 'e'.repeat(64),
          outcome_object_id: 'decision-222222',
          supporting_uptake_event_id: null,
          supporting_uptake_content_hash: null,
          legacy_provenance_unknown: true,
          interpretation_scope: 'event_time_incorporation_with_live_reversal_disclosure',
          decision_at_incorporation: {
            state: 'CONFLICTED',
            status: null,
            event_id: null,
            event_content_hash: null,
            occurred_at: '2026-01-01T11:00:00+00:00',
            tied_statuses: ['reached', 'reversed'],
          },
          decision_current_state: {
            state: 'CONFLICTED',
            status: null,
            event_id: null,
            event_content_hash: null,
            occurred_at: '2026-01-01T13:00:00+00:00',
            tied_statuses: ['reached', 'reversed'],
            reversal_status: 'CONFLICTED',
            decision_currently_reversed: null,
            reversed_after_incorporation: null,
          },
        },
      ],
      content_hash: 'fedcba9876543210fedcba9876543210',
    },
    traces: [
      {
        ...artifact.traces[0],
        events: [
          {
            ...artifact.traces[0].events[0],
            availability: {
              availability_status: 'KNOWN',
              available_at: '2026-01-01T09:00:00+00:00',
              reason: null,
            },
          },
          {
            ...artifact.traces[0].events[1],
            availability: {
              availability_status: 'UNKNOWN',
              available_at: null,
              reason: 'event_source_availability_unknown',
            },
          },
        ],
        opportunities_and_exposure: [
          artifact.traces[0].opportunities_and_exposure[0],
          {
            ...artifact.traces[0].opportunities_and_exposure[1],
            retrospective_proxy_uses_future_bracket: true,
            predictive_eligible: false,
            temporal_scope_basis: 'FULL_EPISODE_RETROSPECTIVE_BRACKET',
          },
        ],
      },
    ],
  }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/runs')) return new Response(JSON.stringify([]), { status: 200 })
    if (url.endsWith('/revisions/lookup')) return new Response(JSON.stringify({ snapshot_id: 'snapshot-1', items: [] }), { status: 200 })
    return new Response(JSON.stringify(enriched), { status: 200 })
  }))

  renderWorkbench()
  expect(await screen.findByText('Вошло в решения: 2')).toBeVisible()
  expect(techValue('Данные на момент события')).toBe('KNOWN, есть признаки из будущего')
  expect(techValue('Состояние')).toBe('fedcba987654, 2 события')
  expect(screen.getByText(/Расчёт сделан задним числом/)).toBeVisible()
  expect(screen.getByText(/вероятно видел.*это видно только задним числом/)).toBeInTheDocument()
  expect(
    screen.getByText(/не установлено: неизвестно, когда реплика стала доступна/),
  ).toBeInTheDocument()
  expect(screen.getByRole('row', { name: /^decision решено отменено запись uptake-1$/ })).toBeVisible()
  expect(
    screen.getByRole('row', {
      name: /записи спорят: решено или отменено записи спорят: решено или отменено происхождение неизвестно$/,
    }),
  ).toBeVisible()
})
