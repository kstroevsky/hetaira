import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it } from 'vitest'

import { Tabs } from './Tabs'

afterEach(cleanup)

function Example() {
  const [value, setValue] = useState<'one' | 'two' | 'three'>('one')
  return (
    <Tabs
      label="Пример"
      value={value}
      tabs={[
        { id: 'one', label: 'Первая' },
        { id: 'two', label: 'Вторая', disabled: true },
        { id: 'three', label: 'Третья' },
      ]}
      onChange={setValue}
    />
  )
}

it('has one Tab stop, and the arrow keys skip a disabled tab and wrap around', () => {
  render(<Example />)
  const tab = (name: string) => screen.getByRole('tab', { name })
  expect(screen.getAllByRole('tab').map((item) => item.tabIndex)).toEqual([0, -1, -1])

  fireEvent.keyDown(tab('Первая'), { key: 'ArrowRight' })
  expect(tab('Третья')).toHaveAttribute('aria-selected', 'true')
  expect(tab('Третья')).toHaveFocus()
  fireEvent.keyDown(tab('Третья'), { key: 'ArrowRight' })
  expect(tab('Первая')).toHaveFocus()
})
