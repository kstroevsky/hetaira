import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'

import type { RelationshipPairSummary, RelationshipParticipantBadge } from '../../api/types'
import { DyadMatrixHeatmap } from './PairsVisuals'

const people = [
  { id: 'a', display_name: 'Анна К.' },
  { id: 'b', display_name: 'Анна К. (телефон)' },
  { id: 'c', display_name: 'Борис Л.' },
] as RelationshipParticipantBadge[]
const pair = (x: number, y: number, there: number, back: number) =>
  ({
    pair_key: `${people[x].id}:${people[y].id}`,
    participant_a: people[x],
    participant_b: people[y],
    a_to_b_replies: there,
    b_to_a_replies: back,
    total_directed_replies: there + back,
  }) as RelationshipPairSummary

it('is one Tab stop: arrows move between the cells and skip the diagonal', () => {
  const onSelectPair = vi.fn()
  render(
    <DyadMatrixHeatmap
      participants={people}
      pairs={[pair(0, 1, 5, 4), pair(0, 2, 3, 2), pair(1, 2, 1, 0)]}
      selectedPairKey=""
      onSelectPair={onSelectPair}
    />,
  )
  const grid = screen.getByRole('grid')
  expect(within(grid).getAllByRole('columnheader').slice(1).map((cell) => cell.textContent)).toEqual(['АК', 'Ат', 'Бо'])
  expect(within(grid).getByRole('rowheader', { name: 'Анна К. (телефон)' })).toBeTruthy()
  expect(within(grid).getAllByRole('button').filter((cell) => cell.tabIndex === 0)).toHaveLength(1)

  const focused = () => document.activeElement?.getAttribute('aria-label')
  const press = (key: string) => fireEvent.keyDown(document.activeElement as Element, { key })
  within(grid).getByRole('button', { name: 'Анна К. отвечает Анна К. (телефон): 5' }).focus()
  press('ArrowDown')
  expect(focused()).toBe('Борис Л. отвечает Анна К. (телефон): 0')
  press('ArrowLeft')
  expect(focused()).toBe('Борис Л. отвечает Анна К.: 2')
  press('ArrowRight')
  press('ArrowRight')
  expect(focused()).toBe('Борис Л. отвечает Анна К. (телефон): 0')
  press('Home')
  press('ArrowUp')
  expect(focused()).toBe('Анна К. (телефон) отвечает Анна К.: 4')

  fireEvent.click(document.activeElement as Element)
  expect(onSelectPair).toHaveBeenCalledWith('a:b')
})
