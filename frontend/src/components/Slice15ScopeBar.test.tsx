import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import type { CorpusSnapshotSummary } from '../api/types'
import { ScopeBar } from './ScopeBar'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeWorkspace(corpusId: string, snapshotId: string) {
  return {
    corpus: {
      id: corpusId,
      name: 'Архив Снимков',
      language: 'ru',
      source_type: 'telegram',
      privacy_policy: 'local_only',
      is_validated_language: true,
      created_at: '2026-01-01T00:00:00Z',
    },
    overview: {
      message_count: 8,
      loaded_message_count: 8,
      participant_count: 2,
      validated_language: true,
      epistemic_levels: ['L0'],
      snapshot_id: snapshotId,
      snapshot_manifest_hash: 'bbbb2222cccc3333',
    },
    run: null,
    messages: [],
    selected_message_id: null,
    microscope: null,
  }
}

function makeGroupPortrait(corpusId: string, snapshotId: string, totalMessages: number) {
  return {
    corpus_id: corpusId,
    snapshot_id: snapshotId,
    coverage: {
      total_messages: totalMessages,
      resolved_sender_messages: totalMessages,
      unresolved_sender_messages: 0,
      resolved_participants_count: 2,
      explicit_replies_in_snapshot: 2,
      missing_reply_targets_count: 0,
      right_censored_messages_count: 0,
      censor_window_hours: 24,
      archive_bounded_note: 'Граница снимка.',
    },
    period_comparison: {
      split_at: '2025-01-06T00:00:00Z',
      all_participants: { status: 'insufficient_data', result: null, note: '' },
      continuing_participants: { status: 'insufficient_data', result: null, note: '' },
    },
    discovery_leads: [],
    cultural_and_social_entries: {
      first_observed_welcomes: [],
      joint_multi_person_exchanges: [],
      unanswered_questions: [],
    },
    attention_and_roles: {
      total_active_resolved_participants: 0,
      participants: [],
    },
    continuing_threads_preview: [],
    notable_turns: [],
    active_pairs_preview: [],
    live_claims: {
      corpus_id: corpusId,
      view_type: 'group',
      subject_id: null,
      lens: null,
      all_lenses: ['intellectual'],
      available_lenses: [],
      participants: [],
      items: [],
    },
  }
}

const SNAPSHOTS: CorpusSnapshotSummary[] = [
  {
    id: 'snap-2-latest',
    corpus_id: 'c1',
    parent_snapshot_id: 'snap-1-old',
    manifest_hash: 'bbbb2222cccc3333',
    message_count: 8,
    label: 's2.json',
    is_latest: true,
    created_at: '2026-02-01T10:00:00Z',
  },
  {
    id: 'snap-1-old',
    corpus_id: 'c1',
    parent_snapshot_id: null,
    manifest_hash: 'aaaa1111bbbb2222',
    message_count: 6,
    label: 's1.json',
    is_latest: false,
    created_at: '2026-01-01T10:00:00Z',
  },
]

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  window.localStorage.clear()
  window.history.replaceState({}, '', '/')
})

