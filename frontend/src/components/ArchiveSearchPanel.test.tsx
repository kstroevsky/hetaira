import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import type { ArchiveSearchHit, ArchiveSearchResponse } from '../api/types'
import {
  buildUtf16HighlightSegments,
  clearSearchSessionRecords,
} from '../archiveSearchState'

const corpus1 = {
  id: 'c1',
  name: 'Архив команды',
  language: 'ru',
  source_type: 'telegram',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2025-01-01T00:00:00Z',
}

const corpus2 = {
  id: 'c2',
  name: 'Второй архив',
  language: 'ru',
  source_type: 'telegram',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2025-01-02T00:00:00Z',
}

function makeWorkspace(corpus = corpus1, snapshotId = 'snap-11111111') {
  return {
    corpus,
    messages: [
      {
        id: 'm1',
        external_id: '1',
        sender_id: 'p1',
        sender_name: 'Иван',
        sender_initials: 'И',
        sent_at: '2025-01-01T09:00:00Z',
        text: 'Обычное сообщение на первой странице.',
        reply_count: 0,
        selected: true,
      },
    ],
    selected_message_id: 'm1',
    microscope: {
      message: {
        id: 'm1',
        external_id: '1',
        sender_id: 'p1',
        sender_name: 'Иван',
        sender_initials: 'И',
        sent_at: '2025-01-01T09:00:00Z',
        text: 'Обычное сообщение на первой странице.',
        reply_count: 0,
        selected: true,
      },
      revision_id: 'rev-m1',
      text_hash: 'abcdef123456',
      sections: [],
      evidence_chain: [],
      supporting_cases: [],
      counterexamples: [],
    },
    run: null,
    overview: {
      message_count: 204,
      participant_count: 2,
      validated_language: true,
      epistemic_levels: ['L0'],
      snapshot_id: snapshotId,
      snapshot_manifest_hash: 'manifest1234567890',
    },
  }
}

const observatoryStub = {
  artifact_id: 'art-1',
  content_hash: 'a'.repeat(64),
  run_id: 'run-1',
  schema: 'hetaira.observatory-overview.v1',
  analysis_version: 'observatory-overview@1.4.2',
  corpus: { id: 'c1', name: 'Архив команды', language: 'ru', privacy_policy: 'LOCAL_ONLY' },
  snapshot: {
    id: 'snap-11111111',
    manifest_hash: 'manifest1234567890',
    message_count: 204,
    created_at: '2025-01-01T00:00:00Z',
  },
  dimensions: {
    source: { sessions_8h: 1, participants: 2, unresolved_sender_messages: 1 },
    temporal: {
      monthly_activity: [],
      busiest_month: null,
      change_points: [],
      change_method: 'test',
      partial_month_warning: false,
      descriptive_only: true,
      inference_status: 'unavailable',
      inference_reason: 'n/a',
      hypothesis_family: {
        id: 'f0',
        family_key: 'k',
        test_universe: [],
        correction: {
          method: 'none',
          rationale: 'discovery only',
          discovery_flag_policy: 'disabled',
          promotion_flag_policy: 'disabled',
        },
      },
    },
    participation: {
      normalized_entropy: 1,
      gini: 0,
      top_1_share: 0.5,
      top_10_share: 1,
      top_participants: [],
      interpretation_guardrail: 'Не влияние.',
    },
    reply_structure: {
      resolved_reply_relations: 0,
      target_resolution_rate: 0,
      median_response_minutes: 0,
      p90_response_minutes: 0,
    },
    network: {
      participants: 2,
      directed_dyads: 0,
      interaction_communities: [],
      top_nodes: [],
      interpretation_guardrail: 'Не власть.',
    },
    roles: { participant_profiles: [] },
    lexical_evolution: { method: 'test', themes: [], guardrail: 'Навигация.' },
    semantic_themes: {
      method: 'test',
      status: 'provisional_semantic_navigation',
      unit: 'episode_window',
      structural_episode_count: 1,
      window_message_limit: 40,
      episode_count: 1,
      cluster_count: 0,
      silhouette: null,
      separation_quality: 'low',
      quality_note: '',
      explained_variance: 0,
      descriptive_only: true,
      term_inference_status: 'unavailable',
      change_inference_status: 'unavailable',
      term_hypothesis_family: {
        id: 'f1',
        family_key: 'k1',
        test_universe: [],
        correction: {
          method: 'none',
          rationale: 'discovery only',
          discovery_flag_policy: 'disabled',
          promotion_flag_policy: 'disabled',
        },
      },
      change_hypothesis_family: {
        id: 'f2',
        family_key: 'k2',
        test_universe: [],
        correction: {
          method: 'none',
          rationale: 'discovery only',
          discovery_flag_policy: 'disabled',
          promotion_flag_policy: 'disabled',
        },
      },
      themes: [],
      change_events: [],
      guardrail: '',
    },
    health_primitives: {
      participation_balance: 1,
      reply_target_resolution: 0,
      dyadic_reciprocity: 0,
      median_response_minutes: 0,
      missing_dimensions: [],
    },
    data_quality: {},
  },
  findings: [],
  measurement_result_ids: {},
  epistemic_status: 'descriptive_provisional',
  generated_at: '2025-01-01T00:00:00Z',
}

const row = (text: string) => screen.getByText(text).closest('li')!
const openHit = (text: string) =>
  fireEvent.click(within(row(text)).getByRole('button', { name: 'Открыть источник' }))

