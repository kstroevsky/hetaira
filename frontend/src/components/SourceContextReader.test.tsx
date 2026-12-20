import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import type { ScopedSource } from '../api/types'
import { clearSearchSessionRecords } from '../archiveSearchState'
import {
  buildSourceDeepLinkHref,
  readSourceDeepLinkFromLocation,
} from '../sourceLinkState'

const corpus1 = {
  id: 'c1',
  name: 'Архив команды',
  language: 'ru',
  source_type: 'telegram',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2025-01-01T00:00:00Z',
}

const workspaceS2 = {
  corpus: corpus1,
  messages: [
    {
      id: 'm1',
      external_id: '1',
      sender_id: 'p1',
      sender_name: 'Иван',
      sender_initials: 'И',
      sent_at: '2025-01-01T09:00:00Z',
      text: 'Новое состояние S2',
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
      text: 'Микроскоп S2 (актуальная ревизия)',
      reply_count: 0,
      selected: true,
    },
    snapshot_id: 'snap-latest2',
    revision_id: 'rev-s2-m1',
    text_hash: 'f'.repeat(64),
    sections: [],
    evidence_chain: [],
    supporting_cases: [],
    counterexamples: [],
  },
  run: null,
  overview: {
    message_count: 5,
    participant_count: 2,
    validated_language: true,
    epistemic_levels: ['L0'],
    snapshot_id: 'snap-latest2',
    snapshot_manifest_hash: 'manifestlatest222222',
  },
}

