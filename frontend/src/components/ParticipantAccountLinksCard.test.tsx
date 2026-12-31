import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ParticipantAccountLinksCard } from './ParticipantAccountLinksCard'

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ParticipantAccountLinksCard', () => {
  it('displays linked cluster summary, navigates to linked account, creates a link, and revokes with reason', async () => {
    const onSelectParticipant = vi.fn()
    let created = false
    let revoked = false

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.endsWith('/account-links') && init?.method === 'POST') {
        const headers = new Headers(init.headers)
        expect(headers.get('Content-Type')).toBe('application/json')
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        expect(body).toMatchObject({
          participant_a_id: 'p-1',
          participant_b_id: 'p-3',
          relation_kind: 'same_person_suspected',
          reason: 'Похожая манера письма',
        })
        created = true
        return new Response(
          JSON.stringify({
            id: 'lnk-2',
            corpus_id: 'corp-1',
            participant_a_id: 'p-1',
            participant_a_name: 'Основной',
            participant_a_message_count: 100,
            participant_b_id: 'p-3',
            participant_b_name: 'Твинк',
            participant_b_message_count: 15,
            other_participant_id: 'p-3',
            other_display_name: 'Твинк',
            other_message_count: 15,
            relation_kind: 'same_person_suspected',
            status: 'active',
            reason: 'Похожая манера письма',
            actor: 'operator',
            revoked_reason: null,
            revoked_by: null,
            revoked_at: null,
            created_at: '2026-12-22T03:00:00+00:00',
          }),
          { status: 201, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/account-links/lnk-1/revoke') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        expect(body.reason).toBe('Ошибка сопоставления')
        revoked = true
        return new Response(
          JSON.stringify({
            id: 'lnk-1',
            corpus_id: 'corp-1',
            participant_a_id: 'p-1',
            participant_a_name: 'Основной',
            participant_a_message_count: 100,
            participant_b_id: 'p-2',
            participant_b_name: 'Запасной',
            participant_b_message_count: 40,
            other_participant_id: 'p-2',
            other_display_name: 'Запасной',
            other_message_count: 40,
            relation_kind: 'same_person_confirmed',
            status: 'revoked',
            reason: 'Написал о смене аккаунта',
            actor: 'operator',
            revoked_reason: 'Ошибка сопоставления',
            revoked_by: 'operator',
            revoked_at: '2026-12-22T03:05:00+00:00',
            created_at: '2026-12-21T10:00:00+00:00',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      if (url.includes('/participants/p-1/account-links')) {
        const links = []
        if (!revoked) {
          links.push({
            id: 'lnk-1',
            corpus_id: 'corp-1',
            participant_a_id: 'p-1',
            participant_a_name: 'Основной',
            participant_a_message_count: 100,
            participant_b_id: 'p-2',
            participant_b_name: 'Запасной',
            participant_b_message_count: 40,
            other_participant_id: 'p-2',
            other_display_name: 'Запасной',
            other_message_count: 40,
            relation_kind: 'same_person_confirmed',
            status: 'active',
            reason: 'Написал о смене аккаунта',
            actor: 'operator',
            revoked_reason: null,
            revoked_by: null,
            revoked_at: null,
            created_at: '2026-12-21T10:00:00+00:00',
          })
        }
        if (created) {
          links.push({
            id: 'lnk-2',
            corpus_id: 'corp-1',
            participant_a_id: 'p-1',
            participant_a_name: 'Основной',
            participant_a_message_count: 100,
            participant_b_id: 'p-3',
            participant_b_name: 'Твинк',
            participant_b_message_count: 15,
            other_participant_id: 'p-3',
            other_display_name: 'Твинк',
            other_message_count: 15,
            relation_kind: 'same_person_suspected',
            status: 'active',
            reason: 'Похожая манера письма',
            actor: 'operator',
            revoked_reason: null,
            revoked_by: null,
            revoked_at: null,
            created_at: '2026-12-22T03:00:00+00:00',
          })
        }
        return new Response(
          JSON.stringify({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            participant_id: 'p-1',
            participant_display_name: 'Основной',
            participant_message_count: 100,
            links,
            revoked_links: revoked
              ? [
                  {
                    id: 'lnk-1',
                    corpus_id: 'corp-1',
                    participant_a_id: 'p-1',
                    participant_a_name: 'Основной',
                    participant_a_message_count: 100,
                    participant_b_id: 'p-2',
                    participant_b_name: 'Запасной',
                    participant_b_message_count: 40,
                    other_participant_id: 'p-2',
                    other_display_name: 'Запасной',
                    other_message_count: 40,
                    relation_kind: 'same_person_confirmed',
                    status: 'revoked',
                    reason: 'Написал о смене аккаунта',
                    actor: 'operator',
                    revoked_reason: 'Ошибка сопоставления',
                    revoked_by: 'operator',
                    revoked_at: '2026-12-22T03:05:00+00:00',
                    created_at: '2026-12-21T10:00:00+00:00',
                  },
                ]
              : [],
            cluster_accounts: [
              {
                id: 'p-1',
                display_name: 'Основной',
                snapshot_message_count: 100,
                is_current: true,
                confirmed_connected: true,
              },
              ...(!revoked
                ? [
                    {
                      id: 'p-2',
                      display_name: 'Запасной',
                      snapshot_message_count: 40,
                      is_current: false,
                      confirmed_connected: true,
                    },
                  ]
                : []),
              ...(created
                ? [
                    {
                      id: 'p-3',
                      display_name: 'Твинк',
                      snapshot_message_count: 15,
                      is_current: false,
                      confirmed_connected: false,
                    },
                  ]
                : []),
            ],
            cluster_total_messages: 100 + (!revoked ? 40 : 0) + (created ? 15 : 0),
            confirmed_cluster_total_messages: 100 + (!revoked ? 40 : 0),
            available_participants: created
              ? []
              : [{ id: 'p-3', display_name: 'Твинк', snapshot_message_count: 15 }],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWithQuery(
      <ParticipantAccountLinksCard
        corpusId="corp-1"
        participantId="p-1"
        snapshotId="snap-1"
        onSelectParticipant={onSelectParticipant}
      />,
    )

    expect(await screen.findByText('Запасной')).toBeTruthy()
    expect(screen.getByText(/2 акк\./i)).toBeTruthy()

    // Jump to linked account
    fireEvent.click(screen.getByRole('button', { name: 'Запасной' }))
    expect(onSelectParticipant).toHaveBeenCalledWith('p-2')

    // Create a suspected link to Твинк
    fireEvent.click(screen.getByRole('button', { name: /Отметить связанный аккаунт/i }))
    fireEvent.change(screen.getByLabelText('Выберите связанный аккаунт'), {
      target: { value: 'p-3' },
    })
    fireEvent.change(screen.getByLabelText('Уровень уверенности связи аккаунтов'), {
      target: { value: 'same_person_suspected' },
    })
    fireEvent.change(screen.getByLabelText('Обоснование связи аккаунтов'), {
      target: { value: 'Похожая манера письма' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Сохранить связь/i }))

    expect(await screen.findByText('Твинк')).toBeTruthy()
    expect(screen.getByText('Гипотеза: возможный твинк')).toBeTruthy()

    // Revoke lnk-1 cleanly
    const revokeButtons = screen.getAllByRole('button', { name: /Снять связь/i })
    fireEvent.click(revokeButtons[0])
    fireEvent.change(screen.getByLabelText('Причина снятия связи'), {
      target: { value: 'Ошибка сопоставления' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Подтвердить снятие/i }))

    await waitFor(() => {
      expect(screen.getByText(/История снятых связей \(1\)/i)).toBeTruthy()
    })
  })
})