function makeHit(overrides: Partial<ArchiveSearchHit> = {}): ArchiveSearchHit {
  return {
    message_id: 'm204',
    revision_id: 'rev-204aaaa',
    conversation_id: 'conv-1',
    sender_id: null,
    sender_name: 'Гость из архива',
    sender_initials: 'ГИ',
    sender_identity_status: 'unresolved',
    sent_at: '2025-01-02T09:00:00Z',
    text: '📗 редкая книга. Ёлка',
    score: 5.5,
    exact_match: true,
    match_spans: [
      {
        start_codepoint: 2,
        end_codepoint: 14,
        start_utf16: 3,
        end_utf16: 15,
        exact_text: 'редкая книга',
        exact_text_hash: 'h'.repeat(64),
      },
    ],
    ...overrides,
  }
}

function makeSearchResponse(
  overrides: Partial<ArchiveSearchResponse> = {},
): ArchiveSearchResponse {
  return {
    trace_id: 'trace-1',
    snapshot_id: 'snap-11111111',
    snapshot_manifest_hash: 'manifest1234567890',
    status: 'complete',
    status_message: null,
    effective_mode: 'lexical',
    strategy: 'sqlite-bounded-lexical-v2',
    policy_version: 'archive-search-v2',
    normalization_policy: 'unicode-nfc-lf-casefold-preserve-yo-v1',
    index_status: 'bounded_scan',
    scan_order: 'sent_at_asc_message_id_asc',
    snapshot_message_count: 204,
    indexed_revision_count: null,
    scanned_message_count: 204,
    scan_complete: true,
    candidate_count: 1,
    lexical_candidate_count: 1,
    phrase_candidate_count: 1,
    candidate_set_complete: true,
    truncation_reasons: [],
    warnings: [],
    bounds: {
      lexical_candidate_cap: 2000,
      phrase_candidate_cap: 5000,
      scan_cap: 250000,
    },
    filters: {
      participant_id: null,
      conversation_id: null,
      date_from: null,
      date_to_exclusive: null,
    },
    has_more: false,
    next_cursor: null,
    page_size: 20,
    hits: [makeHit()],
    ...overrides,
  }
}

