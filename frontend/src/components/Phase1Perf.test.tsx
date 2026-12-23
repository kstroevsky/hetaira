import { QueryClient, QueryObserver } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useRef, useState } from 'react'
import { describe, expect, it, vi } from 'vitest'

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
import type { Corpus } from '../api/types'
import { preloadNavChunk, retryableLazy } from '../lazyViews'
import { Topbar } from './Topbar'
import { LazyViewBoundary } from './ui/LazyViewBoundary'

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

    detach()
    qc.clear()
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
