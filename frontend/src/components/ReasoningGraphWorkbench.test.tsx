import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { makeValidityReport } from '../test/validity'
import { TooltipProvider } from './MetricTip'
import { ReasoningGraphWorkbench } from './ReasoningGraphWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('does not present fragments without a marker as detected claims', async () => {
  const types = ['PREMISE', 'EVIDENCE', 'EVIDENCE', ...Array<string>(6).fill('CLAIM')]
  const graph = {
    run: {
      id: 'run-1',
      snapshot_id: 'snapshot-1',
      run_type: 'reasoning-graph',
      status: 'completed',
      progress: 1,
      configuration: {},
      started_at: '2026-09-27T06:00:00Z',
      completed_at: '2026-09-27T06:01:00Z',
      error: null,
      tasks: [],
      validity_report: makeValidityReport(),
    },
    propositions: types.map((_, i) => ({ id: `p${i}`, text: `Синтетический фрагмент ${i}`, type: 'claim' })),
    relations: [],
    argument_components: types.map((component_type, i) => ({
      id: `c${i}`,
      proposition_id: `p${i}`,
      component_type,
      status: 'provisional',
      evidence: [],
    })),
    relation_candidates: [],
    nli_challengers: [],
    guardrail: 'structure_only',
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) =>
      String(input).endsWith('/reasoning-graph')
        ? new Response(JSON.stringify(graph), { status: 200 })
        : new Response('not found', { status: 404 }),
    ),
  )

  const { container } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <ReasoningGraphWorkbench corpusId="c1" />
      </TooltipProvider>
    </QueryClientProvider>,
  )

  expect(
    await screen.findByText(/Основание или свидетельство отмечено в 3 из 9 фрагментов/),
  ).toBeVisible()
  expect(screen.getByText(/Маркера нет: 6/)).toBeVisible()
  expect(container.querySelectorAll('.hx-units .hx-u-hollow')).toHaveLength(6)
  expect(container.querySelectorAll('.hx-units .hx-u-pro')).toHaveLength(1)
  expect(container.querySelectorAll('.hx-units .hx-u-ink')).toHaveLength(2)
})
