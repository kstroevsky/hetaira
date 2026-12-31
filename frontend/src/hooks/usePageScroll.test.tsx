import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'

import { usePageScroll } from './usePageScroll'

afterEach(cleanup)

function Page({ section, part }: { section: string; part: string }) {
  const { boxRef, onScroll } = usePageScroll(section, part)
  return <div data-testid="box" ref={boxRef} onScroll={onScroll} />
}

it('keeps the place of each part and starts a new section from the top', () => {
  const view = render(<Page section="Корпусы" part="list" />)
  const box = view.getByTestId('box')
  box.scrollTop = 900
  fireEvent.scroll(box)

  view.rerender(<Page section="Корпусы" part="main" />)
  expect(box.scrollTop).toBe(0)
  fireEvent.scroll(box)

  view.rerender(<Page section="Корпусы" part="list" />)
  expect(box.scrollTop).toBe(900)

  view.rerender(<Page section="Обзор" part="list" />)
  expect(box.scrollTop).toBe(0)
})
