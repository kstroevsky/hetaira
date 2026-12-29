import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { MessageItem, ReplyActivity } from '../../api/types'
import { SessionReplyRibbon } from './SessionReplyRibbon'

const message = (id: string, sentAt: string, replyCount: number): MessageItem => ({
  id,
  external_id: id,
  sender_id: 'p1',
  sender_name: 'Анна',
  sender_initials: 'А',
  sent_at: sentAt,
  text: `Синтетическая реплика ${id}`,
  reply_count: replyCount,
  selected: false,
  attachments: [],
})
const activity: ReplyActivity = {
  day_basis: 'stored_sent_at_utc',
  days: [
    { date: '2025-01-01', answered: 0, unanswered: 1, outcome_unknown: 0, unresolved_sender: 0, first_message_id: 'a' },
    { date: '2025-01-03', answered: 1, unanswered: 0, outcome_unknown: 0, unresolved_sender: 0, first_message_id: 'b' },
  ],
  message_outcomes: [
    { message_id: 'a', state: 'unanswered' },
    { message_id: 'b', state: 'answered' },
  ],
}
const totals = {
  before: { eligible: 1200, confirmed: 300, unresolved: 100 },
  after: { eligible: 1000, confirmed: 900, unresolved: 0 },
}

afterEach(cleanup)

describe('SessionReplyRibbon', () => {
  it('takes the state of a reply from the snapshot, not from reply_count', () => {
    const onSelectMessage = vi.fn()
    render(
      <SessionReplyRibbon
        activity={activity}
        messages={[message('a', '2025-01-01T10:00:00Z', 1), message('b', '2025-01-03T10:00:00Z', 0)]}
        splitAtIso="2025-01-02T00:00:00Z"
        onSelectMessage={onSelectMessage}
      />,
    )
    const first = screen.getByRole('button', { name: /#a .*Явного ответа нет/ })
    expect(screen.getByRole('button', { name: /#b .*Ответ есть/ })).toHaveClass('replied-late')
    fireEvent.click(first)
    expect(onSelectMessage).toHaveBeenCalledWith('a')

    fireEvent.click(screen.getByRole('button', { name: 'По дням' }))
    expect(screen.getByRole('slider', { name: /Ответы по времени/ })).toBeInTheDocument()
  })

  it.each([
    ['messages of another snapshot are withheld', activity, undefined],
    ['a loaded message is missing', activity, [message('a', '2025-01-01T10:00:00Z', 0)]],
    ['the archive is too large', { ...activity, message_outcomes: null }, [message('a', '2025-01-01T10:00:00Z', 0)]],
  ])('shows only the by-day view when %s', (_case, data, messages) => {
    render(<SessionReplyRibbon activity={data as ReplyActivity} messages={messages} />)
    expect(screen.queryByRole('button', { name: 'По репликам' })).toBeNull()
    expect(screen.getByRole('slider', { name: /Ответы по времени/ })).toBeInTheDocument()
  })

  it('opens a conversation by its date and shows the words that set it apart', () => {
    const onSelectMessage = vi.fn()
    const messages = [message('a', '2025-01-01T10:00:00Z', 0), message('b', '2025-01-03T10:00:00Z', 1)]
    const { rerender } = render(
      <SessionReplyRibbon
        activity={{
          ...activity,
          talk_words: [
            { first_message_id: 'a', words: ['стенд', 'миграция'] },
            { first_message_id: 'b', words: [] },
          ],
        }}
        messages={messages}
        totals={totals}
        splitAtIso="2025-01-02T00:00:00Z"
        onSelectMessage={onSelectMessage}
      />,
    )
    expect(screen.getByText('стенд, миграция')).toBeVisible()
    expect(screen.getByText(/Это подсказка, а не тема/)).toBeVisible()
    expect(screen.getByText(/^До 2 января 2025/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Открыть разговор: 3 января 2025' }))
    expect(onSelectMessage).toHaveBeenCalledWith('b')

    // The boundary stands after the only message of its day, so that day is in the first period
    rerender(
      <SessionReplyRibbon
        activity={activity}
        messages={messages}
        totals={totals}
        splitAtIso="2025-01-01T12:00:00Z"
      />,
    )
    expect(screen.getByText(/^По 1 января 2025/)).toBeVisible()
    expect(screen.queryByText(/Это подсказка, а не тема/)).toBeNull()
  })

  it('takes the period numbers from the whole snapshot', () => {
    render(<SessionReplyRibbon activity={activity} totals={totals} splitAtIso="2025-01-02T00:00:00Z" />)
    expect(screen.getByText(/^800 из 1.200$/)).toBeVisible()
    expect(screen.getByText(/^100 из 1.000$/)).toBeVisible()
  })
})
