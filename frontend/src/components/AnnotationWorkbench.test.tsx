import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { AnnotationWorkbench } from './AnnotationWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('requests the server-bounded 80-message preflight before creating a reference set', async () => {
  const preflight = {
    execution_class: 'SMALL-N RESEARCH', allowed: true, refusal_reason: null,
    snapshot_id: 's1', snapshot_manifest_hash: 'a'.repeat(64),
    estimated_input: {
      units: 3, unit: 'messages', messages: 3, snapshot_messages: 3,
      text_codepoints: 100, text_bytes_upper_bound: 400,
      basis: 'selected_snapshot_membership_with_snapshot_text_upper_bound',
    },
    estimated_output: {
      rows: 12, rows_per_input_assumption: 4, input_unit: 'messages',
      rows_per_message_assumption: 4, bytes: 12288, bytes_per_row_assumption: 1024,
      basis: 'conservative_registry_heuristic',
    },
    peak_memory_strategy: 'Bounded selected annotation set.',
    configured_resource_caps: { max_input_messages: 10000 }, bounded_state: {},
    benchmark_status: 'cap_enforced',
  }
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/corpora/c1/annotation-sets')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/analysis-preflight/human-annotation?selected_messages=80')) {
      return new Response(JSON.stringify(preflight), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(
    <QueryClientProvider client={client}>
      <AnnotationWorkbench corpusId="c1" />
    </QueryClientProvider>,
  )

  expect(await screen.findByText(/Русский пилот разметки ещё не создан/)).toBeVisible()
  expect(await screen.findByLabelText('Оценка ресурсов анализа')).toHaveTextContent('3 сообщений')
  await waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/corpora/c1/analysis-preflight/human-annotation?selected_messages=80',
      undefined,
    )
  })
})
