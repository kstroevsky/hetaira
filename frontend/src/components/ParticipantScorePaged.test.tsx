// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ParticipantScore } from '../api/types'
import { ParticipantScorePaged } from './ParticipantScorePaged'

function scorePage(offset: number, shown: number): ParticipantScore {
  return {
    own_total: 30,
    own_offset: offset,
    own_shown: shown,
    own_answered: 0,
    own_unanswered: 30,
    own_unknown: 0,
    replies: [],
    messages: Array.from({ length: shown }, (_, index) => ({
      message_id: `${offset}-${index}`,
      revision_id: 'r',
      external_id: `${offset}-${index}`,
      sender_id: 'p1',
      sender_name: 'Анна',
      sent_at: new Date(Date.UTC(2025, 0, 1, 12, index)).toISOString(),
      excerpt: offset === 0 ? 'новая' : 'старая',
      own: true,
      status: 'unanswered',
    })),
  }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('ParticipantScorePaged', () => {
  it('steps to the older turns and back without asking for the latest page again', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(async () => new Response(JSON.stringify(scorePage(16, 14))))
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ParticipantScorePaged
          corpusId="c1"
          snapshotId="s1"
          includeLinkedAccounts={false}
          participantId="p1"
          participantName="Анна"
          latest={scorePage(0, 16)}
          topPartners={[]}
        />
      </QueryClientProvider>,
    )
    const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement
    expect(screen.getByText('15–30 из 30')).toBeTruthy()
    expect(button('Позже').disabled).toBe(true)

    fireEvent.click(button('Раньше'))
    await waitFor(() => expect(screen.getByText('1–14 из 30')).toBeTruthy())
    expect(button('Раньше').disabled).toBe(true)
    expect(String(fetchSpy.mock.calls[0][0])).toBe(
      '/api/corpora/c1/participants/p1/score?snapshot_id=s1&page=1',
    )

    fireEvent.click(button('Позже'))
    expect(screen.getByText('15–30 из 30')).toBeTruthy()
    expect(fetchSpy).toHaveBeenCalledTimes(1)
  })
})
