import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'

import { MultiSeriesLineChart } from './D3ScientificCharts'

afterEach(cleanup)

function tickLabels(values: number[]): string[] {
  const { container } = render(
    <MultiSeriesLineChart
      labels={values.map((_, i) => `шаг ${i}`)}
      series={[{ id: 's', label: 'Ряд', tone: 'accent', values }]}
      ariaLabel="Ряд"
    />,
  )
  const labels = [...container.querySelectorAll('text[text-anchor="end"]')].map(
    (node) => node.textContent ?? '',
  )
  cleanup()
  return labels
}

it.each([
  ['flat', [0, 0, 0]],
  ['noise around zero', [0.0001, -0.0003, 0.0002]],
  ['small change', [0.51, 0.53, 0.52]],
  ['whole numbers', [3, 40, 90]],
  ['large values', [1200, 5400, 9100]],
])('gives every tick its own label: %s', (_name, values) => {
  const labels = tickLabels(values)
  expect(labels.length).toBeGreaterThan(1)
  expect(new Set(labels).size).toBe(labels.length)
})

it('does not zoom in on noise', () => {
  const ticks = tickLabels([0.0001, -0.0003, 0.0002]).map(Number)
  expect(Math.max(...ticks) - Math.min(...ticks)).toBeGreaterThanOrEqual(0.04)
})
