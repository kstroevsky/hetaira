import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useRef, useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  IMMUTABLE_SNAPSHOT_QUERY,
  LIVE_COORDINATION_QUERY,
  attachPrefetchInvalidationGuard,
  invalidateAfterConversationGraphChange,
  invalidateAfterIdentityMutation,
  invalidateAfterThreadMutation,
  keepSameCorpus,
  keepSameScopePlaceholder,
} from '../api/queryOptions'
import type { Corpus, RelationshipPairAtlas } from '../api/types'
import { preloadNavChunk, retryableLazy } from '../lazyViews'
import { RecalculationBanner } from './RecalculationBanner'
import { Topbar } from './Topbar'
import { LazyViewBoundary } from './ui/LazyViewBoundary'
import { ChronologicalLadderSvg } from './ui/PairsVisuals'

const SAMPLE_CORPORA: Corpus[] = [
  {
    id: 'corpus-a',
    name: 'Архив Альфа',
    language: 'ru',
    source_type: 'telegram_json',
    privacy_policy: 'local_only',
    is_validated_language: true,
    created_at: '2026-01-01T00:00:00Z',
    message_count: 1200,
    min_sent_at: '2025-01-01T00:00:00Z',
    max_sent_at: '2025-12-31T00:00:00Z',
    is_date_slice: false,
  },
]

