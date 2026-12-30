import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import type { RelationshipPairSummary, RelationshipParticipantBadge } from '../../api/types'
import { DyadMatrixHeatmap } from './PairsVisuals'

const people = Array.from({ length: 8 }, (_, i) => ({
  id: `p${i}`,
  display_name: `Имя${i}`,
})) as RelationshipParticipantBadge[]

function matrix(replies: number) {
  const pairs = people.slice(1).map((other, i) => ({
    participant_a: people[0],
    participant_b: other,
    a_to_b_replies: replies - i,
    b_to_a_replies: 1,
    total_directed_replies: replies - i + 1,
  })) as RelationshipPairSummary[]
  render(
    <DyadMatrixHeatmap
      participants={people}
      pairs={pairs}
      selectedPairKey=""
      onSelectPair={() => {}}
    />,
  )
}

describe('DyadMatrixHeatmap', () => {
  afterEach(cleanup)

  it('shows eight people while the counts stay short', () => {
    matrix(40)
    expect(screen.getAllByRole('rowheader')).toHaveLength(8)
  })

  it('shows six wider columns for long counts and shortens thousands', () => {
    matrix(1240)
    expect(screen.getAllByRole('rowheader')).toHaveLength(6)
    expect(screen.getByText(/Показаны 6 самых активных/)).toBeTruthy()
    const cell = screen.getByRole('button', { name: 'Имя0 отвечает Имя1: 1240' })
    expect(cell.textContent).toBe('1,2к')
  })
})
