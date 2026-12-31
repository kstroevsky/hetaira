import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import type { MessageItem } from '../../api/types'
import { SavedInvestigationsView } from './SavedStudiesView'

const DAYS = ['2025-01-10', '2025-02-10', '2025-03-10']
const COUNTS = [2, 4, 1]

/** Three synthetic conversations; the second one is the longest. */
const messages = DAYS.flatMap((day, talk) =>
  Array.from({ length: COUNTS[talk] }, (_, index) => {
    const n = COUNTS.slice(0, talk).reduce((sum, count) => sum + count, 0) + index + 1
    return {
      id: `m${n}`,
      external_id: String(n),
      sender_id: 'p1',
      sender_name: 'Анна',
      sent_at: `${day}T10:0${index}:00`,
      text: `Синтетическая реплика ${n}`,
    }
  }),
) as unknown as MessageItem[]

const evidence = (n: number, role = 'support') => ({
  id: `e${n}-${role}`,
  role,
  message_id: `m${n}`,
  revision_id: `r${n}`,
  external_id: String(n),
  sender_name: 'Анна',
  sent_at: messages[n - 1].sent_at,
  text: `Синтетическая реплика ${n}`,
  note: '',
})

const study = (over: Record<string, unknown> = {}) => ({
  id: 'inv-1',
  corpus_id: 'c1',
  title: 'Синтетическое исследование',
  question: 'Что изменилось?',
  notes: '',
  pinned_snapshot_id: 'snap-old',
  pinned_snapshot_manifest_hash: 'abcdef1234567890',
  latest_snapshot_id: 'snap-old',
  newer_snapshot_available: false,
  live_claim_status_changed: false,
  pinned_revisions: [
    {
      revision: {
        id: 'rev-1',
        corpus_id: 'c1',
        snapshot_id: 'snap-old',
        interpretation_key: 'k1',
        version: 1,
        claim: 'Синтетический вывод.',
        subject_type: 'participant',
        subject_id: 'p1',
        lens: 'social',
        status: 'accepted',
        scope_statement: 'Снимок',
        alternative_explanation: '',
        next_question: '',
        placements: [],
      },
      evidence_set: { id: 'es-1', items: [evidence(1), evidence(7, 'exception')] },
      comparison: null,
      challenges: [],
      revision_history: [],
    },
  ],
  ...over,
})

const portrait = (id: string, count: number, change: number, low: number, high: number) => ({
  snapshot_id: id,
  coverage: { total_messages: count },
  reply_activity: {
    days: [],
    message_outcomes: messages
      .slice(0, count)
      .map((message) => ({ message_id: message.id, state: 'answered' })),
  },
  period_comparison: {
    available: true,
    split_at: `${id}-split`,
    all_participants: {
      result: {
        pooled_before_pp: 50,
        pooled_after_pp: 50 + change,
        total_change_pp: change,
        missingness_bounds: { diff_lower_pp: low, diff_upper_pp: high },
      },
    },
  },
})

const diff = {
  pinned_snapshot_id: 'snap-old',
  target_snapshot_id: 'snap-new',
  snapshot_changed: true,
  has_changes: true,
  claims: [],
}

let saved: Array<ReturnType<typeof study>>
let portraits: Record<string, unknown>

beforeEach(() => {
  saved = [study()]
  portraits = {}
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      const body = url.includes('/diff')
        ? diff
        : url.includes('/saved-investigations/')
          ? saved[0]
          : url.includes('/saved-investigations')
            ? saved
            : (Object.entries(portraits).find(([id]) => url.includes(id))?.[1] ?? {})
      return new Response(JSON.stringify(body), { status: 200 })
    }),
  )
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderView(props: Partial<Parameters<typeof SavedInvestigationsView>[0]> = {}) {
  const onOpenSourceAnchor = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SavedInvestigationsView
        corpusId="c1"
        selectedInvestigationId="inv-1"
        onSelectInvestigation={vi.fn()}
        onOpenSourceAnchor={onOpenSourceAnchor}
        onNavigatePlacement={vi.fn()}
        onOpenComposer={vi.fn()}
        messages={messages}
        messagesSnapshotId="snap-old"
        {...props}
      />
    </QueryClientProvider>,
  )
  return onOpenSourceAnchor
}

it('names the longest conversation without evidence and opens the reply behind a number', async () => {
  const onOpen = renderView()
  expect(
    await screen.findByRole('heading', {
      name: 'Из самого длинного разговора, 10 февраля, не взято ни одного доказательства',
    }),
  ).toBeVisible()
  const map = within(screen.getByRole('region', { name: 'Где взяты доказательства' }))
  expect(map.getAllByRole('columnheader')).toHaveLength(4)
  expect(map.getByText('Анна')).toBeVisible()
  fireEvent.click(map.getByRole('button', { name: /Реплика № 7.*осложняет вывод/ }))
  expect(onOpen).toHaveBeenCalledWith({
    corpusId: 'c1',
    snapshotId: 'snap-old',
    messageId: 'm7',
    revisionId: 'r7',
  })
})

it('claims nothing about silent conversations when the snapshot is not loaded whole', async () => {
  renderView({ messages: undefined })
  expect(
    await screen.findByRole('heading', { name: 'Когда сказаны реплики-доказательства' }),
  ).toBeVisible()
  expect(screen.getByText(/Снимок прочитан не целиком/)).toBeVisible()
})

it('counts added messages and says two overlapping shifts cannot be told apart', async () => {
  saved = [study({ latest_snapshot_id: 'snap-new', newer_snapshot_available: true })]
  portraits = {
    'snap-old': portrait('snap-old', 6, 20, 15, 25),
    'snap-new': portrait('snap-new', 7, 12, 8, 18),
  }
  renderView({ messagesSnapshotId: 'snap-new' })
  expect(
    await screen.findByRole('heading', { name: /После закрепления добавилось: 1 реплика/ }),
  ).toBeVisible()
  expect(screen.getByText('ещё не было')).toBeVisible()
  expect(
    screen.getByRole('heading', { name: 'Сдвиги в двух снимках не различить' }),
  ).toBeVisible()
  expect(screen.getByText(/от \+15,0 до \+18,0/)).toBeVisible()
})

it('does not call separate shifts indistinguishable and keeps totals when ids are unknown', async () => {
  saved = [study({ latest_snapshot_id: 'snap-new', newer_snapshot_available: true })]
  const old = portrait('snap-old', 6, 30, 28, 32)
  portraits = {
    'snap-old': { ...old, reply_activity: { days: [], message_outcomes: null } },
    'snap-new': portrait('snap-new', 7, 12, 8, 18),
  }
  renderView({ messagesSnapshotId: 'snap-new' })
  expect(
    await screen.findByRole('heading', { name: 'Сдвиги в двух снимках не совпадают' }),
  ).toBeVisible()
  expect(screen.getByRole('heading', { name: 'В новом снимке реплик больше на 1' })).toBeVisible()
})

it('explains how to start when nothing is saved and shows how many replies are collected', async () => {
  saved = []
  renderView({ basketCount: 2 })
  expect(
    await screen.findByRole('heading', { name: 'Сохранённых исследований пока нет' }),
  ).toBeVisible()
  expect(screen.getByRole('button', { name: 'Собрать первое исследование (2)' })).toBeVisible()
})