const facetsStub = {
  snapshot_id: 'snap-11111111',
  snapshot_manifest_hash: 'manifest1234567890',
  participants: [
    { id: 'p1', display_name: 'Иван' },
    { id: 'p2', display_name: 'Анна' },
  ],
  conversations: [{ id: 'conv-1', title: 'Основной чат', message_count: 204 }],
  date_bounds: {
    min_sent_at: '2025-01-01T09:00:00+00:00',
    max_sent_at: '2025-01-02T09:00:00+00:00',
  },
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  clearSearchSessionRecords()
  window.history.replaceState({}, '', '/')
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('P0.1 server-backed archive search frontend', () => {
  it('slices astral emoji UTF-16 match spans accurately', () => {
    const text = '📗 редкая книга. Ёлка'
    const segments = buildUtf16HighlightSegments(text, [
      {
        start_codepoint: 16,
        end_codepoint: 20,
        start_utf16: 17,
        end_utf16: 21,
        exact_text: 'Ёлка',
        exact_text_hash: 'a'.repeat(64),
      },
    ])
    expect(segments.filter((s) => s.highlighted).map((s) => s.text)).toEqual(['Ёлка'])
    expect(segments.map((s) => s.text).join('')).toBe(text)
  })

  it('finds a late message beyond workspace page via POST body without refetching workspace on keystroke', async () => {
    const searchCalls: Array<{ url: string; body: Record<string, unknown> }> = []
    let workspaceFetches = 0
    const lateMicroscope = {
      ...makeWorkspace().microscope,
      message: {
        id: 'm204',
        external_id: '204',
        sender_id: null,
        sender_name: 'Гость из архива',
        sender_initials: 'ГИ',
        sent_at: '2025-01-02T09:00:00Z',
        text: '📗 редкая книга. Ёлка',
        reply_count: 0,
        selected: true,
      },
      revision_id: 'rev-204aaaa',
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
          searchCalls.push({ url, body })
          return new Response(JSON.stringify(makeSearchResponse()), { status: 200 })
        }
        if (url.includes('/messages/m204/microscope')) {
          return new Response(JSON.stringify(lateMicroscope), { status: 200 })
        }
        if (url.includes('/api/workspace')) {
          workspaceFetches += 1
          return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
        }
        if (url.includes('/observatory')) {
          return new Response(JSON.stringify(observatoryStub), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1]), { status: 200 })
        }
        return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    const initialWorkspaceFetches = workspaceFetches

    // Typing keystrokes must NOT refetch workspace or send search prematurely.
    fireEvent.change(input, { target: { value: 'ред' } })
    fireEvent.change(input, { target: { value: 'редкая книга' } })
    expect(workspaceFetches).toBe(initialWorkspaceFetches)
    expect(searchCalls).toHaveLength(0)

    // Explicit submit sends POST body (never raw query in URL).
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Гость из архива')).toBeVisible()
    expect(screen.getByText('автор неизвестен')).toBeVisible()
    expect(screen.getByText('редкая книга')).toBeVisible()
    expect(searchCalls).toHaveLength(1)
    expect(searchCalls[0].url).toBe('/api/corpora/c1/archive-search')
    expect(searchCalls[0].body.query).toBe('редкая книга')
    expect(searchCalls[0].body.snapshot_id).toBe('snap-11111111')
    expect(window.location.href).not.toContain('редкая')
    expect(window.location.search).toContain('search_ref=')

    // Clicking the late hit opens it in the microscope.
    fireEvent.click(screen.getByRole('button', { name: 'Открыть источник' }))
    expect(await screen.findByRole('heading', { name: /Разбор реплики № 204/ })).toBeVisible()
  })

  it('answers a word search with words after a search by meaning was left open', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        const body = url.includes('/archive-search/facets')
          ? facetsStub
          : url.includes('/archive-search')
            ? makeSearchResponse()
            : url.includes('/api/workspace')
              ? makeWorkspace()
              : url.includes('/observatory')
                ? observatoryStub
                : url.includes('/api/corpora')
                  ? [corpus1]
                  : makeWorkspace().microscope
        return new Response(JSON.stringify(body), { status: 200 })
      }),
    )
    renderApp()
    fireEvent.click(await screen.findByRole('button', { name: 'Корпусы' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Искать по смыслу' }))
    expect(await screen.findByRole('button', { name: 'По смыслу' })).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Обзор' }))
    fireEvent.change(await screen.findByLabelText('Поиск по архиву'), { target: { value: 'книга' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByRole('button', { name: 'По смыслу' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('supports filters, date validation, and cursor paging bound to one snapshot', async () => {
    const searchBodies: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
          searchBodies.push(body)
          if (!body.cursor) {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  candidate_count: 2,
                  has_more: true,
                  next_cursor: 'cursor-page-2',
                  hits: [
                    makeHit({
                      message_id: 'm10',
                      revision_id: 'rev-10',
                      sender_id: 'p2',
                      sender_name: 'Анна',
                      sender_identity_status: 'resolved',
                      text: 'Первая страница совпадений',
                      match_spans: [],
                    }),
                  ],
                }),
              ),
              { status: 200 },
            )
          }
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                candidate_count: 2,
                has_more: false,
                next_cursor: null,
                hits: [
                  makeHit({
                    message_id: 'm11',
                    revision_id: 'rev-11',
                    sender_id: 'p2',
                    sender_name: 'Анна',
                    sender_identity_status: 'resolved',
                    text: 'Вторая страница совпадений',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    fireEvent.click(await screen.findByRole('button', { name: 'Фильтры' }))
    expect(await screen.findByLabelText('Фильтры поиска по архиву')).toBeVisible()

    // Inverted date shows validation alert and disables Apply.
    fireEvent.change(screen.getByLabelText('Дата начала'), { target: { value: '2025-02-01' } })
    fireEvent.change(screen.getByLabelText('Дата окончания (исключительно)'), {
      target: { value: '2025-01-01' },
    })
    expect(screen.getByText('Дата окончания должна быть позже даты начала.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Применить' })).toBeDisabled()

    // Valid filters + phrase mode + participant + conversation.
    fireEvent.change(screen.getByLabelText('Дата начала'), { target: { value: '2025-01-01' } })
    fireEvent.change(screen.getByLabelText('Дата окончания (исключительно)'), {
      target: { value: '2025-01-05' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Точная фраза' }))
    fireEvent.change(screen.getByLabelText('Фильтр по участнику'), { target: { value: 'p2' } })
    fireEvent.change(screen.getByLabelText('Фильтр по беседе'), { target: { value: 'conv-1' } })
    fireEvent.change(screen.getByLabelText('Поиск по архиву'), { target: { value: 'совпадений' } })
    fireEvent.click(screen.getByRole('button', { name: 'Применить' }))

    expect(await screen.findByText('Первая страница совпадений')).toBeVisible()
    expect(searchBodies[0]).toMatchObject({
      query: 'совпадений',
      mode: 'phrase',
      participant_id: 'p2',
      conversation_id: 'conv-1',
      date_from: '2025-01-01T00:00:00Z',
      date_to_exclusive: '2025-01-05T00:00:00Z',
      snapshot_id: 'snap-11111111',
      cursor: null,
    })

    // Load page 2 using cursor bound to same snapshot.
    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))
    expect(await screen.findByText('Вторая страница совпадений')).toBeVisible()
    expect(screen.getByText('Первая страница совпадений')).toBeVisible()
    expect(searchBodies[1]).toMatchObject({
      cursor: 'cursor-page-2',
      snapshot_id: 'snap-11111111',
    })
  })

  it('distinguishes empty_query, complete zero hits, partial scan-cap + fallback warnings, and unavailable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as { query?: string }
          if (!body.query?.trim()) {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  trace_id: null,
                  status: 'empty_query',
                  candidate_count: 0,
                  hits: [],
                }),
              ),
              { status: 200 },
            )
          }
          if (body.query === 'неттакого') {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  status: 'complete',
                  candidate_count: 0,
                  hits: [],
                }),
              ),
              { status: 200 },
            )
          }
          if (body.query === '🌀') {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  status: 'partial',
                  effective_mode: 'substring_fallback',
                  scan_complete: false,
                  scanned_message_count: 3,
                  candidate_set_complete: false,
                  candidate_count: 0,
                  truncation_reasons: ['scan_cap_reached'],
                  warnings: ['scan_cap_reached', 'no_lexical_terms_substring_fallback'],
                  hits: [],
                }),
              ),
              { status: 200 },
            )
          }
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                status: 'unavailable',
                status_message: 'PostgreSQL search indexes are missing.',
                candidate_count: 0,
                hits: [],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')

    // 1. empty_query
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(
      await screen.findByText('Введите слово или фразу'),
    ).toBeVisible()

    // 2. complete with 0 hits
    fireEvent.change(input, { target: { value: 'неттакого' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(
      await screen.findByText(/это полный ответ для снимка/),
    ).toBeVisible()

    // 3. partial with 0 hits AND substring fallback -> BOTH warnings visible!
    fireEvent.change(input, { target: { value: '🌀' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Неполный просмотр снимка')).toBeVisible()
    expect(
      screen.getByText(/отсутствие совпадений в ограниченном просмотре не доказывает отсутствие/i),
    ).toBeVisible()
    expect(screen.getByText(/достигнут предел сканирования снимка/)).toBeVisible()
    expect(
      screen.getByText(/Лексические термины не выделены — применён точный поиск подстроки/),
    ).toBeVisible()
    expect(
      screen.queryByText(/это полный ответ для снимка/),
    ).not.toBeInTheDocument()

    // 4. unavailable
    fireEvent.change(input, { target: { value: 'индекс' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(
      await screen.findByText('Поиск недоступен для выбранного снимка.'),
    ).toBeVisible()
  })

  it('handles HTTP 409 search_restart_required with explicit restart button', async () => {
    let callCount = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          callCount += 1
          const body = JSON.parse(String(init?.body ?? '{}')) as { cursor?: string | null }
          if (body.cursor === 'stale-cursor') {
            return new Response(
              JSON.stringify({
                detail: {
                  code: 'search_restart_required',
                  message: 'the search candidate set changed; restart the search',
                },
              }),
              { status: 409, headers: { 'Content-Type': 'application/json' } },
            )
          }
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                has_more: callCount === 1,
                next_cursor: callCount === 1 ? 'stale-cursor' : null,
                hits: [
                  makeHit({
                    message_id: `m-${callCount}`,
                    text: callCount === 1 ? 'Старый результат' : 'Обновлённый результат',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'книга' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Старый результат')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))
    expect(await screen.findByText('Требуется перезапуск поиска')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: /Начать поиск заново/ }))
    expect(await screen.findByText('Обновлённый результат')).toBeVisible()
    expect(screen.queryByText('Требуется перезапуск поиска')).not.toBeInTheDocument()
  })

  it('ignores a slow stale response that arrives after a faster replacement', async () => {
    let resolveSlow!: (response: Response) => void
    const slowPromise = new Promise<Response>((resolve) => {
      resolveSlow = resolve
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as { query?: string }
          if (body.query === 'медленный') {
            return slowPromise
          }
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                hits: [
                  makeHit({
                    message_id: 'm-fast',
                    text: 'Быстрый актуальный результат',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'медленный' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))

    fireEvent.change(input, { target: { value: 'быстрый' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Быстрый актуальный результат')).toBeVisible()

    // Now resolve the slow earlier request late; it must NEVER overwrite newer results!
    await act(async () => {
      resolveSlow(
        new Response(
          JSON.stringify(
            makeSearchResponse({
              hits: [
                makeHit({
                  message_id: 'm-slow',
                  text: 'Устаревший медленный результат',
                  match_spans: [],
                }),
              ],
            }),
          ),
          { status: 200 },
        ),
      )
      await Promise.resolve()
    })

    expect(screen.getByText('Быстрый актуальный результат')).toBeVisible()
    expect(screen.queryByText('Устаревший медленный результат')).not.toBeInTheDocument()
  })

  it('clears query, filters, and results when switching corpus', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                hits: [
                  makeHit({
                    message_id: 'm-c1',
                    text: 'Хит первого корпуса',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/api/workspace?corpus_id=c2')) {
          return new Response(JSON.stringify(makeWorkspace(corpus2, 'snap-22222222')), {
            status: 200,
          })
        }
        if (url.includes('/observatory')) {
          return new Response(JSON.stringify(observatoryStub), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1, corpus2]), { status: 200 })
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        }
        return new Response(JSON.stringify(makeWorkspace(corpus1, 'snap-11111111')), {
          status: 200,
        })
      }),
    )

    renderApp()
    const input = (await screen.findByLabelText('Поиск по архиву')) as HTMLInputElement
    fireEvent.change(input, { target: { value: 'хит' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Хит первого корпуса')).toBeVisible()

    // Switch corpus to c2.
    fireEvent.change(screen.getByLabelText('Корпус'), { target: { value: 'c2' } })
    await waitFor(async () => {
      const freshInput = (await screen.findByLabelText('Поиск по архиву')) as HTMLInputElement
      expect(freshInput.value).toBe('')
    })
    expect(screen.queryByText('Хит первого корпуса')).not.toBeInTheDocument()
    expect(window.location.search).not.toContain('search_ref=')
  })

  it('preserves selected hit, filters, and page count across Back without raw query in URL and clears unselected state', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as {
            query?: string
            cursor?: string | null
          }
          if (body.query === 'секрет-альфа' && !body.cursor) {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  candidate_count: 2,
                  has_more: true,
                  next_cursor: 'alpha-p2',
                  hits: [
                    makeHit({
                      message_id: 'm-101',
                      revision_id: 'rev-a1',
                      text: 'Результат альфа 1',
                      match_spans: [],
                    }),
                  ],
                }),
              ),
              { status: 200 },
            )
          }
          if (body.query === 'секрет-альфа' && body.cursor === 'alpha-p2') {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  candidate_count: 2,
                  has_more: false,
                  next_cursor: null,
                  hits: [
                    makeHit({
                      message_id: 'm-102',
                      revision_id: 'rev-a2',
                      text: 'Результат альфа 2',
                      match_spans: [],
                    }),
                  ],
                }),
              ),
              { status: 200 },
            )
          }
          if (body.query === 'секрет-гамма') {
            return new Response(
              JSON.stringify(
                makeSearchResponse({
                  hits: [
                    makeHit({
                      message_id: 'm-gamma',
                      revision_id: 'rev-g1',
                      text: 'Результат гамма',
                      match_spans: [],
                    }),
                  ],
                }),
              ),
              { status: 200 },
            )
          }
          // Beta includes the workspace default message m1 to test unselected empty-state rendering.
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                hits: [
                  makeHit({
                    message_id: 'm1',
                    revision_id: 'rev-m1',
                    text: 'Результат бета (m1)',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = (await screen.findByLabelText('Поиск по архиву')) as HTMLInputElement

    // Search alpha with phrase filter, paginate to page 2, and select second hit.
    fireEvent.click(screen.getByRole('button', { name: 'Фильтры' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Точная фраза' }))
    fireEvent.change(input, { target: { value: 'секрет-альфа' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Результат альфа 1')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))
    expect(await screen.findByText('Результат альфа 2')).toBeVisible()
    openHit('Результат альфа 2')

    const alphaUrl = window.location.href
    expect(alphaUrl).toContain('search_ref=')
    expect(alphaUrl).not.toContain('секрет')
    expect(alphaUrl).not.toContain('alpha')

    // Search beta (leave unselected — even though it contains default message m1).
    fireEvent.click(screen.getByRole('button', { name: 'Формы слов' }))
    fireEvent.change(input, { target: { value: 'секрет-бета' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Результат бета (m1)')).toBeVisible()
    expect(row('Результат бета (m1)')).not.toHaveAttribute('aria-current')
    const betaUrl = window.location.href

    // Search gamma and select its hit.
    fireEvent.change(input, { target: { value: 'секрет-гамма' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Результат гамма')).toBeVisible()
    openHit('Результат гамма')
    expect(row('Результат гамма')).toHaveAttribute('aria-current', 'true')

    // Back to unselected beta -> clears gamma selection and does NOT falsely select default m1!
    act(() => {
      window.history.replaceState({}, '', betaUrl)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByText('Результат бета (m1)')).toBeVisible()
    expect(row('Результат бета (m1)')).not.toHaveAttribute('aria-current')

    // Simulate Back to alphaUrl -> restores query, phrase mode, page 2, AND exact selected hit!
    act(() => {
      window.history.replaceState({}, '', alphaUrl)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByText('Результат альфа 2')).toBeVisible()
    expect(input.value).toBe('секрет-альфа')
    expect(screen.getByRole('button', { name: 'Точная фраза' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('Страниц загружено').nextSibling).toHaveTextContent('2')
    expect(row('Результат альфа 2')).toHaveAttribute('aria-current', 'true')
    expect(row('Результат альфа 1')).not.toHaveAttribute('aria-current')

    // Simulate Back to an evicted/unknown search_ref -> clears stale results and displays notice.
    act(() => {
      window.history.replaceState({}, '', '/?search_ref=evicted-ref-999')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(
      await screen.findByText(/Сохранённая страница поиска устарела/),
    ).toBeVisible()
    expect(screen.queryByText('Результат альфа 2')).not.toBeInTheDocument()
  })

  it('cancels in-flight search when navigating Back to a URL without search_ref', async () => {
    let resolveSlow!: (response: Response) => void
    const slowPromise = new Promise<Response>((resolve) => {
      resolveSlow = resolve
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as { query?: string }
          if (body.query === 'медленный-после-назад') return slowPromise
          return new Response(JSON.stringify(makeSearchResponse()), { status: 200 })
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'медленный-после-назад' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))

    // Press Back to root URL without search_ref BEFORE the slow search resolves.
    act(() => {
      window.history.replaceState({}, '', '/')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    await act(async () => {
      resolveSlow(
        new Response(
          JSON.stringify(
            makeSearchResponse({
              hits: [
                makeHit({
                  message_id: 'm-ghost',
                  text: 'Призрак после Назад',
                  match_spans: [],
                }),
              ],
            }),
          ),
          { status: 200 },
        ),
      )
      await Promise.resolve()
    })

    expect(window.location.search).not.toContain('search_ref=')
    expect(screen.queryByText('Призрак после Назад')).not.toBeInTheDocument()
  })

  it('paginates with committed query/filters rather than unsubmitted draft edits and preserves in-flight selection', async () => {
    const searchBodies: Array<Record<string, unknown>> = []
    let resolvePage2!: (response: Response) => void
    const page2Promise = new Promise<Response>((resolve) => {
      resolvePage2 = resolve
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
          searchBodies.push(body)
          if (body.cursor === 'cursor-p2') return page2Promise
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                candidate_count: 3,
                has_more: true,
                next_cursor: 'cursor-p2',
                hits: [
                  makeHit({ message_id: 'm-x', revision_id: 'rev-x', text: 'Хит X', match_spans: [] }),
                  makeHit({ message_id: 'm-y', revision_id: 'rev-y', text: 'Хит Y', match_spans: [] }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    fireEvent.click(screen.getByRole('button', { name: 'Фильтры' }))
    fireEvent.change(input, { target: { value: 'книга' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(await screen.findByText('Хит X')).toBeVisible()

    // Select X, edit input & participant WITHOUT submitting, then click Load More.
    openHit('Хит X')
    fireEvent.change(input, { target: { value: 'музыка-черновик' } })
    fireEvent.change(screen.getByLabelText('Фильтр по участнику'), { target: { value: 'p2' } })
    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))

    // While page 2 is in flight, select Y!
    openHit('Хит Y')
    await act(async () => {
      resolvePage2(
        new Response(
          JSON.stringify(
            makeSearchResponse({
              candidate_count: 3,
              has_more: false,
              next_cursor: null,
              hits: [
                makeHit({ message_id: 'm-z', revision_id: 'rev-z', text: 'Хит Z', match_spans: [] }),
              ],
            }),
          ),
          { status: 200 },
        ),
      )
      await Promise.resolve()
    })
    expect(await screen.findByText('Хит Z')).toBeVisible()

    // Pagination request MUST carry committed query ('книга') and participant (null), NOT draft!
    expect(searchBodies[1]).toMatchObject({
      query: 'книга',
      participant_id: null,
      cursor: 'cursor-p2',
    })

    // Navigating away and Back restores live selection Y (not stale X)!
    const pagedUrl = window.location.href
    act(() => {
      window.history.replaceState({}, '', '/')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    act(() => {
      window.history.replaceState({}, '', pagedUrl)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByText('Хит Y')).toBeVisible()
    expect(row('Хит Y')).toHaveAttribute('aria-current', 'true')
    expect(row('Хит X')).not.toHaveAttribute('aria-current')
  })

  it('keeps restored historical snapshot pinned when applying filters and surfaces microscope revision mismatch', async () => {
    const searchBodies: Array<Record<string, unknown>> = []
    const s2Microscope = {
      ...makeWorkspace(corpus1, 'snap-22222222').microscope,
      message: {
        id: 'm204',
        external_id: '204',
        sender_id: 'p1',
        sender_name: 'Иван',
        sender_initials: 'И',
        sent_at: '2025-01-02T09:00:00Z',
        text: 'Отредактированный текст в S2',
        reply_count: 0,
        selected: true,
      },
      revision_id: 'rev-s2-new',
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify({ ...facetsStub, snapshot_id: 'snap-11111111' }), {
            status: 200,
          })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
          searchBodies.push(body)
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                snapshot_id: String(body.snapshot_id ?? 'snap-11111111'),
                hits: [
                  makeHit({
                    message_id: 'm204',
                    revision_id: 'rev-s1-old',
                    text: 'Исходный текст в S1',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/messages/m204/microscope')) {
          return new Response(JSON.stringify(s2Microscope), { status: 200 })
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/microscope')) return new Response(JSON.stringify(s2Microscope), { status: 200 })
        // Workspace has moved on to S2!
        return new Response(JSON.stringify(makeWorkspace(corpus1, 'snap-22222222')), { status: 200 })
      }),
    )

    // Pre-seed a historical S1 search session and navigate to it via popstate.
    const { saveSearchSessionRecord } = await import('../archiveSearchState')
    saveSearchSessionRecord({
      refId: 'sr-hist-s1',
      corpusId: 'c1',
      snapshotId: 'snap-11111111',
      query: 'исходный',
      filters: {
        mode: 'phrase',
        participantId: '',
        conversationId: '',
        dateFrom: '',
        dateToExclusive: '',
      },
      hits: [
        makeHit({
          message_id: 'm204',
          revision_id: 'rev-s1-old',
          text: 'Исходный текст в S1',
          match_spans: [],
        }),
      ],
      response: makeSearchResponse({ snapshot_id: 'snap-11111111' }),
      pageCount: 1,
      selectedMessageId: 'm204',
      selectedRevisionId: 'rev-s1-old',
    })

    renderApp()
    await screen.findByLabelText('Поиск по архиву')
    act(() => {
      window.history.replaceState({}, '', '/?search_ref=sr-hist-s1')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })

    // Historical snapshot banner and revision-mismatch alert are both visible.
    expect(await screen.findByText(/Закреплён исторический снимок snap-111/)).toBeVisible()
    expect(
      await screen.findByText(/Историческая ревизия отличается от последнего разбора/),
    ).toBeVisible()

    // Applying a filter stays pinned on S1 rather than silently jumping to S2!
    fireEvent.click(screen.getByRole('button', { name: 'Фильтры' }))
    fireEvent.change(await screen.findByLabelText('Фильтр по участнику'), {
      target: { value: 'p1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Применить' }))
    await waitFor(() => expect(searchBodies).toHaveLength(1))
    expect(searchBodies[0].snapshot_id).toBe('snap-11111111')

    // Explicitly switching to latest snapshot searches S2.
    fireEvent.click(screen.getByRole('button', { name: 'Искать в новом снимке' }))
    await waitFor(() => expect(searchBodies).toHaveLength(2))
    expect(searchBodies[1].snapshot_id).toBe('snap-22222222')
  })

  it('retains S1 snapshot if switching to S2 fails or returns unavailable, resets cleanly on Back to /, and cancels search on close', async () => {
    const searchBodies: Array<Record<string, unknown>> = []
    let s2SwitchAttempt = 0
    let resolveClosedSlow!: (response: Response) => void
    const closedSlowPromise = new Promise<Response>((resolve) => {
      resolveClosedSlow = resolve
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify({ ...facetsStub, snapshot_id: 'snap-11111111' }), {
            status: 200,
          })
        }
        if (url.includes('/archive-search')) {
          const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
          searchBodies.push(body)
          if (body.query === 'медленный-закрытый') return closedSlowPromise
          if (body.snapshot_id === 'snap-22222222') {
            s2SwitchAttempt += 1
            if (s2SwitchAttempt === 1) {
              return new Response('temporary S2 error', { status: 500 })
            }
            if (s2SwitchAttempt === 2) {
              return new Response(
                JSON.stringify(
                  makeSearchResponse({
                    snapshot_id: 'snap-22222222',
                    status: 'unavailable',
                    status_message: 'Indexes not ready on S2.',
                    candidate_count: 0,
                    hits: [],
                  }),
                ),
                { status: 200 },
              )
            }
          }
          return new Response(
            JSON.stringify(
              makeSearchResponse({
                snapshot_id: String(body.snapshot_id ?? 'snap-11111111'),
                has_more: !body.cursor,
                next_cursor: body.cursor ? null : 's1-cursor-2',
                hits: [
                  makeHit({
                    message_id: body.cursor ? 'm205' : 'm204',
                    revision_id: body.cursor ? 'rev-205' : 'rev-s1-old',
                    text: body.cursor ? 'Страница 2 в S1' : 'Исходный текст в S1',
                    match_spans: [],
                  }),
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace(corpus1, 'snap-22222222')), { status: 200 })
      }),
    )

    const { saveSearchSessionRecord } = await import('../archiveSearchState')
    saveSearchSessionRecord({
      refId: 'sr-hist-fail-s2',
      corpusId: 'c1',
      snapshotId: 'snap-11111111',
      query: 'исходный',
      filters: {
        mode: 'lexical',
        participantId: '',
        conversationId: '',
        dateFrom: '',
        dateToExclusive: '',
      },
      hits: [
        makeHit({
          message_id: 'm204',
          revision_id: 'rev-s1-old',
          text: 'Исходный текст в S1',
          match_spans: [],
        }),
      ],
      response: makeSearchResponse({
        snapshot_id: 'snap-11111111',
        has_more: true,
        next_cursor: 's1-cursor-2',
      }),
      pageCount: 1,
      selectedMessageId: '',
      selectedRevisionId: '',
    })

    renderApp()
    await screen.findByLabelText('Поиск по архиву')
    act(() => {
      window.history.replaceState({}, '', '/?search_ref=sr-hist-fail-s2')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByText('Исходный текст в S1')).toBeVisible()

    // 1a. Failed HTTP 500 switch to S2 leaves S1 intact.
    fireEvent.click(screen.getByRole('button', { name: 'Искать в новом снимке' }))
    expect(await screen.findByText(/Ошибка поиска/)).toBeVisible()
    expect(screen.getByText('Исходный текст в S1')).toBeVisible()

    // 1b. HTTP 200 status='unavailable' switch to S2 ALSO preserves S1 results, facets & pagination!
    fireEvent.click(screen.getByRole('button', { name: 'Искать в новом снимке' }))
    expect(await screen.findByText(/Indexes not ready on S2/)).toBeVisible()
    expect(screen.getByText('Исходный текст в S1')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /Показать ещё/ }))
    expect(await screen.findByText('Страница 2 в S1')).toBeVisible()
    expect(searchBodies[2]).toMatchObject({
      snapshot_id: 'snap-11111111',
      cursor: 's1-cursor-2',
    })

    // 2. Back to '/' wipes S1 hits/query/snapshot so reopening Filters never resurrects S1!
    act(() => {
      window.history.replaceState({}, '', '/')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    fireEvent.click(screen.getByRole('button', { name: 'Фильтры' }))
    expect(screen.queryByText('Исходный текст в S1')).not.toBeInTheDocument()
    expect(screen.queryByText(/Закреплён исторический снимок/)).not.toBeInTheDocument()

    // 3. Closing search via "К ленте переписки" cancels an in-flight slow request cleanly.
    const input = screen.getByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'медленный-закрытый' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    fireEvent.click(screen.getByRole('button', { name: 'К ленте' }))
    await act(async () => {
      resolveClosedSlow(
        new Response(
          JSON.stringify(
            makeSearchResponse({
              hits: [
                makeHit({
                  message_id: 'm-closed-ghost',
                  text: 'Не должен появиться после закрытия',
                  match_spans: [],
                }),
              ],
            }),
          ),
          { status: 200 },
        ),
      )
      await Promise.resolve()
    })
    expect(window.location.search).not.toContain('search_ref=')
    expect(screen.queryByText('Не должен появиться после закрытия')).not.toBeInTheDocument()
  })

  it('focuses the archive search input on Cmd+K / Ctrl+K', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/microscope')) return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatoryStub), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    expect(document.activeElement).not.toBe(input)
    fireEvent.keyDown(window, { key: 'k', metaKey: true })
    expect(document.activeElement).toBe(input)
  })

  it('shows how much the local model has read, starts reading, and searches by meaning with it', async () => {
    let indexTriggered = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = (init?.method ?? 'GET').toUpperCase()
        if (url.includes('/embeddings/status')) {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              snapshot_id: 'snap-11111111',
              configured: true,
              privacy_mode: 'LOCAL_ONLY',
              backend: 'pgvector',
              model: 'bge-m3',
              model_revision: 'local',
              context_version: 'ctx-turn-v1',
              indexed_turns: indexTriggered ? 204 : 0,
              total_turns: 204,
              complete: indexTriggered,
              reranker_configured: true,
              reranker_model: 'BAAI/bge-reranker-v2-m3',
              latest_job: indexTriggered
                ? {
                    id: 'job-1',
                    corpus_id: 'c1',
                    snapshot_id: 'snap-11111111',
                    model: 'bge-m3',
                    model_revision: 'local',
                    context_version: 'ctx-turn-v1',
                    status: 'completed',
                    backend: 'pgvector',
                    total_turns: 204,
                    processed_turns: 204,
                    indexed_new: 204,
                    already_present: 0,
                    dimensions: 1024,
                    last_message_id: 'm1',
                    error: null,
                    created_at: '2025-01-01T00:00:00Z',
                    updated_at: '2025-01-01T00:01:00Z',
                    completed_at: '2025-01-01T00:01:00Z',
                  }
                : null,
            }),
            { status: 200 },
          )
        }
        if (url.includes('/embeddings/index') && method === 'POST') {
          indexTriggered = true
          return new Response(
            JSON.stringify({
              id: 'job-1',
              corpus_id: 'c1',
              snapshot_id: 'snap-11111111',
              model: 'bge-m3',
              model_revision: 'local',
              context_version: 'ctx-turn-v1',
              status: 'completed',
              backend: 'pgvector',
              total_turns: 204,
              processed_turns: 204,
              indexed_new: 204,
              already_present: 0,
              dimensions: 1024,
              last_message_id: 'm1',
              error: null,
              created_at: '2025-01-01T00:00:00Z',
              updated_at: '2025-01-01T00:01:00Z',
              completed_at: '2025-01-01T00:01:00Z',
            }),
            { status: 202 },
          )
        }
        if (url.includes('/semantic-search') && method === 'POST') {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              snapshot_id: 'snap-11111111',
              query: 'выгорание',
              query_lemmas: ['выгорание'],
              method: 'local_contextual_dense:bge-m3+rerank:BAAI/bge-reranker-v2-m3',
              privacy_mode: 'LOCAL_ONLY',
              scanned_messages: 204,
              indexed_messages: 204,
              truncated: false,
              dense_backend: 'pgvector',
              dense_coverage: 1,
              partial_index: false,
              reranker_model: 'BAAI/bge-reranker-v2-m3',
              hits: [
                {
                  message_id: 'm-sem-1',
                  revision_id: 'rev-sem-1',
                  snapshot_id: 'snap-11111111',
                  external_id: '42',
                  conversation_id: 'conv-1',
                  conversation_title: 'Основной чат',
                  sender_id: 'p1',
                  sender_name: 'Анна',
                  sender_identity_status: 'resolved',
                  sent_at: '2025-01-05T10:00:00Z',
                  text: 'Все уже до ручки дошли от этих споров.',
                  score: 0.96,
                  matched_lemmas: [],
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/archive-search/facets')) {
          return new Response(JSON.stringify(facetsStub), { status: 200 })
        }
        if (url.includes('/archive-search')) {
          return new Response(JSON.stringify(makeSearchResponse()), { status: 200 })
        }
        if (url.includes('/api/workspace')) {
          return new Response(JSON.stringify(makeWorkspace()), { status: 200 })
        }
        if (url.includes('/observatory')) {
          return new Response(JSON.stringify(observatoryStub), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1]), { status: 200 })
        }
        return new Response(JSON.stringify(makeWorkspace().microscope), { status: 200 })
      }),
    )

    renderApp()
    const input = await screen.findByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'тест' } })
    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    fireEvent.click(await screen.findByRole('button', { name: 'По смыслу' }))

    const model = await screen.findByRole('region', { name: 'Локальная модель' })
    expect(model).toHaveTextContent('Модель bge-m3 прочитала 0 из 204 реплик.')
    expect(model).toHaveTextContent('Порядок уточняет BAAI/bge-reranker-v2-m3.')

    fireEvent.click(screen.getByRole('button', { name: 'Прочитать архив моделью' }))
    await waitFor(() => expect(model).toHaveTextContent('Модель bge-m3 прочитала весь архив: 204 реплики.'))
    expect(screen.getByText(/найдёт и мысль, сказанную другими словами/)).toBeVisible()

    fireEvent.change(screen.getByLabelText('Тема или мысль'), { target: { value: 'выгорание' } })
    fireEvent.click(screen.getByRole('button', { name: 'Искать по смыслу' }))
    expect(
      (await screen.findAllByText('Все уже до ручки дошли от этих споров.')).length,
    ).toBeGreaterThan(0)
    // A place in the list is not a measure of closeness, so no percentages appear.
    expect(screen.queryByText(/96 %/)).toBeNull()
    expect(screen.queryByText('Порог 6 %')).toBeNull()
  })
})
