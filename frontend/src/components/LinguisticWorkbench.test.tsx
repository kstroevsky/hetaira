import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { MessageItem } from '../api/types'
import { techValue } from '../test/tech'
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

  // The reading itself is in words; codes stay in the technical fold
  expect(await screen.findByRole('heading', { name: 'Программа не разобрала 1 слово из 3' })).toBeVisible()
  expect(screen.getByRole('button', { name: /замок.*или замокнуть/ })).toBeVisible()
  expect(screen.getByText(/неизвестно: нужен локальный парсер/)).toBeVisible()

  fireEvent.click(screen.getByText('Технические сведения'))
  expect(techValue('Язык реплики')).toBe('MIXED')
  expect(techValue('Проверка языка')).toBe('heuristic_only_not_validated')
  expect(techValue('Вес разбора')).toBe('pymorphy_rank_score_not_calibrated_probability')
  fireEvent.click(screen.getByText(/^Язык каждого слова(?! определён)/))
  expect(screen.getByRole('row', { name: /hello ENGLISH.*HEURISTIC_UNVALIDATED/ })).toBeVisible()
  fireEvent.click(screen.getByText(/^Все разборы слов с весами: 1/))
  expect(screen.getByRole('row', { name: /^замок, выбран замок .*0,43/ })).toBeVisible()
  expect(screen.getByRole('row', { name: /^замок замокнуть .*0,14/ })).toBeVisible()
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

  fireEvent.click(await screen.findByRole('button', { name: /Разобрать слова/ }))
  const progress = await screen.findByRole('region', { name: 'Прогресс лингвистического анализа' })
  expect(progress).toHaveTextContent('Считаем')
  expect(progress).toHaveTextContent(/45\s%/)
  expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/run-ops/resume'))).toBe(true)
})

it('sums the guesses over the archive and opens the reply behind a bar', async () => {
  const message = (id: string, sentAt: string): MessageItem => ({
    id, external_id: id, sender_id: 'p1', sender_name: 'Анна', sender_initials: 'А',
    sent_at: sentAt, text: `Слово ${id}`, reply_count: 0, selected: false,
  })
  const messages = [message('1', '2026-01-01T10:00:00Z'), message('2', '2026-01-05T10:00:00Z')]
  const summary = {
    corpus_id: 'c1', snapshot_id: 's1', run_id: 'r1',
    totals: { messages_analyzed: 2, total_words: 9, dict_count: 7, guessed_count: 2, unparsed_count: 0 },
    messages: [
      { message_id: '1', external_id: '1', word_count: 4, dict_count: 4, guessed_count: 0, unparsed_count: 0 },
      { message_id: '2', external_id: '2', word_count: 5, dict_count: 3, guessed_count: 2, unparsed_count: 0 },
    ],
    guesses: [{ surface: 'моки', lemma: 'мока', upos: 'NOUN', methods: ['KnownSuffixAnalyzer'], count: 2, message_ids: ['2'], external_ids: ['2'] }],
  }
  const analysis = {
    run: { id: 'r1', snapshot_id: 's1', run_type: 'linguistic-analysis', status: 'completed', progress: 1, configuration: {}, started_at: null, completed_at: null, error: null, tasks: [] },
    message_id: '1', revision_id: 'rev', guardrail: '', validity_report: {}, annotations: [],
  }
  const urls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    urls.push(String(input))
    return new Response(JSON.stringify(String(input).endsWith('/summary') ? summary : analysis), { status: 200 })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <LinguisticWorkbench corpusId="c1" messages={messages} initialMessageId="1" onOpenEvidence={() => undefined} />
    </QueryClientProvider>,
  )
  expect(
    await screen.findByRole('heading', {
      name: 'Во всём архиве по догадке прочитано 2 слова из 9, из них 2 в разговоре 5 января',
    }),
  ).toBeVisible()
  expect(screen.getByRole('row', { name: /^моки мока ?, сущ\. Похоже на слова с таким же концом № 2$/ })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '№ 2: 5 слов, догадок 2' }))
  expect(await screen.findByText(/^Реплика № 2, Анна/)).toBeVisible()
  expect(urls.some((url) => url.includes('/messages/2/linguistics'))).toBe(true)
})
