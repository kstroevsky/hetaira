import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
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
          schema_version: 'measurement-uncertainty-input@0.2.0', source: {}, review: null,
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

  fireEvent.click(await screen.findByText('Как посчитаны эти догадки'))
  expect(screen.getByText(/влияние на порядок:/)).toHaveTextContent(
    'Признаки reply-candidate-features@0.1.0, влияние на порядок: none',
  )
  expect(screen.getByText('time_gap')).toBeVisible()
  expect(screen.getByText('topic_context_similarity')).toBeVisible()
  expect(screen.getByText('pinned_per_message_topic_feature_contract_not_defined')).toBeVisible()
  expect(screen.getByText(/предложена как связь/)).toHaveTextContent(
    /uncertainty PROVISIONAL, endpoint NO_LINK_ALLOWED, probability unavailable, sampling unavailable/,
  )
})

it('creates a durable graph run before execution and exposes live progress', async () => {
  const pendingRun = {
    id: 'graph-run-ops', snapshot_id: 'snapshot-1', run_type: 'conversation-graph',
    status: 'pending', progress: 0, configuration: {}, started_at: null, completed_at: null,
    error: null, tasks: [],
  }
  const runningRun = { ...pendingRun, status: 'running', progress: 0.6 }
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/analysis-preflight/')) {
      return new Response(JSON.stringify({
        execution_class: 'STREAMING', allowed: true, refusal_reason: null,
        snapshot_id: 'snapshot-1', snapshot_manifest_hash: 'manifest',
        estimated_input: {
          units: 100, unit: 'messages', messages: 100, snapshot_messages: 100,
          text_codepoints: 1000, text_bytes_upper_bound: 4000, basis: 'snapshot',
        },
        estimated_output: {
          rows: 800, rows_per_input_assumption: 8, input_unit: 'messages',
          rows_per_message_assumption: 8, bytes: 819200, bytes_per_row_assumption: 1024,
          basis: 'heuristic',
        },
        peak_memory_strategy: 'bounded batches', configured_resource_caps: {}, bounded_state: {},
        benchmark_status: 'verified',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    if (url.includes('/annotation-sets')) {
      return new Response(JSON.stringify([]), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.endsWith('/conversation-graph-runs/graph-run-ops/resume')) {
      return new Response(JSON.stringify(runningRun), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.endsWith('/conversation-graph-runs') && init?.method === 'POST') {
      expect(JSON.parse(String(init.body))).toMatchObject({ execute: false })
      return new Response(JSON.stringify(pendingRun), {
        status: 201, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.endsWith('/conversation-graph-runs/graph-run-ops')) {
      return new Response(JSON.stringify(runningRun), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.includes('/conversation-graph')) {
      return new Response(JSON.stringify({ detail: 'not found' }), {
        status: 404, headers: { 'Content-Type': 'application/json' },
      })
    }
    throw new Error(`unexpected request: ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ConversationGraphWorkbench corpusId="c1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  fireEvent.click(await screen.findByRole('button', { name: /Построить граф/ }))
  const progress = await screen.findByRole('region', { name: 'Прогресс графового анализа' })
  expect(progress).toHaveTextContent('Считаем')
  expect(progress).toHaveTextContent(/60\s%/)
  expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/graph-run-ops/resume'))).toBe(true)
})

it('draws replies by day from the whole snapshot of the run, not from the loaded links', async () => {
  const message = (id: string) => ({
    id, conversation_id: 'c1', external_id: id, revision_id: `r-${id}`, sender_id: 'p1', sender_name: 'Анна',
    sent_at: '2025-01-01T09:00:00Z', text: 'Синтетика', text_hash: 'a'.repeat(64),
  })
  const graph = {
    run: { id: 'run-1', snapshot_id: 'snapshot-old', run_type: 'conversation-graph', status: 'completed', progress: 1, configuration: {}, started_at: null, completed_at: null, error: null, tasks: [] },
    validity_report: {}, messages: [message('m1')], explicit_replies: [], response_candidates: [],
    discourse_relations: [], page: { offset: 0, limit: 250 }, guardrail: 'Provisional only.',
  }
  const day = (date: string, id: string) => ({ date, answered: 40, unanswered: 2, outcome_unknown: 0, unresolved_sender: 0, first_message_id: id })
  const portrait = { coverage: {}, period_comparison: {}, reply_activity: { day_basis: 'stored_sent_at_utc', message_outcomes: null, days: [day('2024-01-01', 'm-first'), day('2024-01-05', 'm-late')] } }
  const urls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    urls.push(url)
    const payload = url.includes('/group-portrait') ? portrait : url.includes('/annotation-sets') ? [] : graph
    return new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))
  const onOpenSourceAnchor = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ConversationGraphWorkbench corpusId="c1" onOpenEvidence={() => undefined} onOpenSourceAnchor={onOpenSourceAnchor} />
    </QueryClientProvider>,
  )
  const tab = await screen.findByRole('button', { name: /^Лента/ })
  const modes = screen.getByRole('table', { name: 'Сравнение двух способов расчёта' })
  expect(within(modes).getByRole('row', { name: /^Догадки о неотмеченных ответах .*Есть, на проверку Не ищет$/ })).toBeVisible()
  expect(urls.some((url) => url.includes('/group-portrait'))).toBe(false)
  fireEvent.click(tab)
  fireEvent.click(await screen.findByRole('button', { name: 'Открыть первое сообщение дня' }))
  expect(urls).toContain('/api/corpora/c1/group-portrait?snapshot_id=snapshot-old')
  expect(onOpenSourceAnchor).toHaveBeenCalledWith({ corpusId: 'c1', snapshotId: 'snapshot-old', messageId: 'm-late' })
})
