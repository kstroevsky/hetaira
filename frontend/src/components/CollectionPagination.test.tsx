import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'

import { CollectionPagination } from './CollectionPagination'
import { usePagedItems } from './pagedCollection'

afterEach(() => cleanup())

function Fixture({ total }: { total: number }) {
  const values = Array.from({ length: total }, (_, index) => `item-${index + 1}`)
  const pagination = usePagedItems(values, 3)
  return (
    <>
      <div>{pagination.items.join(' · ')}</div>
      <CollectionPagination label="элементы" pagination={pagination} />
    </>
  )
}

it('pages a large collection without dropping the total population', () => {
  render(<Fixture total={7} />)

  expect(screen.getByText('item-1 · item-2 · item-3')).toBeVisible()
  expect(screen.getByText('1–3 из 7')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Дальше' }))
  expect(screen.getByText('item-4 · item-5 · item-6')).toBeVisible()
  expect(screen.getByText('4–6 из 7')).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Дальше' }))
  expect(screen.getByText('item-7')).toBeVisible()
  expect(screen.getByText('7–7 из 7')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Дальше' })).toBeDisabled()
})

it('clamps the active page when refreshed data becomes shorter', () => {
  const view = render(<Fixture total={7} />)
  fireEvent.click(screen.getByRole('button', { name: 'Дальше' }))
  fireEvent.click(screen.getByRole('button', { name: 'Дальше' }))

  view.rerender(<Fixture total={2} />)

  expect(screen.getByText('item-1 · item-2')).toBeVisible()
  expect(screen.queryByRole('navigation', { name: 'Страницы: элементы' })).not.toBeInTheDocument()
})
