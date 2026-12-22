import { expect, it } from 'vitest'

import { dateTimeRu } from './formatRu'

it('reads a time without a zone as UTC, wherever the browser is', () => {
  expect(dateTimeRu('2025-04-12T15:57:00')).toBe(dateTimeRu('2025-04-12T15:57:00Z'))
  expect(dateTimeRu('2025-04-12T15:57:00')).toContain('15:57')
  expect(dateTimeRu('2025-04-12T15:57:00+02:00')).toContain('13:57')
})
