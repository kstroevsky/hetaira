import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ParticipantScore, ParticipantScoreMessage } from '../../api/types'
import { ParticipantScoreSvg } from './ParticipantScoreSvg'

function message(id: number, own: boolean): ParticipantScoreMessage {
  return {
    message_id: `m${id}`,
    revision_id: `r${id}`,
    external_id: String(id),
    sender_id: own ? 'p1' : 'p2',
    sender_name: own ? 'Анна' : 'Борис',
    sent_at: new Date(Date.UTC(2025, 0, id)).toISOString(),
    excerpt: `Текст ${id}`,
    own,
    status: own ? 'unanswered' : null,
  }
}

const score: ParticipantScore = {
  own_total: 372,
  own_offset: 0,
  own_shown: 2,
  own_answered: 300,
  own_unanswered: 72,
  own_unknown: 0,
  messages: [message(1, true), message(2, false), message(3, true)],
  replies: [{ source_id: 'm2', target_id: 'm1' }],
}

describe('ParticipantScoreSvg', () => {
  it('counts the whole snapshot in the headline and says how much is plotted', () => {
    const open = vi.fn()
    render(
      <ParticipantScoreSvg
        participantId="p1"
        participantName="Анна"
        score={score}
        topPartners={[]}
        onOpenMessage={open}
      />,
    )

    expect(screen.getByRole('heading', { name: 'Без ответа 72 из 372 реплик' })).toBeTruthy()
    expect(screen.getByText(/Показаны последние 2 реплики из 372/)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /^№ 2, Борис/ }))
    expect(open).toHaveBeenCalledWith(expect.objectContaining({ message_id: 'm2' }))
  })
})
