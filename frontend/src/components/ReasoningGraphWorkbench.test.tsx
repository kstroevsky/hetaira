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

it('shows the words of an abstained pair and why there is no link', async () => {
  const span = (revision_id: string, start_codepoint: number, end_codepoint: number) => ({
    object_type: 'span',
    object_id: `s-${revision_id}`,
    revision_id,
    start_codepoint,
    end_codepoint,
  })
  const component = (id: string, revision: string, start: number, end: number) => ({
    id: `c-${id}`,
    proposition_id: id,
    component_type: 'CLAIM',
    status: 'provisional',
    evidence: [span(revision, start, end)],
  })
  const graph = {
    validity_report: makeValidityReport(),
    run: { id: 'run-1', snapshot_id: 's1', status: 'completed', completed_at: '2026-09-27T06:01:00Z', tasks: [] },
    propositions: [],
    relations: [],
    argument_components: [component('a', 'r1', 2, 14), component('b', 'r2', 0, 5), component('z', 'r9', 0, 5)],
    relation_candidates: [
      {
        id: 'k1',
        source_proposition_id: 'a',
        target_proposition_id: 'b',
        accepted_relation: null,
        proposal_eligible: false,
        eligibility_reasons: [],
        abstention_reasons: ['no_target_bound_argument_cue'],
        status: 'provisional',
        evidence: [],
      },
    ],
    nli_challengers: [],
    guardrail: 'structure_only',
  }
  const message = (revision_id: string, external_id: string, text: string) => ({
    id: `m-${external_id}`, revision_id, external_id, text, sender_name: 'Аня', sent_at: '2026-01-01T10:00:00',
  })
  const asked: string[][] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith('/reasoning-graph'))
        return new Response(JSON.stringify(graph), { status: 200 })
      if (String(input).endsWith('/api/corpora/c1/snapshots/s1/revisions/lookup')) {
        asked.push(JSON.parse(String(init?.body)).revision_ids)
        return new Response(
          // The emoji is one code point but two UTF-16 units.
          JSON.stringify({ items: [message('r1', '7', '😀 Первый кусок, второй'), message('r2', '6', 'Вопрос')] }),
          { status: 200 },
        )
      }
      return new Response('not found', { status: 404 })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <ReasoningGraphWorkbench corpusId="c1" />
      </TooltipProvider>
    </QueryClientProvider>,
  )

  expect(await screen.findByText('Первый кусок', { selector: 'p' })).toBeVisible()
  expect(
    screen.getByText(/№ 7 отвечает на № 6\. Почему нет связи: нет слов, которые прямо связывают/),
  ).toBeVisible()
  expect(screen.getByText('Связей программа не предложила')).toBeVisible()
  expect(screen.getByText('Завершён 27.09.2026')).toBeVisible()
  // Exactly what is on screen is asked for; a revision that did not come is said to be missing.
  expect(asked).toEqual([['r1', 'r2', 'r9']])
  expect(screen.getByText('Текст этой реплики не загружен')).toBeInTheDocument()
})
