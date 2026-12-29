import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { ScrollArea } from './ScrollArea'

let resized: () => void

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resized = callback
      }
      observe() {}
      disconnect() {}
    },
  )
})
afterEach(() => vi.unstubAllGlobals())

function size(element: HTMLElement, inner: number, outer: number) {
  Object.defineProperty(element, 'scrollWidth', { configurable: true, value: inner })
  Object.defineProperty(element, 'clientWidth', { configurable: true, value: outer })
  act(() => resized())
}

it('takes focus and names itself only while there is something to scroll to', () => {
  const { container } = render(
    <ScrollArea label="Позиции по месяцам">
      <table />
    </ScrollArea>,
  )
  const area = container.firstElementChild as HTMLElement
  size(area, 300, 300)
  expect(area.tabIndex).toBe(-1)
  expect(screen.queryByRole('group')).toBeNull()

  size(area, 800, 300)
  expect(screen.getByRole('group', { name: 'Позиции по месяцам. Прокручивается вбок' }).tabIndex).toBe(0)
  expect(area.dataset.overflow).toBe('start')

  area.scrollLeft = 200
  fireEvent.scroll(area)
  expect(area.dataset.overflow).toBe('middle')
  area.scrollLeft = 500
  fireEvent.scroll(area)
  expect(area.dataset.overflow).toBe('end')
})
