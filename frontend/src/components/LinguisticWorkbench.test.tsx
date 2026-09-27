import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { MessageItem } from '../api/types'
import { LinguisticWorkbench } from './LinguisticWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows heuristic language routing and inspectable morphology alternatives', async () => {
  const messages: MessageItem[] = [{
    id: 'm1', external_id: '1', sender_id: 'p1', sender_name: 'Анна', sender_initials: 'А',
    sent_at: '2026-01-01T10:00:00Z', text: 'Привет hello замок', reply_count: 0, selected: true,
  }]
  const routing = {
    schema: 'hetaira.language-routing.v2', policy_version: 'language-routing-heuristic@0.2.0',
    message_route: 'MIXED', language_id_status: 'heuristic_only_not_validated',
    score_semantics: 'rule_evidence_not_probability', route_counts: { RUSSIAN: 2, ENGLISH: 1 },
    spans: [
      { start_codepoint: 0, end_codepoint: 6, text: 'Привет', route: 'RUSSIAN', basis: 'cyrillic_script_proxy_for_russian_morphology', morphology_supported: true, routing_uncertainty: { status: 'HEURISTIC_UNVALIDATED', reason: 'rule_based_route_is_not_validated_language_identification', validated_language_id: false } },
      { start_codepoint: 7, end_codepoint: 12, text: 'hello', route: 'ENGLISH', basis: 'fixed_english_lexical_hint', morphology_supported: false, routing_uncertainty: { status: 'HEURISTIC_UNVALIDATED', reason: 'rule_based_route_is_not_validated_language_identification', validated_language_id: false } },
      { start_codepoint: 13, end_codepoint: 18, text: 'замок', route: 'RUSSIAN', basis: 'cyrillic_script_proxy_for_russian_morphology', morphology_supported: true, routing_uncertainty: { status: 'HEURISTIC_UNVALIDATED', reason: 'rule_based_route_is_not_validated_language_identification', validated_language_id: false } },
    ],
  }
  const analysis = {
    run: {
      id: 'run-1', snapshot_id: 'snapshot-1', run_type: 'linguistic-analysis', status: 'completed',
      progress: 1, configuration: { analysis_version: 'linguistic-features-ru@0.6.0' },
      started_at: null, completed_at: null, error: null,
      tasks: [{ id: 't1', task_key: 'local_parser', status: 'disabled', progress: 1, checkpoint: {}, error: null }],
    },
    message_id: 'm1', revision_id: 'r1', guardrail: 'Provisional.', validity_report: {},
    annotations: [
      { id: 'a1', kind: 'language_routing', value: routing, evidence: [], status: 'provisional', raw_confidence: null, calibrated_confidence: null, alternatives: [], provenance: {} },
      { id: 'a2', kind: 'linguistic_features', value: {
        language_routing: routing,
        tokens: [
          { id: 1, text: 'Привет', lemma: 'привет', upos: 'NOUN', grammemes: [], start_codepoint: 0, end_codepoint: 6, language_route: routing.spans[0], morphology: { status: 'available', policy_version: 'pymorphy3-alternatives@0.1.0', selection_rule: 'highest_pymorphy_score_first_returned_analysis', selected_index: 0, score_semantics: 'pymorphy_rank_score_not_calibrated_probability', alternatives: [{ index: 0, lemma: 'привет', opencorpora_pos: 'NOUN', upos: 'NOUN', grammemes: [], score: 1, analyzer_methods: ['DictionaryAnalyzer'] }] } },
          { id: 2, text: 'hello', lemma: 'hello', upos: 'X', grammemes: [], start_codepoint: 7, end_codepoint: 12, language_route: routing.spans[1], morphology: { status: 'unavailable', policy_version: 'pymorphy3-alternatives@0.1.0', reason: 'language_route_english_unsupported', selection_rule: null, selected_index: null, score_semantics: 'pymorphy_rank_score_not_calibrated_probability', alternatives: [] } },
          { id: 3, text: 'замок', lemma: 'замок', upos: 'NOUN', grammemes: [], start_codepoint: 13, end_codepoint: 18, language_route: routing.spans[2], morphology: { status: 'available', policy_version: 'pymorphy3-alternatives@0.1.0', selection_rule: 'highest_pymorphy_score_first_returned_analysis', selected_index: 0, score_semantics: 'pymorphy_rank_score_not_calibrated_probability', alternatives: [{ index: 0, lemma: 'замок', opencorpora_pos: 'NOUN', upos: 'NOUN', grammemes: [], score: 0.43, analyzer_methods: ['DictionaryAnalyzer'] }, { index: 1, lemma: 'замокнуть', opencorpora_pos: 'VERB', upos: 'VERB', grammemes: [], score: 0.14, analyzer_methods: ['DictionaryAnalyzer'] }] } },
        ],
        noun_phrases: [], negation_scopes: [], modals: [], capability_status: {},
      }, evidence: [], status: 'provisional', raw_confidence: null, calibrated_confidence: null, alternatives: [], provenance: {} },
    ],
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(analysis), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <LinguisticWorkbench corpusId="c1" messages={messages} initialMessageId="m1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  expect(await screen.findByText('MIXED')).toBeVisible()
  expect(screen.getByText('heuristic_only_not_validated')).toBeVisible()
  expect(screen.getAllByText('ENGLISH').length).toBeGreaterThan(0)
  expect(screen.getAllByText(/HEURISTIC_UNVALIDATED/).length).toBeGreaterThan(0)
  const ambiguity = screen.getByText('замок · selected #0')
  fireEvent.click(ambiguity)
  expect(screen.getByText('pymorphy_rank_score_not_calibrated_probability')).toBeVisible()
  expect(screen.getByText(/замокнуть/)).toBeVisible()
})

