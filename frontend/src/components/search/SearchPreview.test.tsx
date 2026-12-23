import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ArchiveSearchHit, ArchiveSearchResponse } from '../../api/types'
import { Topbar } from '../Topbar'
import { previewSnippet } from './SearchPreview'

const hit = (id: string, text: string, word: string) => {
  const start = text.indexOf(word)
  return {
    message_id: id,
    revision_id: `${id}-r`,
    sender_name: 'Участник А',
    sent_at: '2025-01-02T09:00:00Z',
    text,
    match_spans: [{ start_utf16: start, end_utf16: start + word.length }],
  } as ArchiveSearchHit
}
const answer = (hits: ArchiveSearchHit[], extra = {}) =>
  ({
    status: 'complete',
    snapshot_id: 'snap-1',
    hits,
    candidate_count: 12,
    candidate_set_complete: true,
    ...extra,
  }) as ArchiveSearchResponse

const setup = (load = vi.fn(async () => answer([hit('m1', 'первая книга', 'кни'), hit('m2', 'вторая книга', 'кни')]))) => {
  const onSubmit = vi.fn()
  const onOpen = vi.fn()
  const props = {
    corpora: [],
    activeCorpusId: '',
    query: '',
    onCorpusChange: vi.fn(),
    onQueryChange: vi.fn(),
    onSearchSubmit: onSubmit,
    onSearchClear: vi.fn(),
    loadPreview: load,
    onOpenPreviewHit: onOpen,
    filtersOpen: false,
    onToggleFilters: vi.fn(),
    onImport: vi.fn(),
  } as unknown as Parameters<typeof Topbar>[0]
  render(<Topbar {...props} />)
  const input = screen.getByLabelText('Поиск по архиву') as HTMLInputElement
  input.focus()
  const type = async (value: string) => {
    fireEvent.change(input, { target: { value } })
    await act(() => vi.advanceTimersByTimeAsync(300))
  }
  return { load, onSubmit, onOpen, input, type }
}

describe('search preview', () => {
  beforeEach(() => void vi.useFakeTimers())
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
  })

  it('waits for a pause and for three letters, and asks once', async () => {
    const { load, input, type } = setup()
    await type('кн')
    expect(load).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: 'кни' } })
    fireEvent.change(input, { target: { value: 'книг' } })
    await act(() => vi.advanceTimersByTimeAsync(300))
    expect(load).toHaveBeenCalledTimes(1)
    expect(load.mock.calls[0]).toEqual(['книг', expect.any(AbortSignal)])
    expect(screen.getAllByRole('option')).toHaveLength(3)
    expect(screen.getByText('Показать все: 12 результатов')).toBeTruthy()
  })

  it('opens the highlighted message with Enter and runs the full search without a highlight', async () => {
    const { onOpen, onSubmit, input, type } = setup()
    await type('кни')
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(input.getAttribute('aria-activedescendant')).toBe('search-preview-1')
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ message_id: 'm2' }), expect.anything())
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.queryByRole('listbox')).toBeNull()

    input.focus()
    await type('книг')
    fireEvent.submit(input.closest('form')!)
    expect(onSubmit).toHaveBeenCalledWith('книг')
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('closes with Escape and keeps the text', async () => {
    const { input, type } = setup()
    await type('кни')
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(input.value).toBe('кни')
  })

  it('drops an answer that arrives after the text has changed', async () => {
    const answers: ((value: ArchiveSearchResponse) => void)[] = []
    const load = vi.fn(() => new Promise<ArchiveSearchResponse>((done) => answers.push(done)))
    const { type } = setup(load as never)
    await type('кни')
    await type('книг')
    await act(async () => answers[1](answer([hit('new', 'новая книга', 'книг')])))
    await act(async () => answers[0](answer([hit('old', 'старая кнопка', 'кно')])))
    expect(screen.getByRole('listbox').textContent).toContain('новая')
    expect(screen.getByRole('listbox').textContent).not.toContain('старая')
  })

  it('tells a failure, an empty archive and an unfinished scan apart', async () => {
    const load = vi.fn()
    const { type } = setup(load)
    load.mockRejectedValueOnce(new Error('x'))
    await type('раз')
    expect(screen.getByText(/Подсказки не загрузились/)).toBeTruthy()
    load.mockResolvedValueOnce(answer([]))
    await type('разд')
    expect(screen.getByText('Ничего не нашлось.')).toBeTruthy()
    load.mockResolvedValueOnce(answer([], { candidate_set_complete: false }))
    await type('разда')
    expect(screen.getByText('В просмотренной части архива совпадений нет.')).toBeTruthy()
  })

  it('cuts a long message around the match and keeps the highlight in place', () => {
    const text = `${'слово '.repeat(30)}📗 книга ${'дальше '.repeat(40)}`
    const found = hit('m', text, 'книга')
    const part = previewSnippet(text, found.match_spans)
    const [span] = part.spans
    expect(part.text.length).toBeLessThan(160)
    expect(part.text.slice(span.start_utf16, span.end_utf16)).toBe('книга')
  })
})