function makeScopedSource(overrides: Partial<ScopedSource> = {}): ScopedSource {
  return {
    corpus_id: 'c1',
    snapshot_id: 'snap-old1111',
    snapshot_manifest_hash: 'manifestold111111111',
    is_latest_snapshot: false,
    latest_snapshot_id: 'snap-latest2',
    newer_revision_exists: true,
    conversation_id: 'conv-1',
    conversation_title: 'Основной чат',
    conversation_platform: 'telegram',
    anchor: {
      message_id: 'm204',
      external_id: '204',
      revision_id: 'rev-s1-204',
      revision_number: 1,
      revision_kind: 'original',
      conversation_id: 'conv-1',
      sender_id: null,
      sender_name: 'Гость из архива',
      sender_initials: 'ГИ',
      sender_identity_status: 'unresolved',
      sent_at: '2025-01-02T09:01:00Z',
      text: '📗 Редкая цитата. Ёлка\nВажная оговорка.',
      text_hash: 'a'.repeat(64),
      reply_to_external_id: '203',
    },
    selected_span: {
      start_codepoint: 17,
      end_codepoint: 21,
      // '📗' occupies 2 UTF-16 units so 'Ёлка' starts at 18..22 in UTF-16!
      start_utf16: 18,
      end_utf16: 22,
      exact_text: 'Ёлка',
      exact_text_hash: 'b'.repeat(64),
      hash_algorithm: 'sha256-utf8-stored-revision-v1',
      verified: true,
    },
    reply_target_status: 'resolved_in_snapshot',
    reply_target_external_id: '203',
    reply_target: {
      message_id: 'm203',
      external_id: '203',
      revision_id: 'rev-s1-203',
      revision_number: 1,
      revision_kind: 'original',
      conversation_id: 'conv-1',
      sender_id: 'p1',
      sender_name: 'Иван',
      sender_initials: 'И',
      sender_identity_status: 'resolved',
      sent_at: '2025-01-02T09:00:00Z',
      text: 'Исходный вопрос до правки.',
      text_hash: 'c'.repeat(64),
      reply_to_external_id: null,
    },
    neighbors_before: [
      {
        message_id: 'm203',
        external_id: '203',
        revision_id: 'rev-s1-203',
        revision_number: 1,
        revision_kind: 'original',
        conversation_id: 'conv-1',
        sender_id: 'p1',
        sender_name: 'Иван',
        sender_initials: 'И',
        sender_identity_status: 'resolved',
        sent_at: '2025-01-02T09:00:00Z',
        text: 'Исходный вопрос до правки.',
        text_hash: 'c'.repeat(64),
        reply_to_external_id: null,
      },
    ],
    neighbors_after: [
      {
        message_id: 'm205',
        external_id: '205',
        revision_id: 'rev-s1-205',
        revision_number: 1,
        revision_kind: 'original',
        conversation_id: 'conv-1',
        sender_id: null,
        sender_name: 'Система',
        sender_initials: 'С',
        sender_identity_status: 'service',
        sent_at: '2025-01-02T09:02:00Z',
        text: 'Следующая реплика соседа.',
        text_hash: 'd'.repeat(64),
        reply_to_external_id: null,
      },
    ],
    provenance: {
      fidelity_level: 'stored_normalized_revision',
      normalization_applied: 'NFC + LF line endings',
      raw_export_verified: false,
      edited_at: null,
      source_artifact_id: 'art-src-1',
      source_artifact_name: 'telegram.json',
      source_artifact_sha256: 'e'.repeat(64),
      source_artifact_media_type: 'application/json',
    },
    proposed_links: [],
    ...overrides,
  }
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

describe('P0.2 scoped exact-source reader & fresh-session deep links', () => {
  it('parses and builds deep-link URLs cleanly without leaking raw query parameters', () => {
    window.history.replaceState(
      {},
      '',
      '/?q=secret&search_ref=sr-1&corpus=c1&snapshot=snap1&message=m2&revision=r2&start=2&end=6&span_hash=' +
        'a'.repeat(64),
    )
    const parsed = readSourceDeepLinkFromLocation()
    expect(parsed).toEqual({
      corpusId: 'c1',
      snapshotId: 'snap1',
      messageId: 'm2',
      revisionId: 'r2',
      startCodepoint: 2,
      endCodepoint: 6,
      spanHash: 'a'.repeat(64),
    })
    const href = buildSourceDeepLinkHref(parsed!)
    // Default shareable link strips session-local search_ref and raw query params.
    expect(href).not.toContain('search_ref=')
    expect(href).not.toContain('q=secret')
    expect(href).toContain('revision=r2')
    const inSessionHref = buildSourceDeepLinkHref(parsed!, { includeSearchRef: true })
    expect(inSessionHref).toContain('search_ref=sr-1')

    // Malformed / inverted / partial / orphan-hash span params are refused, never silently stripped.
    window.history.replaceState(
      {},
      '',
      '/?corpus=c1&snapshot=snap1&message=m2&start=21&end=17&span_hash=' + 'a'.repeat(64),
    )
    expect(readSourceDeepLinkFromLocation()?.invalidSpanReason).toBeTruthy()

    window.history.replaceState({}, '', '/?corpus=c1&snapshot=snap1&message=m2&span_hash=0000')
    expect(readSourceDeepLinkFromLocation()?.invalidSpanReason).toBeTruthy()
  })

  it('opens an old-snapshot deep link from a fresh session with exact emoji UTF-16 highlight, neighbors, reply target, and pinned microscope', async () => {
    const requestedUrls: string[] = []
    const s1Microscope = {
      ...workspaceS2.microscope,
      snapshot_id: 'snap-old1111',
      revision_id: 'rev-s1-204',
      message: {
        id: 'm204',
        external_id: '204',
        sender_id: null,
        sender_name: 'Гость из архива',
        sender_initials: 'ГИ',
        sent_at: '2025-01-02T09:01:00Z',
        text: '📗 Редкая цитата. Ёлка\nВажная оговорка.',
        reply_count: 0,
        selected: true,
      },
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        if (url.includes('/snapshots/snap-old1111/messages/m204/source')) {
          return new Response(JSON.stringify(makeScopedSource()), { status: 200 })
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/microscope')) {
          return new Response(JSON.stringify(s1Microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1]), { status: 200 })
        }
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    // Fresh browser session opens directly at the exact deep-link URL!
    window.history.replaceState(
      {},
      '',
      `/?corpus=c1&snapshot=snap-old1111&message=m204&revision=rev-s1-204&start=17&end=21&span_hash=${'b'.repeat(64)}`,
    )

    renderApp()

    const reader = await screen.findByLabelText('Точный источник и контекст')
    expect(reader).toBeVisible()
    const mark = reader.querySelector('mark.source-span-mark')
    expect(mark).not.toBeNull()
    expect(mark?.textContent).toBe('Ёлка')
    expect(screen.getByText('неустановленный отправитель')).toBeVisible()
    expect(screen.getByText(/после этого снимка сообщение редактировалось/)).toBeVisible()
    expect(screen.getByText(/Фрагмент и SHA-256 подтверждены сервером \[17\.\.21\]/)).toBeVisible()
    expect(screen.getByLabelText('Исходное сообщение ответа')).toHaveTextContent(
      'Исходный вопрос до правки.',
    )
    expect(screen.getByText('Следующая реплика соседа.')).toBeVisible()
    expect(screen.getByText('ID: 204')).toBeVisible()

    // Verified snapshot-scoped API routes were invoked with exact revision & span hash.
    expect(
      requestedUrls.some(
        (u) =>
          u.includes('/api/corpora/c1/snapshots/snap-old1111/messages/m204/source') &&
          u.includes('revision_id=rev-s1-204') &&
          u.includes(`span_hash=${'b'.repeat(64)}`),
      ),
    ).toBe(true)
    expect(
      requestedUrls.some(
        (u) =>
          u.includes('/api/corpora/c1/snapshots/snap-old1111/messages/m204/microscope') &&
          u.includes('revision_id=rev-s1-204'),
      ),
    ).toBe(true)
  })

  it('displays explicit missing-reply-target notice and refuses HTTP 409 revision mismatch cleanly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/messages/m-missing-reply/source')) {
          return new Response(
            JSON.stringify(
              makeScopedSource({
                reply_target_status: 'missing_in_snapshot',
                reply_target_external_id: '999',
                reply_target: null,
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/messages/m-stale/source') || url.includes('/messages/m-stale/microscope')) {
          return new Response(
            JSON.stringify({
              detail: {
                code: 'revision_snapshot_mismatch',
                message: 'refusing to fall forward stale revision',
              },
            }),
            { status: 409, headers: { 'Content-Type': 'application/json' } },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    window.history.replaceState(
      {},
      '',
      '/?corpus=c1&snapshot=snap-old1111&message=m-missing-reply',
    )
    renderApp()
    expect(
      await screen.findByText(/Исходное сообщение ответа \(ID 999\) отсутствует в выбранном снимке/),
    ).toBeVisible()

    // Navigate to stale revision -> displays refusal error cleanly and MUST NOT fall forward to S2 microscope!
    act(() => {
      window.history.replaceState(
        {},
        '',
        '/?corpus=c1&snapshot=snap-latest2&message=m-stale&revision=rev-s1-old',
      )
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByText('Не удалось открыть точную ссылку')).toBeVisible()
    expect(screen.getAllByText(/refusing to fall forward stale revision/).length).toBeGreaterThan(0)
    expect(screen.queryByText('Микроскоп S2 (актуальная ревизия)')).not.toBeInTheDocument()

    // Closing the failed 409 deep link clears the error and restores live workspace microscope cleanly.
    fireEvent.click(screen.getByRole('button', { name: /Закрыть контекст/ }))
    expect(await screen.findByText('Микроскоп S2 (актуальная ревизия)')).toBeVisible()
    expect(screen.queryByText(/refusing to fall forward stale revision/)).not.toBeInTheDocument()
  })

  it('refuses invalid span URLs locally without fetching unscoped source, and hides review buttons for shared candidate-set annotations', async () => {
    let sourceCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/source')) {
          sourceCalls += 1
          return new Response(
            JSON.stringify(
              makeScopedSource({
                proposed_links: [
                  {
                    relation_id: 'rel-shared-1',
                    annotation_id: 'ann-shared',
                    relation_type: 'RESPONDS_TO',
                    scoring_method: 'lexical-cosine-ru@0.1.0',
                    confidence: 0.55,
                    status: 'provisional',
                    review_scope: 'shared_candidate_set',
                    reviewable: false,
                    target: makeScopedSource().reply_target!,
                    reviews: [],
                  },
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    // 1. Inverted span URL is refused locally without calling /source or falling forward to S2!
    window.history.replaceState(
      {},
      '',
      '/?corpus=c1&snapshot=snap-old1111&message=m204&start=21&end=17',
    )
    renderApp()
    expect(await screen.findByText(/некорректные координаты фрагмента/)).toBeVisible()
    expect(sourceCalls).toBe(0)
    expect(screen.queryByText('Микроскоп S2 (актуальная ревизия)')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Скопировать точную ссылку' })).toBeDisabled()

    // 2. Shared candidate-set link displays notice instead of misleading per-link review buttons.
    act(() => {
      window.history.replaceState(
        {},
        '',
        '/?corpus=c1&snapshot=snap-old1111&message=m204&revision=rev-s1-204',
      )
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByText(/общий набор кандидатов/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Отклонить' })).not.toBeInTheDocument()
  })

  it('closes historical S1 context cleanly without falling forward S1 message to latest S2 microscope', async () => {
    const requestedMicroscopeUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/microscope')) requestedMicroscopeUrls.push(url)
        if (url.includes('/snapshots/snap-old1111/messages/m204/source')) {
          return new Response(JSON.stringify(makeScopedSource()), { status: 200 })
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/microscope')) {
          return new Response(
            JSON.stringify({
              ...workspaceS2.microscope,
              snapshot_id: 'snap-old1111',
              revision_id: 'rev-s1-204',
              message: { ...workspaceS2.microscope.message, id: 'm204', text: 'Текст S1' },
            }),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?corpus=c1&snapshot=snap-old1111&message=m204')
    renderApp()
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Закрыть контекст' }))
    await waitFor(() =>
      expect(screen.queryByLabelText('Точный источник и контекст')).not.toBeInTheDocument(),
    )
    // Closing S1 deep link must NEVER issue unscoped /api/messages/m204/microscope!
    expect(
      requestedMicroscopeUrls.some((url) => url === '/api/messages/m204/microscope'),
    ).toBe(false)
  })

  it('supports append-only rejection of proposed links while preserving source intact', async () => {
    let rejected = false
    const reviewCalls: Array<{ url: string; body: Record<string, unknown> }> = []

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/api/annotations/ann-link-1/reviews')) {
          rejected = true
          reviewCalls.push({
            url,
            body: JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>,
          })
          return new Response(JSON.stringify({ id: 'rev-1', decision: 'rejected' }), {
            status: 200,
          })
        }
        if (url.includes('/messages/m204/source')) {
          return new Response(
            JSON.stringify(
              makeScopedSource({
                proposed_links: [
                  {
                    relation_id: 'rel-1',
                    annotation_id: 'ann-link-1',
                    relation_type: 'RESPONDS_TO',
                    scoring_method: 'lexical-cosine-ru@0.1.0',
                    confidence: 0.61,
                    status: rejected ? 'rejected' : 'provisional',
                    target: makeScopedSource().reply_target!,
                    reviews: rejected
                      ? [
                          {
                            id: 'rev-1',
                            decision: 'rejected',
                            reviewer: 'pilot-reviewer',
                            reviewed_at: '2025-01-03T10:00:00Z',
                          },
                        ]
                      : [],
                  },
                ],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    window.history.replaceState(
      {},
      '',
      '/?corpus=c1&snapshot=snap-old1111&message=m204&revision=rev-s1-204',
    )
    renderApp()

    expect(await screen.findByLabelText('Предложенные связи')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Отклонить' }))

    await waitFor(() => expect(reviewCalls).toHaveLength(1))
    expect(reviewCalls[0].body).toEqual({ decision: 'rejected', reviewer: 'pilot-reviewer' })
    expect(await screen.findByText(/История проверок: Отклонено \(pilot-reviewer\)/)).toBeVisible()
    // Original anchor text remains intact after rejecting proposed link!
    expect(screen.getByLabelText('Закреплённое сообщение')).toHaveTextContent(
      '📗 Редкая цитата.',
    )
  })

  it('navigates to neighbor turn within the same pinned snapshot and returns cleanly via Back', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/snapshots/snap-old1111/messages/m204/source')) {
          return new Response(JSON.stringify(makeScopedSource()), { status: 200 })
        }
        if (url.includes('/snapshots/snap-old1111/messages/m205/source')) {
          return new Response(
            JSON.stringify(
              makeScopedSource({
                anchor: makeScopedSource().neighbors_after[0],
                selected_span: null,
                reply_target_status: 'not_applicable',
                reply_target: null,
                neighbors_before: [makeScopedSource().anchor],
                neighbors_after: [],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    const startHref =
      '/?corpus=c1&snapshot=snap-old1111&message=m204&revision=rev-s1-204'
    window.history.replaceState({}, '', startHref)
    renderApp()

    const neighborBtn = await screen.findByRole('button', { name: /Следующая реплика соседа/ })
    fireEvent.click(neighborBtn)

    await waitFor(() => expect(window.location.search).toContain('message=m205'))
    expect(window.location.search).toContain('snapshot=snap-old1111')
    expect(await screen.findByLabelText('Закреплённое сообщение')).toHaveTextContent(
      'Следующая реплика соседа.',
    )

    // Back returns to m204 in snap-old1111.
    act(() => {
      window.history.replaceState({}, '', startHref)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByLabelText('Закреплённое сообщение')).toHaveTextContent(
      '📗 Редкая цитата.',
    )
  })

  it('opens scoped context when clicking "Показать в контексте" inside AnalysisMicroscope', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/snapshots/snap-latest2/messages/m1/source')) {
          return new Response(
            JSON.stringify(
              makeScopedSource({
                snapshot_id: 'snap-latest2',
                is_latest_snapshot: true,
                newer_revision_exists: false,
                anchor: {
                  ...makeScopedSource().anchor,
                  message_id: 'm1',
                  revision_id: 'rev-s2-m1',
                  text: 'Новое состояние S2',
                },
                selected_span: null,
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    renderApp()
    fireEvent.click(await screen.findByRole('button', { name: 'Корпусы' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Показать в контексте' }))
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    expect(window.location.search).toContain('snapshot=snap-latest2')
    expect(window.location.search).toContain('message=m1')
  })

  it('prevents S1-to-S2 fall-forward when closing historical context after opening filters, and clears committedSnapshotId on timeline exit', async () => {
    const requestedMicroscopeUrls: string[] = []
    const searchRequestBodies: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/microscope')) requestedMicroscopeUrls.push(url)
        if (url.includes('/archive-search/facets')) {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              snapshot_id: 'snap-latest2',
              snapshot_manifest_hash: 'manifestlatest222222',
              is_latest_snapshot: true,
              latest_snapshot_id: 'snap-latest2',
              participants: [],
              conversations: [],
              date_min: null,
              date_max: null,
              total_messages: 1,
            }),
            { status: 200 },
          )
        }
        if (url.includes('/archive-search') && init?.method === 'POST') {
          searchRequestBodies.push(JSON.parse(String(init.body ?? '{}')))
          return new Response(
            JSON.stringify({
              trace_id: 'tr-1',
              snapshot_id: 'snap-latest2',
              snapshot_manifest_hash: 'manifestlatest222222',
              status: 'complete',
              status_message: null,
              effective_mode: 'lexical',
              strategy: 'sqlite-bounded-lexical-v2',
              policy_version: 'archive-search-v2',
              normalization_policy: 'unicode-nfc-lf-casefold-preserve-yo-v1',
              index_status: 'bounded_scan',
              scan_order: 'sent_at_asc_message_id_asc',
              snapshot_message_count: 1,
              indexed_revision_count: null,
              scanned_message_count: 1,
              scan_complete: true,
              candidate_count: 0,
              lexical_candidate_count: 0,
              phrase_candidate_count: 0,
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
                mode: 'auto',
              },
              page_size: 20,
              has_more: false,
              next_cursor: null,
              hits: [],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/source')) {
          return new Response(JSON.stringify(makeScopedSource()), { status: 200 })
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/microscope')) {
          return new Response(
            JSON.stringify({
              ...workspaceS2.microscope,
              snapshot_id: 'snap-old1111',
              revision_id: 'rev-s1-204',
              message: { ...workspaceS2.microscope.message, id: 'm204', text: 'Текст S1' },
            }),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    // 1. Open historical S1 deep link without revision, open Topbar Filters, then collapse context.
    window.history.replaceState({}, '', '/?corpus=c1&snapshot=snap-old1111&message=m204')
    renderApp()
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /Фильтры/ }))
    fireEvent.click(screen.getByRole('button', { name: /Свернуть контекст/ }))
    await waitFor(() =>
      expect(screen.queryByLabelText('Точный источник и контекст')).not.toBeInTheDocument(),
    )
    expect(requestedMicroscopeUrls.some((u) => u.includes('/api/messages/m204/microscope'))).toBe(
      false,
    )

    // 2. Exit historical S1 deep link via MessageTimeline click, then submit a Topbar search.
    cleanup()
    window.history.replaceState({}, '', '/?corpus=c1&snapshot=snap-old1111&message=m204')
    renderApp()
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    fireEvent.click(screen.getByText('Новое состояние S2'))
    await waitFor(() =>
      expect(screen.queryByLabelText('Точный источник и контекст')).not.toBeInTheDocument(),
    )
    const input = screen.getByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'поиск' } })
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(searchRequestBodies.length).toBeGreaterThan(0))
    expect(searchRequestBodies[0]?.snapshot_id).toBe('snap-latest2')
  })

  it('clears stale forward search state when navigating Back to a historical deep link', async () => {
    const requestedMicroscopeUrls: string[] = []
    const searchRequestBodies: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/microscope')) requestedMicroscopeUrls.push(url)
        if (url.includes('/archive-search/facets')) {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              snapshot_id: 'snap-old1111',
              snapshot_manifest_hash: 'manifestold111111111',
              is_latest_snapshot: false,
              latest_snapshot_id: 'snap-latest2',
              participants: [],
              conversations: [],
              date_min: null,
              date_max: null,
              total_messages: 1,
            }),
            { status: 200 },
          )
        }
        if (url.includes('/archive-search') && init?.method === 'POST') {
          const parsed = JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>
          searchRequestBodies.push(parsed)
          const snap = String(parsed.snapshot_id ?? 'snap-latest2')
          return new Response(
            JSON.stringify({
              trace_id: 'tr-back',
              snapshot_id: snap,
              snapshot_manifest_hash: 'manifestold111111111',
              status: 'complete',
              status_message: null,
              effective_mode: 'lexical',
              strategy: 'sqlite-bounded-lexical-v2',
              policy_version: 'archive-search-v2',
              normalization_policy: 'unicode-nfc-lf-casefold-preserve-yo-v1',
              index_status: 'bounded_scan',
              scan_order: 'sent_at_asc_message_id_asc',
              snapshot_message_count: 1,
              indexed_revision_count: null,
              scanned_message_count: 1,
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
                mode: 'auto',
              },
              page_size: 20,
              has_more: false,
              next_cursor: null,
              hits: [
                {
                  message_id: 'm204',
                  revision_id: 'rev-s1-204',
                  conversation_id: 'conv-1',
                  sender_id: null,
                  sender_name: 'Гость из архива',
                  sender_initials: 'ГИ',
                  sender_identity_status: 'unresolved',
                  sent_at: '2025-01-02T09:01:00Z',
                  text: 'Результат поиска в архиве S1',
                  score: 3.1,
                  exact_match: true,
                  match_spans: [],
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/source')) {
          return new Response(JSON.stringify(makeScopedSource()), { status: 200 })
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/microscope')) {
          return new Response(
            JSON.stringify({
              ...workspaceS2.microscope,
              snapshot_id: 'snap-old1111',
              revision_id: 'rev-s1-204',
              message: { ...workspaceS2.microscope.message, id: 'm204', text: 'Текст S1' },
            }),
            { status: 200 },
          )
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspaceS2.microscope), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    // 1. Start on revisionless historical S1 deep link and submit a Topbar search (pinned to S1).
    const deepHref = '/?corpus=c1&snapshot=snap-old1111&message=m204'
    window.history.replaceState({}, '', deepHref)
    renderApp()
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    const input = screen.getByLabelText('Поиск по архиву')
    fireEvent.change(input, { target: { value: 'Ёлка' } })
    fireEvent.submit(input.closest('form')!)
    expect(await screen.findByText(/Результат поиска в архиве S1/)).toBeVisible()
    expect(searchRequestBodies[0]?.snapshot_id).toBe('snap-old1111')

    // 2. Navigate Back to pure historical deep link -> stale searchResponse/searchHits cleared!
    act(() => {
      window.history.replaceState({}, '', deepHref)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()

    // 3. Open Filters then collapse context -> must NOT fall forward to legacy /api/messages/m204/microscope.
    fireEvent.click(screen.getByRole('button', { name: /Фильтры/ }))
    fireEvent.click(screen.getByRole('button', { name: /Свернуть контекст/ }))
    await waitFor(() =>
      expect(screen.queryByLabelText('Точный источник и контекст')).not.toBeInTheDocument(),
    )
    expect(requestedMicroscopeUrls.some((u) => u.includes('/api/messages/m204/microscope'))).toBe(
      false,
    )

    // 4. Return to pure deep link, exit via MessageTimeline, then submit fresh search -> uses snap-latest2!
    act(() => {
      window.history.replaceState({}, '', deepHref)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    fireEvent.click(screen.getByText('Новое состояние S2'))
    await waitFor(() =>
      expect(screen.queryByLabelText('Точный источник и контекст')).not.toBeInTheDocument(),
    )
    fireEvent.change(screen.getByLabelText('Поиск по архиву'), { target: { value: 'свежий' } })
    fireEvent.submit(screen.getByLabelText('Поиск по архиву').closest('form')!)
    await waitFor(() => expect(searchRequestBodies.length).toBeGreaterThanOrEqual(2))
    expect(searchRequestBodies[1]?.snapshot_id).toBe('snap-latest2')
  })

  it('defers microscope until /source verifies span hash, resolves cross-corpus history conflicts, and highlights astral codepoints', async () => {
    let resolveSource!: (resp: Response) => void
    const pendingSource = new Promise<Response>((resolve) => {
      resolveSource = resolve
    })
    const corpus2 = { ...corpus1, id: 'c2', name: 'Второй корпус' }
    const workspaceC2 = {
      ...workspaceS2,
      corpus: corpus2,
      overview: { ...workspaceS2.overview, snapshot_id: 'snap-c2' },
    }
    const requestedMicroscopeUrls: string[] = []

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/microscope')) requestedMicroscopeUrls.push(url)
        if (url.includes('/snapshots/snap-old1111/messages/m204/source')) {
          return pendingSource
        }
        if (url.includes('/snapshots/snap-old1111/messages/m204/microscope')) {
          return new Response(
            JSON.stringify({
              ...workspaceS2.microscope,
              snapshot_id: 'snap-old1111',
              revision_id: 'rev-s1-204',
              message: { ...workspaceS2.microscope.message, id: 'm204', text: '😀abc' },
              sections: [
                {
                  key: 'claims',
                  title: 'Утверждения',
                  annotations: [
                    {
                      id: 'ann-astral',
                      kind: 'dialogue_act',
                      value: { label: 'ASSERT' },
                      status: 'provisional',
                      raw_confidence: 0.9,
                      evidence: [{ start_codepoint: 1, end_codepoint: 2 }],
                      alternatives: [],
                      provenance: {},
                    },
                  ],
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/snapshots/snap-c2/messages/m-b1/source')) {
          return new Response(
            JSON.stringify(
              makeScopedSource({
                corpus_id: 'c2',
                snapshot_id: 'snap-c2',
                anchor: {
                  ...makeScopedSource().anchor,
                  message_id: 'm-b1',
                  revision_id: 'rev-b1',
                  text: '😀abc',
                },
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/snapshots/snap-c2/messages/m-b1/microscope')) {
          return new Response(
            JSON.stringify({
              ...workspaceS2.microscope,
              snapshot_id: 'snap-c2',
              revision_id: 'rev-b1',
              message: { ...workspaceS2.microscope.message, id: 'm-b1', text: '😀abc' },
              sections: [
                {
                  key: 'claims',
                  title: 'Утверждения',
                  annotations: [
                    {
                      id: 'ann-astral',
                      kind: 'dialogue_act',
                      value: { label: 'ASSERT' },
                      status: 'provisional',
                      raw_confidence: 0.9,
                      evidence: [{ start_codepoint: 1, end_codepoint: 2 }],
                      alternatives: [],
                      provenance: {},
                    },
                  ],
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/api/workspace?corpus_id=c2')) {
          return new Response(JSON.stringify(workspaceC2), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1, corpus2]), { status: 200 })
        }
        return new Response(JSON.stringify(workspaceS2), { status: 200 })
      }),
    )

    // 1. While /source is still verifying a bad span_hash, microscope MUST NOT flash!
    const badHash = 'a'.repeat(64)
    window.history.replaceState(
      {},
      '',
      `/?corpus=c1&snapshot=snap-old1111&message=m204&start=0&end=4&span_hash=${badHash}`,
    )
    renderApp()
    await waitFor(() =>
      expect(
        requestedMicroscopeUrls.some((u) => u.includes('/snapshots/snap-old1111/messages/m204/microscope')),
      ).toBe(true),
    )
    expect(screen.queryByLabelText('Микроскоп анализа')).not.toBeInTheDocument()

    resolveSource(
      new Response(JSON.stringify({ detail: 'span_hash does not match requested slice' }), {
        status: 409,
      }),
    )
    expect(await screen.findByText(/span_hash does not match/)).toBeVisible()
    expect(screen.queryByLabelText('Микроскоп анализа')).not.toBeInTheDocument()
    expect(
      screen.queryByText(/Загружаем микроскоп закреплённого снимка/),
    ).not.toBeInTheDocument()

    // 2. Popstate combining a corpus c1 search_ref with a corpus c2 deep link (omitting revision)
    //    must keep workspace, source, and microscope consistently on c2 without inheriting c1's
    //    revision — and AnalysisMicroscope highlights astral codepoint [1, 2) as 'a'!
    const refA = 'sr_cross_corpus_conflict'
    window.sessionStorage.setItem(
      `hetaira:archive-search:${refA}`,
      JSON.stringify({
        refId: refA,
        corpusId: 'c1',
        snapshotId: 'snap-old1111',
        query: 'c1-query',
        filters: { mode: 'auto', participantId: '', conversationId: '', dateFrom: '', dateToExclusive: '' },
        hits: [],
        response: null,
        pageCount: 1,
        selectedMessageId: 'm204',
        selectedRevisionId: 'rev-c1-unrelated',
      }),
    )
    act(() => {
      window.history.replaceState(
        {},
        '',
        `/?search_ref=${refA}&corpus=c2&snapshot=snap-c2&message=m-b1`,
      )
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    const micro = await screen.findByLabelText('Микроскоп анализа')
    expect(micro).toBeVisible()
    expect(screen.queryByText(/c1-query/)).not.toBeInTheDocument()
    const mark = micro.querySelector('mark.highlight')
    expect(mark?.textContent).toBe('a')
    expect(
      requestedMicroscopeUrls.some((u) => u.includes('rev-c1-unrelated')),
    ).toBe(false)

    // 3. Same-corpus search_ref + deep link omitting revision also MUST NOT inherit record.selectedRevisionId!
    const refSame = 'sr_same_corpus_omit_rev'
    window.sessionStorage.setItem(
      `hetaira:archive-search:${refSame}`,
      JSON.stringify({
        refId: refSame,
        corpusId: 'c2',
        snapshotId: 'snap-c2',
        query: 'c2-query',
        filters: { mode: 'auto', participantId: '', conversationId: '', dateFrom: '', dateToExclusive: '' },
        hits: [],
        response: null,
        pageCount: 1,
        selectedMessageId: 'm-other',
        selectedRevisionId: 'rev-stale-search-selection',
      }),
    )
    act(() => {
      window.history.replaceState(
        {},
        '',
        `/?search_ref=${refSame}&corpus=c2&snapshot=snap-c2&message=m-b1`,
      )
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    await waitFor(() => expect(screen.getByLabelText('Микроскоп анализа')).toBeVisible())
    expect(
      requestedMicroscopeUrls.some((u) => u.includes('rev-stale-search-selection')),
    ).toBe(false)
  })
})
