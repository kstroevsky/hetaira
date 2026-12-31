import { expect, it } from 'vitest'

import { unitSquares } from './unitSquares'

it('draws one square per item while they fit', () => {
  expect(unitSquares([17, 12, 131])).toEqual({ perSquare: 1, squares: [17, 12, 131] })
})

it('keeps a small group visible when squares stand for many items', () => {
  const { perSquare, squares } = unitSquares([1, 0, 1999], 160)
  expect(perSquare).toBe(13)
  expect(squares).toEqual([1, 0, 154])
})
