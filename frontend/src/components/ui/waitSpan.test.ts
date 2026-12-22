import { expect, it } from 'vitest'

import { mostRepliesSpan } from './waitSpan'

it('finds the shortest span that holds nine replies out of ten', () => {
  const points = [
    { minutes: 1, replies: 1 },
    { minutes: 3, replies: 25 },
    { minutes: 5, replies: 27 },
    { minutes: 400, replies: 1 },
  ]
  expect(mostRepliesSpan(points)).toEqual({ text: '3–5 минут', count: 52, total: 54 })
  expect(mostRepliesSpan([{ minutes: 2, replies: 1 }, { minutes: 240, replies: 1 }])?.text).toBe(
    'время от 2 мин до 4 ч',
  )
  expect(mostRepliesSpan([])).toBeNull()
})
