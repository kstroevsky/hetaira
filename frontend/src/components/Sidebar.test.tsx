import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { Sidebar } from './Sidebar'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderSidebar(status: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ calculated_run_types: [], stale_run_types: [], status: 'idle', ...status })),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <Sidebar active="Обзор" onChange={vi.fn()} corpusId="c1" />
    </QueryClientProvider>,
  )
}

describe('Sidebar methods status', () => {
  it.each([
    ['расчётов пока нет', {}],
    ['рассчитано 2 из 13', { calculated_run_types: ['conversation-graph', 'linguistic-analysis'] }],
    [
      '2 расчёта устарели',
      {
        calculated_run_types: ['conversation-graph', 'linguistic-analysis'],
        stale_run_types: ['conversation-graph', 'linguistic-analysis'],
      },
    ],
    ['идёт пересчёт', { status: 'running' }],
  ])('sums the folded methods up as «%s»', async (text, status) => {
    renderSidebar(status)
    expect(await screen.findByText(text)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Граф диалога' })).toBeNull()
  })
})
