import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { SemanticStateWorkbench } from './SemanticStateWorkbench'

afterEach(() => cleanup())

it('submits an explicit pinned embedding feature-set selector', async () => {
  const requests: Array<{ url: string; init?: RequestInit }> = []
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    requests.push({ url: String(input), init })
    if (init?.method === 'POST') {
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    return new Response('not built', { status: 404 })
  }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticStateWorkbench corpusId="corpus-1" />
    </QueryClientProvider>,
  )

  fireEvent.change(await screen.findByLabelText('Репрезентация'), {
    target: { value: 'sentence_embedding' },
  })
  fireEvent.change(screen.getByLabelText('ID набора признаков'), {
    target: { value: 'feature-set-1' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Построить модели' }))

  await waitFor(() => {
    const request = requests.find((item) => item.init?.method === 'POST')
    expect(request).toBeDefined()
    expect(JSON.parse(String(request?.init?.body))).toEqual({
      representation: 'sentence_embedding',
      feature_set_id: 'feature-set-1',
    })
  })
})

it('labels a legacy artifact without dependency identity instead of crashing', async () => {
  const legacy = {
    artifact_id: 'legacy-artifact',
    content_hash: 'legacy-hash',
    analysis_version: 'semantic-state-dynamics@0.1.0',
    corpus_id: 'corpus-1',
    snapshot_id: 'snapshot-1',
    semantic_change: { status: 'unavailable', terms: [] },
    topic_challengers: { models: {}, agreement: null },
    change_points: { message_activity: [] },
    conversation_states: { status: 'unavailable' },
    guardrail: 'Legacy result.',
  }
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(legacy), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <SemanticStateWorkbench corpusId="corpus-1" />
    </QueryClientProvider>,
  )

  expect(await screen.findByText('Зависимость: legacy_unresolved')).toBeVisible()
})
