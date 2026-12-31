import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'

import { MarkHint } from './MarkHint'

afterEach(cleanup)

it('words the hint for a mouse and for a finger', () => {
  render(<MarkHint on="на точку" what="реплику" />)
  expect(screen.getByText('Наведите на точку, чтобы прочитать реплику; нажмите, чтобы открыть')).toHaveClass(
    'hx-hint-mouse',
  )
  expect(screen.getByText('Нажмите на точку, чтобы открыть реплику')).toHaveClass('hx-hint-touch')
})

it('does not promise to open a message that cannot be opened', () => {
  render(<MarkHint on="на точку" what="реплику" opens={false} />)
  expect(screen.getByText('Наведите на точку, чтобы прочитать реплику')).toBeInTheDocument()
  expect(screen.getByText('Нажмите на точку, чтобы прочитать реплику')).toBeInTheDocument()
})
