import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { UnresolvedSendersReviewer } from './UnresolvedSendersReviewer'

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('UnresolvedSendersReviewer', () => {
  it('lists linkable and locked groups, opens sample source anchors, and links with required reason', async () => {
    const onOpenSourceAnchor = vi.fn()
    const onClose = vi.fn()

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/unresolved-senders/link') && init?.method === 'POST') {
        const headers = new Headers(init.headers)
        expect(headers.get('Content-Type')).toBe('application/json')
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        expect(body).toMatchObject({
          source_sender_name: 'Елена',
          target_participant_id: 'p-elena',
          reason: 'Сверено по образцам реплик',
          snapshot_id: 'snap-1',
        })
        return new Response(
          JSON.stringify({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            source_sender_name: 'Елена',
            linked_message_count: 18,
            target_participant: { id: 'p-elena', corpus_id: 'corp-1', display_name: 'Елена' },
            invalidation: { id: 'inv-1' },
            affected_placement_count: 2,
            idempotent_replay: false,
          }),
          { status: 201, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/unresolved-senders')) {
        return new Response(
          JSON.stringify({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            total_unresolved_messages: 23,
            linkable_unresolved_messages: 18,
            non_message_unresolved_count: 1,
            groups: [
              {
                source_sender_name: 'Елена',
                message_count: 18,
                first_sent_at: '2026-08-29T10:00:00+00:00',
                last_sent_at: '2026-12-15T18:00:00+00:00',
                is_placeholder: false,
                linkable: true,
                non_linkable_reason: null,
                presence_counts: { recovered_deleted: 18 },
                suggested_participants: [
                  { id: 'p-elena', display_name: 'Елена', snapshot_message_count: 42 },
                ],
                sample_messages: [
                  {
                    message_id: 'm-1',
                    revision_id: 'r-1',
                    snapshot_id: 'snap-1',
                    sent_at: '2026-08-29T10:00:00+00:00',
                    excerpt: 'Проверочная реплика из старого HTML',
                    conversation_title: 'Основной чат',
                    presence_status: 'recovered_deleted',
                  },
                ],
              },
              {
                source_sender_name: 'Deleted Account',
                message_count: 4,
                first_sent_at: '2026-05-01T10:00:00+00:00',
                last_sent_at: '2026-05-10T10:00:00+00:00',
                is_placeholder: true,
                linkable: false,
                non_linkable_reason:
                  'Обобщённая метка удалённого или системного аккаунта может относиться к разным людям — массовое объединение в одного участника запрещено.',
                presence_counts: { observed: 4 },
                suggested_participants: [],
                sample_messages: [],
              },
            ],
            participants: [
              { id: 'p-elena', display_name: 'Елена', snapshot_message_count: 42 },
              { id: 'p-petr', display_name: 'Пётр', snapshot_message_count: 30 },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWithQuery(
      <UnresolvedSendersReviewer
        corpusId="corp-1"
        snapshotId="snap-1"
        onOpenSourceAnchor={onOpenSourceAnchor}
        onClose={onClose}
      />,
    )

    expect(await screen.findByText('Проверочная реплика из старого HTML')).toBeTruthy()
    expect(screen.getByText('Привязка запрещена')).toBeTruthy()

    // Verify sample source jump works
    fireEvent.click(screen.getByRole('button', { name: /Открыть источник/i }))
    expect(onOpenSourceAnchor).toHaveBeenCalledWith({
      corpusId: 'corp-1',
      snapshotId: 'snap-1',
      messageId: 'm-1',
      revisionId: 'r-1',
    })

    // Only 1 submit button (Deleted Account has no form)
    const submitBtn = screen.getByRole('button', { name: /Подтвердить привязку/i })
    expect((submitBtn as HTMLButtonElement).disabled).toBe(true)

    // Exact match p-elena is preselected; typing reason enables submit
    const selectEl = screen.getByLabelText('Участник для «Елена»') as HTMLSelectElement
    expect(selectEl.value).toBe('p-elena')

    const reasonInput = screen.getByLabelText('Обоснование привязки «Елена»')
    fireEvent.change(reasonInput, { target: { value: 'Сверено по образцам реплик' } })
    expect((submitBtn as HTMLButtonElement).disabled).toBe(false)

    fireEvent.click(submitBtn)

    await waitFor(() => {
      expect(screen.getByText(/Привязано/i)).toBeTruthy()
      expect(screen.getByText(/Переведено на перепроверку живых выводов: 2/i)).toBeTruthy()
    })
  })
})