it('starts a durable run before execution and exposes live progress controls', async () => {
  const messages: MessageItem[] = [{
    id: 'm1', external_id: '1', sender_id: 'p1', sender_name: 'Анна', sender_initials: 'А',
    sent_at: '2026-01-01T10:00:00Z', text: 'Тест', reply_count: 0, selected: true,
  }]
  const pendingRun = {
    id: 'run-ops', snapshot_id: 'snapshot-1', run_type: 'linguistic-analysis', status: 'pending',
    progress: 0, configuration: {}, started_at: null, completed_at: null, error: null, tasks: [],
  }
  const runningRun = { ...pendingRun, status: 'running', progress: 0.45 }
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
          rows: 600, rows_per_input_assumption: 6, input_unit: 'messages',
          rows_per_message_assumption: 6, bytes: 614400, bytes_per_row_assumption: 1024,
          basis: 'heuristic',
        },
        peak_memory_strategy: 'bounded batches', configured_resource_caps: {}, bounded_state: {},
        benchmark_status: 'verified',
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    if (url.endsWith('/linguistic-runs/run-ops/resume')) {
      return new Response(JSON.stringify(runningRun), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.endsWith('/linguistic-runs') && init?.method === 'POST') {
      expect(JSON.parse(String(init.body))).toMatchObject({ execute: false })
      return new Response(JSON.stringify(pendingRun), {
        status: 201, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.endsWith('/linguistic-runs/run-ops')) {
      return new Response(JSON.stringify(runningRun), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      })
    }
    if (url.includes('/messages/m1/linguistics')) {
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
      <LinguisticWorkbench corpusId="c1" messages={messages} initialMessageId="m1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )

  fireEvent.click(await screen.findByRole('button', { name: /Запустить анализ/ }))
  const progress = await screen.findByRole('region', { name: 'Прогресс лингвистического анализа' })
  expect(progress).toHaveTextContent('running')
  expect(progress).toHaveTextContent('45%')
  expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/run-ops/resume'))).toBe(true)
})