describe('Slice 15: Shared ScopeBar, Snapshot Selector, Breadcrumbs & Cross-View Scope URL', () => {
  it('renders Snapshot Selector, historical snapshot indicator, breadcrumbs, lens clear, and origin return', () => {
    const onSelectSnapshot = vi.fn()
    const onClearLens = vi.fn()
    const onJumpHome = vi.fn()
    const onReturn = vi.fn()

    render(
      <ScopeBar
        corpusName="Тестовый архив"
        snapshots={SNAPSHOTS}
        activeWorkspaceSnapshotId="snap-2-latest"
        activeWorkspaceManifestHash="bbbb2222cccc3333"
        effectiveSnapshotId="snap-1-old"
        onSelectSnapshot={onSelectSnapshot}
        activeNav="Участники"
        subjectLabel="Участник p1"
        lens="intellectual"
        onClearLens={onClearLens}
        onJumpHome={onJumpHome}
        originNotice={{ label: 'Обзор', onReturn }}
        basketCount={0}
        onOpenComposer={vi.fn()}
        onOpenThreadComposer={vi.fn()}
      />,
    )

    expect(screen.getByText('Исторический снимок')).toBeTruthy()
    expect(screen.getByText('Линза: Интеллектуальная')).toBeTruthy()
    expect(screen.getByText('Участник p1')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'К текущему снимку' }))
    expect(onSelectSnapshot).toHaveBeenCalledWith('')

    fireEvent.click(screen.getByRole('button', { name: 'Сбросить фильтр линзы' }))
    expect(onClearLens).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: /Вернуться: Обзор/i }))
    expect(onReturn).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Тестовый архив' }))
    expect(onJumpHome).toHaveBeenCalledTimes(1)
  })

  it('switches historical snapshot in App, carries scope_snapshot across views and URL, and resets cleanly', async () => {
    const requestedGroupSnapshots: string[] = []
    const requestedPeopleSnapshots: string[] = []

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'c1',
            name: 'Архив Снимков',
            language: 'ru',
            source_type: 'telegram',
            privacy_policy: 'local_only',
            is_validated_language: true,
            created_at: '2026-01-01T00:00:00Z',
          },
        ])
      }
      if (url === '/api/corpora/c1/snapshots') {
        return jsonResponse(SNAPSHOTS)
      }
      if (url.startsWith('/api/workspace')) {
        return jsonResponse({
          corpus: {
            id: 'c1',
            name: 'Архив Снимков',
            language: 'ru',
            source_type: 'telegram',
            privacy_policy: 'local_only',
            is_validated_language: true,
            created_at: '2026-01-01T00:00:00Z',
          },
          overview: {
            message_count: 8,
            loaded_message_count: 8,
            participant_count: 2,
            validated_language: true,
            epistemic_levels: ['L0'],
            snapshot_id: 'snap-2-latest',
            snapshot_manifest_hash: 'bbbb2222cccc3333',
          },
          run: null,
          messages: [],
          selected_message_id: null,
          microscope: null,
        })
      }
      if (url.includes('/group-portrait')) {
        const parsed = new URL(url, 'http://localhost')
        requestedGroupSnapshots.push(parsed.searchParams.get('snapshot_id') ?? '')
        return jsonResponse({ detail: 'not found' }, 404)
      }
      if (url.includes('/participants/p1/portrait')) {
        const parsed = new URL(url, 'http://localhost')
        requestedPeopleSnapshots.push(parsed.searchParams.get('snapshot_id') ?? '')
        return jsonResponse({ detail: 'not found' }, 404)
      }
      if (url.includes('/live-claims')) {
        return jsonResponse({
          corpus_id: 'c1',
          view_type: 'participant',
          subject_id: null,
          lens: null,
          all_lenses: ['intellectual'],
          available_lenses: [],
          participants: [{ id: 'p1', display_name: 'Анна', initials: 'АН' }],
          items: [],
        })
      }
      return jsonResponse({ detail: 'not found' }, 404)
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    )

    const select = (await screen.findByLabelText('Снимок корпуса')) as HTMLSelectElement
    expect(select.value).toBe('snap-2-latest')

    // Switch to historical snap-1-old -> updates URL scope_snapshot & queries Group Portrait on S1
    fireEvent.change(select, { target: { value: 'snap-1-old' } })
    await waitFor(() => {
      expect(screen.getByText('Исторический снимок')).toBeTruthy()
      expect(new URLSearchParams(window.location.search).get('scope_snapshot')).toBe('snap-1-old')
      expect(requestedGroupSnapshots).toContain('snap-1-old')
    })

    // Navigate to Участники -> carries snap-1-old across views AND URL!
    fireEvent.click(screen.getByRole('button', { name: /^Участники$/ }))
    await waitFor(() => {
      expect(new URLSearchParams(window.location.search).get('view')).toBe('people')
      expect(new URLSearchParams(window.location.search).get('scope_snapshot')).toBe('snap-1-old')
      expect(requestedPeopleSnapshots).toContain('snap-1-old')
    })

    // Click "К текущему снимку" -> clears historical scope_snapshot from URL!
    fireEvent.click(screen.getByRole('button', { name: 'К текущему снимку' }))
    await waitFor(() => {
      expect(screen.queryByText('Исторический снимок')).toBeNull()
      expect(new URLSearchParams(window.location.search).get('scope_snapshot')).toBeNull()
    })
  })

  it('restores historical scope_snapshot on initial load from URL and clears on browser Back to root', async () => {
    window.history.replaceState({}, '', '/?view=group&corpus=c1&scope_snapshot=snap-1-old&lens=social')

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'c1',
            name: 'Архив Снимков',
            language: 'ru',
            source_type: 'telegram',
            privacy_policy: 'local_only',
            is_validated_language: true,
            created_at: '2026-01-01T00:00:00Z',
          },
        ])
      }
      if (url === '/api/corpora/c1/snapshots') return jsonResponse(SNAPSHOTS)
      if (url.startsWith('/api/workspace')) {
        return jsonResponse({
          corpus: {
            id: 'c1',
            name: 'Архив Снимков',
            language: 'ru',
            source_type: 'telegram',
            privacy_policy: 'local_only',
            is_validated_language: true,
            created_at: '2026-01-01T00:00:00Z',
          },
          overview: {
            message_count: 8,
            loaded_message_count: 8,
            participant_count: 2,
            validated_language: true,
            epistemic_levels: ['L0'],
            snapshot_id: 'snap-2-latest',
            snapshot_manifest_hash: 'bbbb2222cccc3333',
          },
          run: null,
          messages: [],
          selected_message_id: null,
          microscope: null,
        })
      }
      if (url.includes('/live-claims')) {
        return jsonResponse({
          corpus_id: 'c1',
          view_type: 'group',
          subject_id: null,
          lens: 'social',
          all_lenses: ['social'],
          available_lenses: [],
          participants: [],
          items: [],
        })
      }
      return jsonResponse({ detail: 'not found' }, 404)
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    )

    expect(await screen.findByText('Исторический снимок')).toBeTruthy()
    expect(screen.getByText('Линза: Социальная')).toBeTruthy()

    // Popstate back to '/' clears historical snapshot & lens
    window.history.replaceState({}, '', '/')
    window.dispatchEvent(new PopStateEvent('popstate'))
    await waitFor(() => {
      expect(screen.queryByText('Исторический снимок')).toBeNull()
      expect(screen.queryByText('Линза: Социальная')).toBeNull()
    })
  })

  it('keeps single-snapshot corpora compact without rendering a redundant dropdown', () => {
    render(
      <ScopeBar
        corpusName="Один снимок"
        snapshots={[SNAPSHOTS[0]]}
        activeWorkspaceSnapshotId="snap-2-latest"
        activeWorkspaceManifestHash="bbbb2222cccc3333"
        effectiveSnapshotId="snap-2-latest"
        onSelectSnapshot={vi.fn()}
        activeNav="Обзор"
        lens=""
        basketCount={0}
        onOpenComposer={vi.fn()}
        onOpenThreadComposer={vi.fn()}
      />,
    )

    expect(screen.queryByLabelText('Снимок корпуса')).toBeNull()
    expect(screen.getByText(/Снимок snap-2-l/i)).toBeTruthy()
  })

  it('never mixes S2 manifest hash onto a read-only S1 ScopeBar and hides selector on read-only views', () => {
    render(
      <ScopeBar
        corpusName="Архив Снимков"
        snapshots={[]}
        activeWorkspaceSnapshotId="snap-2-latest"
        activeWorkspaceManifestHash="bbbb2222cccc3333"
        effectiveSnapshotId="snap-1-old"
        snapshotEditable={false}
        onSelectSnapshot={vi.fn()}
        activeNav="Корпусы"
        lens=""
        basketCount={0}
        onOpenComposer={vi.fn()}
        onOpenThreadComposer={vi.fn()}
      />,
    )

    expect(screen.queryByLabelText('Снимок корпуса')).toBeNull()
    expect(screen.getByText(/Снимок snap-1-o/i)).toBeTruthy()
    expect(screen.queryByText(/bbbb2222cccc/i)).toBeNull()
    expect(screen.getByText('Исторический снимок')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'К текущему снимку' })).toBeNull()
  })

  it('blocks silent forward fallback on invalid/foreign scope_snapshot URL and clears URL only on explicit reset', async () => {
    window.history.replaceState(
      {},
      '',
      '/?view=group&corpus=c1&scope_snapshot=foreign-bad-snap-id',
    )
    const requestedGroupSnapshots: string[] = []

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'c1',
            name: 'Архив Снимков',
            language: 'ru',
            source_type: 'telegram',
            privacy_policy: 'local_only',
            is_validated_language: true,
            created_at: '2025-01-01T00:00:00Z',
          },
        ])
      }
      if (url.startsWith('/api/workspace')) {
        return jsonResponse(makeWorkspace('c1', 'snap-2-latest'))
      }
      if (url === '/api/corpora/c1/snapshots') {
        return jsonResponse(SNAPSHOTS)
      }
      if (url.startsWith('/api/corpora/c1/group-portrait')) {
        const parsed = new URL(url, 'http://localhost')
        requestedGroupSnapshots.push(parsed.searchParams.get('snapshot_id') ?? 'latest')
        return jsonResponse(makeGroupPortrait('c1', 'snap-2-latest', 8))
      }
      if (url.startsWith('/api/corpora/c1/claims')) {
        return jsonResponse({
          corpus_id: 'c1',
          view_type: 'group',
          subject_id: null,
          active_lens: null,
          available_lenses: [],
          participants: [],
          items: [],
        })
      }
      return jsonResponse({ detail: 'not found' }, 404)
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    )

    // Must display explicit refusal alert without firing unvalidated /group-portrait requests!
    expect(await screen.findByText(/не найден в корпусе/i)).toBeTruthy()
    expect(requestedGroupSnapshots).toEqual([])
    expect(new URLSearchParams(window.location.search).get('scope_snapshot')).toBe(
      'foreign-bad-snap-id',
    )

    // Explicit user action resets to latest snapshot S2 and strips scope_snapshot from URL
    fireEvent.click(screen.getByRole('button', { name: 'Перейти к текущему снимку' }))
    await waitFor(() => {
      expect(requestedGroupSnapshots).toContain('snap-2-latest')
      expect(new URLSearchParams(window.location.search).get('scope_snapshot')).toBeNull()
    })
  })

  it('keeps Topbar search synced to ScopeBar S1 after switching from S2 search, and hides lens chip & snapshot select on non-switchable views', async () => {
    const searchRequestSnapshots: string[] = []

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'c1',
            name: 'Архив Снимков',
            language: 'ru',
            source_type: 'telegram',
            privacy_policy: 'local_only',
            is_validated_language: true,
            created_at: '2025-01-01T00:00:00Z',
          },
        ])
      }
      if (url.startsWith('/api/workspace')) {
        return jsonResponse(makeWorkspace('c1', 'snap-2-latest'))
      }
      if (url === '/api/corpora/c1/snapshots') {
        return jsonResponse(SNAPSHOTS)
      }
      if (url.startsWith('/api/corpora/c1/group-portrait')) {
        const parsed = new URL(url, 'http://localhost')
        const snap = parsed.searchParams.get('snapshot_id') || 'snap-2-latest'
        return jsonResponse(makeGroupPortrait('c1', snap, snap === 'snap-1-old' ? 6 : 8))
      }
      if (url.startsWith('/api/corpora/c1/archive-search/facets')) {
        return jsonResponse({
          corpus_id: 'c1',
          snapshot_id: 'snap-2-latest',
          participants: [],
          conversations: [],
          min_sent_at: null,
          max_sent_at: null,
        })
      }
      if (url === '/api/corpora/c1/archive-search') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { snapshot_id?: string | null }
        const snap = body.snapshot_id || 'snap-2-latest'
        searchRequestSnapshots.push(snap)
        return jsonResponse({
          trace_id: 'tr-1',
          snapshot_id: snap,
          snapshot_manifest_hash: snap === 'snap-1-old' ? 'aaaa1111' : 'bbbb2222',
          status: 'complete',
          status_message: null,
          effective_mode: 'phrase',
          strategy: 'python_scan',
          policy_version: 'v1',
          normalization_policy: 'nfc_casefold',
          index_status: 'ready',
          scan_order: 'newest_first',
          snapshot_message_count: snap === 'snap-1-old' ? 6 : 8,
          indexed_revision_count: snap === 'snap-1-old' ? 6 : 8,
          scanned_message_count: snap === 'snap-1-old' ? 6 : 8,
          scan_complete: true,
          candidate_count: 0,
          lexical_candidate_count: 0,
          phrase_candidate_count: 0,
          candidate_set_complete: true,
          truncation_reasons: [],
          warnings: [],
          bounds: {
            lexical_candidate_cap: 1000,
            phrase_candidate_cap: 1000,
            scan_cap: null,
            max_page_size: 100,
          },
          filters: {
            mode: 'auto',
            participant_id: null,
            conversation_id: null,
            date_from: null,
            date_to_exclusive: null,
          },
          has_more: false,
          next_cursor: null,
          page_size: 20,
          hits: [],
        })
      }
      if (url.startsWith('/api/corpora/c1/investigations')) {
        return jsonResponse([])
      }
      if (url.startsWith('/api/corpora/c1/claims')) {
        return jsonResponse({
          corpus_id: 'c1',
          view_type: 'group',
          subject_id: null,
          active_lens: null,
          available_lenses: [],
          participants: [],
          items: [],
        })
      }
      return jsonResponse({ detail: 'not found' }, 404)
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    )

    // 1. Search from Topbar on S2
    const searchBox = await screen.findByPlaceholderText(/Поиск по всему снимку архива/i)
    fireEvent.change(searchBox, { target: { value: 'тест' } })
    fireEvent.submit(searchBox.closest('form')!)
    await waitFor(() => {
      expect(searchRequestSnapshots).toEqual(['snap-2-latest'])
    })

    // 2. Navigate to Обзор, switch ScopeBar to S1, then search again -> MUST query S1 (not stale S2!)
    fireEvent.click(screen.getByRole('button', { name: /^Обзор$/ }))
    const select = (await screen.findByLabelText('Снимок корпуса')) as HTMLSelectElement
    fireEvent.change(select, { target: { value: 'snap-1-old' } })
    await waitFor(() => {
      expect(screen.getByText('Исторический снимок')).toBeTruthy()
    })
    fireEvent.submit(searchBox.closest('form')!)
    await waitFor(() => {
      expect(searchRequestSnapshots).toEqual(['snap-2-latest', 'snap-1-old'])
    })

    // 3. Switch to Исследования -> read-only ScopeBar hides <select> and does NOT leak S1 badge or lens chip
    fireEvent.click(screen.getByRole('button', { name: /^Исследования$/ }))
    await waitFor(() => {
      expect(screen.queryByLabelText('Снимок корпуса')).toBeNull()
      expect(screen.queryByText('Исторический снимок')).toBeNull()
    })
  })
})
