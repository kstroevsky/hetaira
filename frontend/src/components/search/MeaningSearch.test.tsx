import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { LocalSemanticSearchHit, MessageItem } from '../../api/types'
import { DEFAULT_ARCHIVE_SEARCH_FILTERS } from '../../archiveSearchState'
import { ArchiveSearchPanel } from '../ArchiveSearchPanel'
import { archiveTalks, markWordForms } from './archiveTalks'

const message = (id: string, sentAt: string, text = 'Текст'): MessageItem =>
  ({ id, external_id: id, sender_name: 'Участник А', sent_at: sentAt, text }) as MessageItem

const messages = [
  message('1', '2025-01-01T10:00:00Z'),
  message('2', '2025-01-01T11:00:00Z'),
  message('3', '2025-01-11T11:00:00Z', ''),
]

const hit = (id: string, score: number, matched: string[]): LocalSemanticSearchHit =>
  ({
    message_id: id,
    revision_id: `r${id}`,
    snapshot_id: 's1',
    external_id: id,
    conversation_id: 'c',
    conversation_title: 'Беседа',
    sender_id: 'p',
    sender_name: 'Участник А',
    sender_identity_status: 'resolved',
    sent_at: '2025-01-01T10:00:00Z',
    text: 'Обсудим переносы завтра',
    score,
    matched_lemmas: matched,
  }) as LocalSemanticSearchHit

function answer(over: object) {
  return vi.spyOn(globalThis, 'fetch').mockImplementation(
    async () =>
      new Response(
        JSON.stringify({
          corpus_id: 'c1',
          snapshot_id: 's1',
          query: 'перенос релиза',
          query_lemmas: ['перенос', 'релиз'],
          method: 'local_test',
          privacy_mode: 'LOCAL_ONLY',
          scanned_messages: 3,
          indexed_messages: 2,
          truncated: false,
          hits: [],
          ...over,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
  )
}

function panel(over: Partial<Parameters<typeof ArchiveSearchPanel>[0]> = {}) {
  return (
    <ArchiveSearchPanel
      corpusId="c1"
      snapshotId="s1"
      activeWorkspaceSnapshotId="s1"
      messages={messages}
      filtersOpen={false}
      filters={DEFAULT_ARCHIVE_SEARCH_FILTERS}
      onFiltersChange={() => {}}
      onApplyFilters={() => {}}
      onResetFilters={() => {}}
      onSwitchToLatestSnapshot={() => {}}
      response={null}
      hits={[]}
      pageCount={0}
      selectedMessageId=""
      selectedRevisionId=""
      loading={false}
      loadingMore={false}
      error={null}
      expiredRefNotice={null}
      restartRequiredMessage={null}
      onRestartSearch={() => {}}
      onLoadMore={() => {}}
      onSelectHit={() => {}}
      onCloseSearch={() => {}}
      {...over}
    />
  )
}

function show(over: Partial<Parameters<typeof ArchiveSearchPanel>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrap = (next: typeof over) => (
    <QueryClientProvider client={client}>{panel(next)}</QueryClientProvider>
  )
  const view = render(wrap(over))
  return (next: typeof over) => view.rerender(wrap(next))
}

function ask(text: string) {
  fireEvent.click(screen.getByRole('button', { name: 'По смыслу' }))
  fireEvent.change(screen.getByLabelText('Тема или мысль'), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'Искать по смыслу' }))
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('search by meaning', () => {
  it('splits the archive at long pauses', () => {
    expect(archiveTalks(messages).map((talk) => [talk.messages.length, talk.gapDays])).toEqual([
      [2, 0],
      [1, 10],
    ])
    expect(archiveTalks([])).toEqual([])
  })

  it('marks other forms of a word and leaves unrelated words alone', () => {
    const marked = (text: string, lemmas: string[]) =>
      markWordForms(text, lemmas)
        .filter((part) => part.marked)
        .map((part) => part.text)
    expect(marked('Переносу мешает очередь.', ['перенос'])).toEqual(['Переносу'])
    expect(marked('Он в доме, она одна', ['он'])).toEqual(['Он'])
  })

  it('shows closeness, the missing word and opens or pins the exact revision', async () => {
    const fetched = answer({ hits: [hit('1', 0.33, ['перенос']), hit('2', 0.1, ['перенос'])] })
    const onSelectHit = vi.fn()
    const onPinEvidence = vi.fn()
    show({ onSelectHit, onPinEvidence })
    ask('перенос релиза')

    expect(await screen.findByRole('heading', { name: 'К запросу близки 2 реплики' })).toBeVisible()
    const search = fetched.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(JSON.parse(String(search?.[1]?.body))).toMatchObject({
      query: 'перенос релиза',
      snapshot_id: 's1',
    })
    expect(screen.getByText('Слово «релиз» не нашлось ни в одной из близких реплик')).toBeVisible()
    expect(screen.getByText(/Сравнили 2 реплики из 3/)).toBeVisible()
    const rows = within(screen.getByRole('table')).getAllByRole('row')
    expect(rows).toHaveLength(3)
    expect(within(rows[1]).getByText('33 %')).toBeVisible()

    fireEvent.click(screen.getAllByRole('button', { name: 'Открыть источник' })[0])
    expect(onSelectHit.mock.calls[0][0]).toMatchObject({ message_id: '1', revision_id: 'r1' })
    fireEvent.click(screen.getAllByRole('button', { name: 'В доказательства' })[1])
    expect(onPinEvidence.mock.calls[0][0]).toMatchObject({
      message_id: '2',
      revision_id: 'r2',
      snapshot_id: 's1',
    })
  })

  it('says so when the local model could not answer', async () => {
    answer({ hits: [hit('1', 0.33, ['перенос'])], fallback_reason: 'локальная модель недоступна' })
    show()
    ask('перенос релиза')
    expect(
      await screen.findByText('Искали по начальным формам слов: локальная модель недоступна.'),
    ).toBeVisible()
  })

  it('explains an empty answer, and separately a query without comparable words', async () => {
    answer({})
    show()
    ask('абракадабра')
    expect(await screen.findByText('Ни одна из сравнённых реплик не набрала порог 6 %.')).toBeVisible()

    answer({ query_lemmas: [], scanned_messages: 0, indexed_messages: 0 })
    fireEvent.click(screen.getByRole('button', { name: 'Искать по смыслу' }))
    expect(
      await screen.findByText('В запросе нет слов, которые программа может сравнить.'),
    ).toBeVisible()
  })

  it('drops results of another snapshot', async () => {
    answer({ hits: [hit('1', 0.33, ['перенос'])] })
    const update = show()
    ask('перенос')
    expect(await screen.findByRole('heading', { name: 'К запросу близка 1 реплика' })).toBeVisible()
    expect(screen.getByRole('table')).toBeVisible()
    update({ snapshotId: 's2' })
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('gives way to a word search started from the top bar', () => {
    const update = show()
    fireEvent.click(screen.getByRole('button', { name: 'По смыслу' }))
    expect(screen.getByLabelText('Тема или мысль')).toBeVisible()
    update({ loading: true })
    expect(screen.queryByLabelText('Тема или мысль')).not.toBeInTheDocument()
    expect(screen.getByText('Ищем по снимку архива…')).toBeVisible()
  })
})
