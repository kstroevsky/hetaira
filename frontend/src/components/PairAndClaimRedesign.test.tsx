import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { RelationshipAlignmentEpisode, RelationshipPairAtlas } from '../api/types'
import { RelationshipAtlasView } from './RelationshipAtlasView'

const A = { id: 'p-a', display_name: 'Анна', initials: 'АН' }
const B = { id: 'p-b', display_name: 'Борис', initials: 'БО' }

function episode(index: number): RelationshipAlignmentEpisode {
  const id = `m${index}`
  return {
    origin: 'discourse_relation',
    relation_type: 'ACCEPTS',
    status: 'provisional',
    speaker_id: A.id,
    speaker_name: A.display_name,
    target_speaker_id: B.id,
    target_speaker_name: B.display_name,
    message_id: id,
    revision_id: `r${index}`,
    sent_at: `2025-01-01T10:${String(index).padStart(2, '0')}:00Z`,
    excerpt: `Синтетическая реплика ${index}`,
    source_anchor: { corpus_id: 'c1', snapshot_id: 's1', message_id: id, revision_id: `r${index}` },
  }
}

function atlas(alignment: Partial<RelationshipPairAtlas['expressed_alignment']>, replies = 4) {
  return {
    corpus_id: 'c1',
    snapshot_id: 's1',
    pair_key: 'p-a:p-b',
    topic_thread_key: null,
    topic_thread_title: null,
    available_topics: [],
    participant_a: A,
    participant_b: B,
    interaction_status: 'observed',
    availability_note: '',
    engagement: {
      total_directed_replies: replies,
      a_to_b_replies: replies,
      b_to_a_replies: 0,
      a_initiations: 1,
      b_initiations: 0,
      sustained_exchange_count: 0,
      median_a_to_b_latency_seconds: 60,
      median_b_to_a_latency_seconds: null,
      substantive_turn_count: 0,
      substantive_turn_share: 0,
      episodes: [],
    },
    expressed_alignment: {
      status: 'observed',
      note: 'Синтетическая заметка.',
      agreeing_count: 0,
      disagreeing_count: 0,
      uncertain_or_repair_count: 0,
      agreeing_episodes: [],
      disagreeing_episodes: [],
      uncertain_or_repair_episodes: [],
      ...alignment,
    },
    baseline: {
      scope_snapshot_id: 's1',
      a_total_messages: replies,
      a_total_explicit_replies: replies,
      a_full_snapshot_to_b_replies: replies,
      a_share_directed_to_b: 1,
      b_total_messages: 0,
      b_total_explicit_replies: 0,
      b_full_snapshot_to_a_replies: 0,
      b_share_directed_to_a: null,
    },
    triad_episodes: [],
    live_claims: { items: [], available_lenses: [], all_lenses: [], participants: [A, B], lens: null },
  }
}

function renderPair(detail: () => unknown, onRun?: () => void) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 })
      if (init?.method === 'POST') {
        onRun?.()
        return json({ id: 'run-1' })
      }
      if (url.includes('/relationships/')) return json(detail())
      if (url.includes('/relationships')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 's1',
          participants: [A, B],
          pairs: [
            {
              pair_key: 'p-a:p-b',
              participant_a: A,
              participant_b: B,
              total_directed_replies: 4,
              a_to_b_replies: 4,
              b_to_a_replies: 0,
              live_claim_count: 0,
            },
          ],
        })
      }
      return new Response('{}', { status: 404 })
    }),
  )
  const onPin = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RelationshipAtlasView
        corpusId="c1"
        selectedPairKey="p-a:p-b"
        topicThreadKey=""
        lens=""
        onSelectPair={vi.fn()}
        onTopicChange={vi.fn()}
        onLensChange={vi.fn()}
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
        onOpenSavedInvestigation={vi.fn()}
        onPinEvidence={onPin}
      />
    </QueryClientProvider>,
  )
  return onPin
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows the new labels as soon as the calculation ends', async () => {
  let calculated = false
  renderPair(
    () =>
      calculated
        ? atlas({ agreeing_count: 1, agreeing_episodes: [episode(1)] })
        : atlas({ status: 'unavailable' }),
    () => {
      calculated = true
    },
  )
  fireEvent.click(await screen.findByRole('button', { name: /Рассчитать согласие/ }))
  const labels = await screen.findByLabelText('Реплики с метками')
  expect(within(labels).getByText('Синтетическая реплика 1')).toBeVisible()
  await waitFor(() =>
    expect(screen.queryByText('Согласны ли они, пока неизвестно')).not.toBeInTheDocument(),
  )
})

it('lists a reply with two labels once, says labels are unchecked and pins it as evidence', async () => {
  const both = [episode(1)]
  const onPin = renderPair(() =>
    atlas({
      agreeing_count: 1,
      disagreeing_count: 1,
      agreeing_episodes: both,
      disagreeing_episodes: both,
    }),
  )
  const labels = within(await screen.findByLabelText('Реплики с метками'))
  expect(labels.getAllByText('Синтетическая реплика 1')).toHaveLength(1)
  expect(labels.getByText('Согласие и возражение')).toBeVisible()
  expect(labels.getByText(/человек их ещё не проверил/)).toBeVisible()
  expect(screen.getByText('Среди ответов есть и возражения, и согласие')).toBeVisible()
  fireEvent.click(labels.getByRole('button', { name: 'В доказательства' }))
  expect(onPin).toHaveBeenCalledWith(expect.objectContaining({ message_id: 'm1', role: 'support' }))
})

it('says when the reply chart is cut and shows the rest on request', async () => {
  const many = Array.from({ length: 30 }, (_, i) => episode(i + 1))
  renderPair(() => atlas({ agreeing_count: 35, agreeing_episodes: many }, 40))
  const chart = within(await screen.findByLabelText('Хронологическая лестница обмена'))
  expect(chart.getByText(/Показаны первые 28 из 30 ответов/)).toBeVisible()
  fireEvent.click(chart.getByRole('button', { name: 'Показать все' }))
  expect(chart.getByText(/Показаны все ответы: 30/)).toBeVisible()
  expect(screen.getByText(/меток скрыто: 5/)).toBeVisible()
})
