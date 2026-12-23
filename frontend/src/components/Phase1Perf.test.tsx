import { fireEvent, render, screen } from '@testing-library/react'
import { useRef, useState } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { IMMUTABLE_SNAPSHOT_QUERY, LIVE_COORDINATION_QUERY, keepSameCorpus } from '../api/queryOptions'
import type { Corpus } from '../api/types'
import { preloadNavChunk } from '../lazyViews'
import { Topbar } from './Topbar'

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

  it('query policy presets disable focus refetch and preserve snapshot immutability', () => {
    expect(IMMUTABLE_SNAPSHOT_QUERY.staleTime).toBe(Number.POSITIVE_INFINITY)
    expect(IMMUTABLE_SNAPSHOT_QUERY.refetchOnWindowFocus).toBe(false)
    expect(LIVE_COORDINATION_QUERY.refetchOnWindowFocus).toBe(false)
    expect(LIVE_COORDINATION_QUERY.staleTime).toBeGreaterThanOrEqual(60_000)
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

    // Typing updates the input locally without re-rendering the parent workspace.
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