describe('Phase 1 frontend performance invariants', () => {
  afterEach(() => {
    cleanup()
  })
  it('keepSameCorpus retains previous data only within the active corpus', () => {
    const prev = { corpus_id: 'corpus-a', items: [1, 2, 3] }
    expect(keepSameCorpus(prev, 'corpus-a')).toBe(prev)
    expect(keepSameCorpus(prev, 'corpus-b')).toBeUndefined()
    expect(keepSameCorpus(undefined, 'corpus-a')).toBeUndefined()
    expect(keepSameCorpus(null, 'corpus-a')).toBeUndefined()
  })

  it('keepSameScopePlaceholder clears stale detail on disabled query, snapshot switch, or entity change', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const s1Thread = { corpus_id: 'corpus-a', snapshot_id: 'snap-1', thread_key: 'idea-1' }
    qc.setQueryData(['idea-history', 'corpus-a', 'snap-1', 'idea-1', 'latest', ''], s1Thread)

    const observer = new QueryObserver(qc, {
      queryKey: ['idea-history', 'corpus-a', 'snap-1', 'idea-1', 'latest', ''],
      queryFn: async () => s1Thread,
      enabled: true,
      placeholderData: (prev, prevQuery) =>
        keepSameScopePlaceholder(prev, prevQuery, {
          corpusId: 'corpus-a',
          enabled: true,
          scopeKeyIndex: 2,
          scopeKey: 'snap-1',
          predicate: (item) => item.thread_key === 'idea-1',
        }),
      ...IMMUTABLE_SNAPSHOT_QUERY,
    })
    const unsub = observer.subscribe(() => {})
    expect(observer.getCurrentResult().data).toEqual(s1Thread)

    // Switch to snapshot S2 with 0 threads -> query disabled & snapshot slot changed: MUST clear!
    observer.setOptions({
      queryKey: ['idea-history', 'corpus-a', 'snap-2', '', 'latest', ''],
      queryFn: async () => s1Thread,
      enabled: false,
      placeholderData: (prev, prevQuery) =>
        keepSameScopePlaceholder(prev, prevQuery, {
          corpusId: 'corpus-a',
          enabled: false,
          scopeKeyIndex: 2,
          scopeKey: 'snap-2',
          predicate: (item) => item.thread_key === '',
        }),
      ...IMMUTABLE_SNAPSHOT_QUERY,
    })
    const afterSwitch = observer.getCurrentResult()
    expect(afterSwitch.data).toBeUndefined()
    expect(afterSwitch.isPlaceholderData).toBe(false)

    // Switching participant A -> B on the same snapshot also MUST clear immediately.
    const prevA = { corpus_id: 'corpus-a', participant: { id: 'p-a' } }
    const prevQueryA = { queryKey: ['participant-portrait', 'corpus-a', 'p-a', 'snap-1', 'single'] }
    expect(
      keepSameScopePlaceholder(prevA, prevQueryA, {
        corpusId: 'corpus-a',
        enabled: true,
        scopeKeyIndex: 3,
        scopeKey: 'snap-1',
        predicate: (item) => item.participant.id === 'p-b',
      }),
    ).toBeUndefined()
    expect(
      keepSameScopePlaceholder(prevA, prevQueryA, {
        corpusId: 'corpus-a',
        enabled: true,
        scopeKeyIndex: 3,
        scopeKey: 'snap-1',
        predicate: (item) => item.participant.id === 'p-a',
      }),
    ).toBe(prevA)

    unsub()
    qc.clear()
  })

  it('attachPrefetchInvalidationGuard cancels in-flight inactive prefetches on concurrent mutation', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const detach = attachPrefetchInvalidationGuard(qc)

    let resolveStale!: (value: { version: string }) => void
    const stalePromise = new Promise<{ version: string }>((resolve) => {
      resolveStale = resolve
    })

    // 1. Hover prefetch starts with no active observers.
    const prefetchPromise = qc.prefetchQuery({
      queryKey: ['group-portrait', 'corpus-a', 'latest', '', ''],
      queryFn: () => stalePromise,
      staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
    })

    // 2. Concurrent mutation commits and invalidates the group-portrait prefix while prefetch is in flight.
    await qc.invalidateQueries({ queryKey: ['group-portrait', 'corpus-a'] })

    // 3. Stale pre-mutation HTTP response resolves late (even ignoring AbortSignal!).
    resolveStale({ version: 'stale-pre-mutation' })
    await prefetchPromise

    // 4. Subsequent navigation fetch with staleTime: Infinity MUST NOT receive the stale prefetch!
    const fresh = await qc.fetchQuery({
      queryKey: ['group-portrait', 'corpus-a', 'latest', '', ''],
      queryFn: async () => ({ version: 'fresh-post-mutation' }),
      staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
    })
    expect(fresh.version).toBe('fresh-post-mutation')

    // 5. Verify existing cached data + re-prefetch + concurrent invalidation ALSO stays invalidated!
    let resolveStale2!: (value: { version: string }) => void
    const stalePromise2 = new Promise<{ version: string }>((resolve) => {
      resolveStale2 = resolve
    })
    const prefetch2 = qc.prefetchQuery({
      queryKey: ['group-portrait', 'corpus-a', 'latest', '', ''],
      queryFn: () => stalePromise2,
      staleTime: 0,
    })
    await qc.invalidateQueries({ queryKey: ['group-portrait', 'corpus-a'] })
    resolveStale2({ version: 'stale-v2' })
    await prefetch2

    const fresh2 = await qc.fetchQuery({
      queryKey: ['group-portrait', 'corpus-a', 'latest', '', ''],
      queryFn: async () => ({ version: 'fresh-v3' }),
      staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
    })
    expect(fresh2.version).toBe('fresh-v3')

    // 6. Active observer subscribes to delayed initial prefetch BEFORE invalidation ->
    // invalidation must cancel the stale request and trigger a fresh second request!
    let resolveActiveStale!: (value: { version: string }) => void
    let callCount = 0
    const activeKey = ['group-portrait', 'corpus-b', 'latest', '', ''] as const
    const activeQueryFn = () => {
      callCount += 1
      if (callCount === 1) {
        return new Promise<{ version: string }>((resolve) => {
          resolveActiveStale = resolve
        })
      }
      return Promise.resolve({ version: 'fresh-active-post-mutation' })
    }
    const delayedPrefetch = qc.prefetchQuery({
      queryKey: activeKey,
      queryFn: activeQueryFn,
      staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
    })
    const activeObserver = new QueryObserver(qc, {
      queryKey: activeKey,
      queryFn: activeQueryFn,
      ...IMMUTABLE_SNAPSHOT_QUERY,
    })
    const unsubActive = activeObserver.subscribe(() => {})
    await qc.invalidateQueries({ queryKey: ['group-portrait', 'corpus-b'] })
    resolveActiveStale({ version: 'stale-active-pre-mutation' })
    await delayedPrefetch
    expect(callCount).toBe(2)
    expect(activeObserver.getCurrentResult().data?.version).toBe('fresh-active-post-mutation')
    unsubActive()

    // 7. Inactive prefetch started on an ALREADY-invalidated cache entry + second invalidateQueries!
    const repKey = ['group-portrait', 'corpus-c', 'latest', '', ''] as const
    qc.setQueryData(repKey, { version: 'v0' })
    await qc.invalidateQueries({ queryKey: ['group-portrait', 'corpus-c'] })
    let resolveRepeatStale!: (value: { version: string }) => void
    const repeatPrefetch = qc.prefetchQuery({
      queryKey: repKey,
      queryFn: () =>
        new Promise<{ version: string }>((resolve) => {
          resolveRepeatStale = resolve
        }),
      staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
    })
    await qc.invalidateQueries({ queryKey: ['group-portrait', 'corpus-c'] })
    resolveRepeatStale({ version: 'stale-repeat' })
    await repeatPrefetch
    const freshRepeat = await qc.fetchQuery({
      queryKey: repKey,
      queryFn: async () => ({ version: 'fresh-repeat' }),
      staleTime: IMMUTABLE_SNAPSHOT_QUERY.staleTime,
    })
    expect(freshRepeat.version).toBe('fresh-repeat')

    detach()
    qc.clear()
  })

  it('ChronologicalLadderSvg ignores warm cached conversation-graph data when topicThreadKey is active', () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    qc.setQueryData(['conversation-graph', 'corpus-a', ''], {
      run: { id: 'cg-1', snapshot_id: 'snap-1', status: 'completed' },
      messages: [
        {
          id: 'm1',
          external_id: '1',
          sender_id: 'p1',
          sender_name: 'Алиса',
          sent_at: '2025-01-01T10:00:00Z',
          text: 'Off-topic message 1',
          reply_to_external_id: null,
        },
        {
          id: 'm2',
          external_id: '2',
          sender_id: 'p2',
          sender_name: 'Борис',
          sent_at: '2025-01-01T10:05:00Z',
          text: 'Off-topic reply 2',
          reply_to_external_id: '1',
        },
      ],
      explicit_links: [
        {
          source_message_id: 'm2',
          target_message_id: 'm1',
          relation_type: 'RESPONDS_TO',
          explicit: true,
        },
      ],
      inferred_links: [],
      discourse_relations: [],
    })

    const emptyTopicAtlas = {
      corpus_id: 'corpus-a',
      snapshot_id: 'snap-1',
      pair_key: 'p1:p2',
      topic_thread_key: 'topic-alpha',
      topic_thread_title: 'Тема Альфа',
      available_topics: [],
      participant_a: { id: 'p1', display_name: 'Алиса', initials: 'А', linked_accounts_count: 0 },
      participant_b: { id: 'p2', display_name: 'Борис', initials: 'Б', linked_accounts_count: 0 },
      engagement: {
        a_to_b_replies: 0,
        b_to_a_replies: 0,
        total_directed_replies: 0,
        direction_balance: null,
        shared_threads_count: 0,
        shared_conversations_count: 0,
        median_response_minutes_a_to_b: null,
        median_response_minutes_b_to_a: null,
        interaction_status: 'none',
        availability_note: '',
      },
      expressed_alignment: {
        agreeing_count: 0,
        disagreeing_count: 0,
        clarifying_or_uncertain_count: 0,
        repair_count: 0,
        stance_status: 'unavailable',
        stance_note: '',
        agreeing_episodes: [],
        disagreeing_episodes: [],
        uncertain_or_repair_episodes: [],
      },
      triad_context: {
        available: false,
        note: '',
        pair_reply_share_of_a_outgoing: null,
        pair_reply_share_of_b_outgoing: null,
        third_party_participants: [],
        shared_threads_with_others: [],
      },
      timeline_examples: [],
      pair_comparisons: [],
      live_claims: { items: [], available_lenses: [], participants: [] },
    } as unknown as RelationshipPairAtlas

    const { container } = render(
      <QueryClientProvider client={qc}>
        <ChronologicalLadderSvg
          corpusId="corpus-a"
          atlas={emptyTopicAtlas}
          topicThreadKey="topic-alpha"
          hasWorkspaceMessages={true}
          onOpenSourceAnchor={() => {}}
        />
      </QueryClientProvider>,
    )
    // Must show empty state (0 replies, no SVG) despite warm global conversation-graph cache.
    expect(screen.getByText('Прямых ответов в этом снимке нет')).toBeTruthy()
    expect(container.querySelector('svg')).toBeNull()
    qc.clear()
  })

  it('RecalculationBanner invalidates analytical caches when trigger returns completed immediately', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const invSpy = vi.spyOn(qc, 'invalidateQueries')
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/recalculate') && init?.method === 'POST') {
        return new Response(
          JSON.stringify({
            corpus_id: 'corpus-a',
            snapshot_id: 'snap-1',
            calculated_run_types: ['conversation-graph'],
            stale_run_types: [],
            last_structural_change_at: null,
            latest_run_completed_at: {},
            status: 'completed',
            trigger_reason: 'manual_stale_refresh',
            queued_run_types: ['conversation-graph'],
            current_run_type: null,
            completed_run_types: ['conversation-graph'],
            failed_run_types: {},
            started_at: '2026-01-01T00:00:00Z',
            finished_at: '2026-01-01T00:00:01Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response(
        JSON.stringify({
          corpus_id: 'corpus-a',
          snapshot_id: 'snap-1',
          calculated_run_types: [],
          stale_run_types: ['conversation-graph'],
          last_structural_change_at: null,
          latest_run_completed_at: {},
          status: 'idle',
          trigger_reason: null,
          queued_run_types: [],
          current_run_type: null,
          completed_run_types: [],
          failed_run_types: {},
          started_at: null,
          finished_at: null,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    })

    try {
      render(
        <QueryClientProvider client={qc}>
          <RecalculationBanner corpusId="corpus-a" snapshotId="snap-1" />
        </QueryClientProvider>,
      )
      const btn = await screen.findByRole('button', { name: /Пересчитать/i })
      invSpy.mockClear()
      fireEvent.click(btn)

      await waitFor(() => {
        const keys = invSpy.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey))
        expect(keys).toContain(JSON.stringify(['participant-slice-compare', 'corpus-a']))
        expect(keys).toContain(JSON.stringify(['group-portrait', 'corpus-a']))
        expect(keys).toContain(JSON.stringify(['relationship-pair-atlas', 'corpus-a']))
      })
      // Deduplicated: group-portrait for corpus-a must be invalidated ONCE (not twice on matching status).
      const gpCalls = invSpy.mock.calls.filter(
        (c) => JSON.stringify(c[0]?.queryKey) === JSON.stringify(['group-portrait', 'corpus-a']),
      )
      expect(gpCalls.length).toBe(1)
    } finally {
      fetchSpy.mockRestore()
      qc.clear()
    }
  })

  it('RecalculationBanner binds fast-completion invalidation to the initiating corpus across corpus switch', async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const invSpy = vi.spyOn(qc, 'invalidateQueries')

    let resolvePostA!: (res: Response) => void
    const postAPromise = new Promise<Response>((resolve) => {
      resolvePostA = resolve
    })

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/corpus-a/recalculate') && init?.method === 'POST') {
        return postAPromise
      }
      const corpusId = url.includes('/corpus-b/') ? 'corpus-b' : 'corpus-a'
      return new Response(
        JSON.stringify({
          corpus_id: corpusId,
          snapshot_id: `snap-${corpusId}`,
          calculated_run_types: [],
          stale_run_types: ['conversation-graph'],
          last_structural_change_at: null,
          latest_run_completed_at: {},
          status: 'idle',
          trigger_reason: null,
          queued_run_types: [],
          current_run_type: null,
          completed_run_types: [],
          failed_run_types: {},
          started_at: null,
          finished_at: null,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    })

    try {
      const { rerender } = render(
        <QueryClientProvider client={qc}>
          <RecalculationBanner corpusId="corpus-a" snapshotId="snap-corpus-a" />
        </QueryClientProvider>,
      )
      const btn = await screen.findByRole('button', { name: /Пересчитать/i })
      fireEvent.click(btn)

      // Switch mounted banner to corpus-b BEFORE corpus-a's POST resolves.
      rerender(
        <QueryClientProvider client={qc}>
          <RecalculationBanner corpusId="corpus-b" snapshotId="snap-corpus-b" />
        </QueryClientProvider>,
      )
      invSpy.mockClear()

      resolvePostA(
        new Response(
          JSON.stringify({
            corpus_id: 'corpus-a',
            snapshot_id: 'snap-corpus-a',
            calculated_run_types: ['conversation-graph'],
            stale_run_types: [],
            last_structural_change_at: null,
            latest_run_completed_at: {},
            status: 'completed',
            trigger_reason: 'manual_stale_refresh',
            queued_run_types: ['conversation-graph'],
            current_run_type: null,
            completed_run_types: ['conversation-graph'],
            failed_run_types: {},
            started_at: '2026-01-01T00:00:00Z',
            finished_at: '2026-01-01T00:00:02Z',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )

      await waitFor(() => {
        const keys = invSpy.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey))
        expect(keys).toContain(JSON.stringify(['group-portrait', 'corpus-a']))
        expect(keys).toContain(JSON.stringify(['recalculation-status', 'corpus-a']))
      })
      const keysForB = invSpy.mock.calls
        .map((c) => JSON.stringify(c[0]?.queryKey))
        .filter((k) => k.includes('"corpus-b"'))
      expect(keysForB).toEqual([])
    } finally {
      fetchSpy.mockRestore()
      qc.clear()
    }
  })

  it('centralized invalidation helpers cover all affected analytical and source prefixes', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')

    await invalidateAfterConversationGraphChange(qc, 'c-1')
    const cgKeys = spy.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey))
    expect(cgKeys).toContain(JSON.stringify(['conversation-graph', 'c-1']))
    expect(cgKeys).toContain(JSON.stringify(['participant-slice-compare', 'c-1']))
    expect(cgKeys).toContain(JSON.stringify(['relationship-pair-atlas', 'c-1']))
    expect(cgKeys).toContain(JSON.stringify(['scoped-source', 'c-1']))

    spy.mockClear()
    await invalidateAfterThreadMutation(qc, 'c-1')
    const thKeys = spy.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey))
    expect(thKeys).toContain(JSON.stringify(['continuing-threads', 'c-1']))
    expect(thKeys).toContain(JSON.stringify(['group-portrait', 'c-1']))
    expect(thKeys).toContain(JSON.stringify(['participant-portrait', 'c-1']))
    expect(thKeys).toContain(JSON.stringify(['participant-slice-compare', 'c-1']))

    spy.mockClear()
    await invalidateAfterIdentityMutation(qc, 'c-1', 'p-1')
    const idKeys = spy.mock.calls.map((c) => JSON.stringify(c[0]?.queryKey))
    expect(idKeys).toContain(JSON.stringify(['participant-slice-compare', 'c-1']))
    expect(idKeys).toContain(JSON.stringify(['archive-search-facets', 'c-1']))
    expect(idKeys).toContain(JSON.stringify(['scoped-source', 'c-1']))
    expect(idKeys).toContain(JSON.stringify(['microscope']))
    expect(idKeys).toContain(JSON.stringify(['participant-identity', 'p-1']))
  })

  it('query policy presets disable focus refetch and preserve snapshot immutability', () => {
    expect(IMMUTABLE_SNAPSHOT_QUERY.staleTime).toBe(Number.POSITIVE_INFINITY)
    expect(IMMUTABLE_SNAPSHOT_QUERY.refetchOnWindowFocus).toBe(false)
    expect(LIVE_COORDINATION_QUERY.refetchOnWindowFocus).toBe(false)
    expect(LIVE_COORDINATION_QUERY.staleTime).toBeGreaterThanOrEqual(60_000)
  })

  it('LazyViewBoundary renders recoverable Russian error UI on failed chunk load', async () => {
    let shouldFail = true
    const FlakyLazy = retryableLazy(async () => {
      if (shouldFail) {
        throw new Error('ChunkLoadError')
      }
      return { default: () => <div>Модуль загружен</div> }
    })

    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    try {
      render(
        <LazyViewBoundary resetKey="c-1:Отношения">
          <FlakyLazy />
        </LazyViewBoundary>,
      )

      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toContain('Не удалось загрузить модуль раздела')

      shouldFail = false
      fireEvent.click(screen.getByRole('button', { name: 'Повторить загрузку' }))
      await waitFor(() => {
        expect(screen.getByText('Модуль загружен')).toBeTruthy()
      })
    } finally {
      consoleSpy.mockRestore()
    }
  })

  it('Topbar isolates search keystrokes from parent re-renders and syncs programmatic resets', () => {
    const onSubmit = vi.fn()
    const onClear = vi.fn()
    let parentRenders = 0

    function Host() {
      parentRenders += 1
      const draftRef = useRef('')
      const [query, setQuery] = useState('')
      const [syncKey, setSyncKey] = useState(0)
      return (
        <>
          <Topbar
            corpora={SAMPLE_CORPORA}
            corpusId="corpus-a"
            query={query}
            querySyncKey={syncKey}
            onCorpusChange={() => {}}
            onQueryChange={(next) => {
              draftRef.current = next
            }}
            onSearchSubmit={(submitted) => {
              onSubmit(submitted ?? draftRef.current)
            }}
            onSearchClear={() => {
              draftRef.current = ''
              onClear()
            }}
            filtersOpen={false}
            activeFilterCount={0}
            onToggleFilters={() => {}}
            onImport={() => {}}
          />
          <button
            type="button"
            onClick={() => {
              draftRef.current = 'из истории'
              setQuery('из истории')
              setSyncKey((k) => k + 1)
            }}
          >
            restore
          </button>
        </>
      )
    }

    render(<Host />)
    expect(parentRenders).toBe(1)

    const input = screen.getByLabelText('Поиск по архиву') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'в' } })
    fireEvent.change(input, { target: { value: 'во' } })
    fireEvent.change(input, { target: { value: 'вопрос' } })

    expect(input.value).toBe('вопрос')
    expect(parentRenders).toBe(1)

    fireEvent.click(screen.getByRole('button', { name: 'Найти в архиве' }))
    expect(onSubmit).toHaveBeenCalledWith('вопрос')

    fireEvent.click(screen.getByRole('button', { name: 'restore' }))
    expect(input.value).toBe('из истории')
    expect(parentRenders).toBe(2)

    fireEvent.click(screen.getByRole('button', { name: 'Очистить поиск' }))
    expect(input.value).toBe('')
    expect(onClear).toHaveBeenCalledTimes(1)
  })

  it('preloadNavChunk handles known and unknown navigation labels without throwing', () => {
    expect(() => preloadNavChunk('Отношения')).not.toThrow()
    expect(() => preloadNavChunk('Неизвестный раздел')).not.toThrow()
  })
})
