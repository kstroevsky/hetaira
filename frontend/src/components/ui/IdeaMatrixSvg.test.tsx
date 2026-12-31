import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { ContinuingThreadDetail, ContinuingThreadTurn } from '../../api/types'
import { IdeaMatrixSvg } from './IdeaMatrixSvg'

afterEach(cleanup)

function turn(index: number): ContinuingThreadTurn {
  return {
    membership_id: `membership-${index}`,
    message_id: `message-${index}`,
    transition_kind: 'attention',
    branch_label: 'main',
    sender_name: `Участник ${index}`,
    sender_identity_status: 'resolved',
    text: `Синтетическая реплика ${index}`,
    source_anchor: {
      corpus_id: 'c1',
      snapshot_id: 's1',
      message_id: `message-${index}`,
      revision_id: `revision-${index}`,
    },
  } as ContinuingThreadTurn
}

// Three episodes with two long silences between them.
const detail = {
  title: 'Синтетическая ветка',
  episodes: [1, 2, 3].map((index) => ({
    episode_index: index,
    started_at: `2026-0${index * 3}-01T10:00:00Z`,
    ended_at: `2026-0${index * 3}-01T11:00:00Z`,
    turn_count: 1,
    gap_hours_since_previous: index === 1 ? null : 2000,
    is_long_gap: index !== 1,
    turns: [turn(index)],
  })),
  branches: [],
  links: [],
} as unknown as ContinuingThreadDetail

it('does not count pauses as episodes in the spoken summary', () => {
  render(<IdeaMatrixSvg detail={detail} onOpenSourceAnchor={() => undefined} />)
  expect(
    screen.getByRole('group', { name: 'Траектория ветки «Синтетическая ветка»: 3 реплики, 3 эпизода' }),
  ).toBeInTheDocument()
})

it('reads and opens quotes from the keyboard without changing the layout', () => {
  const onOpen = vi.fn()
  const { container } = render(<IdeaMatrixSvg detail={detail} onOpenSourceAnchor={onOpen} />)
  const marks = screen.getAllByRole('button')
  const strip = container.querySelector('.hx-quote-strip')

  expect(marks.map((mark) => mark.getAttribute('tabindex'))).toEqual(['0', '-1', '-1'])
  expect(strip).not.toHaveTextContent('Синтетическая реплика')
  expect(screen.getByText(/^Наведите на знак/)).toBeInTheDocument()

  fireEvent.focus(marks[0])
  expect(strip).toHaveTextContent('Синтетическая реплика 1')

  fireEvent.keyDown(marks[0], { key: 'ArrowRight' })
  expect(marks[1]).toHaveFocus()
  expect(strip).toHaveTextContent('Синтетическая реплика 2')
  expect(marks.map((mark) => mark.getAttribute('tabindex'))).toEqual(['-1', '0', '-1'])

  fireEvent.keyDown(marks[1], { key: 'End' })
  fireEvent.keyDown(marks[2], { key: 'ArrowRight' })
  expect(marks[2]).toHaveFocus()

  fireEvent.keyDown(marks[2], { key: 'Enter' })
  expect(onOpen).toHaveBeenCalledWith({
    corpusId: 'c1',
    snapshotId: 's1',
    messageId: 'message-3',
    revisionId: 'revision-3',
  })
  // The same element stays in place, so nothing below the chart moves.
  expect(container.querySelector('.hx-quote-strip')).toBe(strip)
})
