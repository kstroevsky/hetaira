import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { removeDeletedCorpusQueries } from '../api/queryOptions'
import { PeopleInvestigationsView } from './InvestigationsWorkspace'
import { SavedInvestigationsView } from './studies/SavedStudiesView'
import { CollapsibleFold } from './ui/EpistemicMarks'
import { WindowedList } from './ui/WindowedList'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const largeCorpus = {
  id: 'c-large',
  name: 'Большой архив',
  language: 'ru',
  source_type: 'telegram',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2026-01-01T00:00:00Z',
  message_count: 100_000,
  min_sent_at: '2025-01-01T00:00:00Z',
  max_sent_at: '2026-01-01T00:00:00Z',
}

const bootstrapPayload = {
  status: 'ready',
  corpora: [largeCorpus],
  corpus: largeCorpus,
  snapshots: [
    {
      id: 'snap-large',
      corpus_id: 'c-large',
      parent_snapshot_id: null,
      manifest_hash: 'm'.repeat(64),
      message_count: 100_000,
      label: null,
      is_latest: true,
      created_at: '2026-01-01T00:00:00Z',
    },
  ],
  selected_message_id: 'msg-5',
  run: null,
  overview: {
    message_count: 100_000,
    loaded_message_count: 0,
    participant_count: 50,
    validated_language: true,
    epistemic_levels: ['L0', 'L1', 'L2', 'L3', 'L4'],
    snapshot_id: 'snap-large',
    snapshot_manifest_hash: 'm'.repeat(64),
  },
  read_epochs: { base_seq: 1, discourse_seq: 1, claims_seq: 1, facets_seq: 1 },
}

const minimalGroupPortrait = {
  corpus_id: 'c-large',
  snapshot_id: 'snap-large',
  snapshot_manifest_hash: 'm'.repeat(64),
  archive_min_sent_at: '2025-01-01T00:00:00Z',
  archive_max_sent_at: '2026-01-01T00:00:00Z',
  coverage: {
    total_messages: 100_000,
    resolved_sender_messages: 99_000,
    unresolved_sender_messages: 1_000,
    resolved_participants_count: 50,
    total_corpus_participants_count: 50,
    conversations_count: 1,
    explicit_replies_in_snapshot: 25_000,
    missing_reply_targets_count: 10,
    question_messages_count: 12_000,
    right_censored_messages_count: 5,
    censor_window_hours: 24,
    continuing_threads_count: 0,
    live_group_claims_count: 0,
    archive_bounded_note: 'Ограничено снимком.',
    unresolved_excluded_note: 'Исключены.',
  },
  period_comparison: {
    available: false,
    unavailable_reason: 'Тест',
    split_at: null,
    split_strategy: 'unavailable',
    outcome_definition: 'received_explicit_reply_from_other_resolved_participant',
    all_participants: null,
    continuing_participants: null,
    continuing_participants_count: 0,
    before_only_participants_count: 0,
    after_only_participants_count: 0,
    reversals_or_notes: [],
  },
  reply_activity: {
    day_basis: 'stored_sent_at_utc',
    days: [],
    message_outcomes: null,
  },
  attention_and_roles: {
    participants: [],
    total_active_resolved_participants: 0,
    unresolved_sender_messages_excluded: 1_000,
  },
  cultural_and_social_entries: {
    first_observed_welcomes: [],
    joint_multi_person_exchanges: [],
    unanswered_questions: [],
  },
  continuing_threads_preview: [],
  active_pairs_preview: [],
  discovery_leads: [],
  lead_lens_counts: {},
  live_claims: {
    corpus_id: 'c-large',
    view_type: 'group',
    subject_id: null,
    lens: null,
    available_lenses: [],
    lens_counts: {},
    participants: [],
    items: [],
  },
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState({}, '', '/')
})

describe('Phase 2 frontend boot decoupling, lazy folds, and windowed lists', () => {
  it('boots via /api/bootstrap on large archive without fetching /workspace, /messages, /microscope, or duplicate /live-claims', async () => {
    const urls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        urls.push(url)
        if (url.startsWith('/api/bootstrap')) return jsonResponse(bootstrapPayload)
        if (url.includes('/group-portrait')) return jsonResponse(minimalGroupPortrait)
        if (url.includes('/observatory')) return jsonResponse({}, 404)
        if (url.includes('/recalculation-status')) {
          return jsonResponse({
            corpus_id: 'c-large',
            snapshot_id: 'snap-large',
            recalculation_state: 'idle',
            calculated_run_types: [],
            stale_run_types: [],
            pending_run_types: [],
          })
        }
        if (url.includes('/messages')) {
          return jsonResponse([
            {
              id: 'msg-5',
              external_id: '5',
              sender_id: 'p1',
              sender_name: 'Анна',
              sender_initials: 'АН',
              sent_at: '2025-01-01T10:00:00Z',
              text: 'Текст реплики',
              reply_count: 0,
              attachments: [],
            },
          ])
        }
        if (url.includes('/microscope')) {
          return jsonResponse({
            message: {
              id: 'msg-5',
              external_id: '5',
              sender_id: 'p1',
              sender_name: 'Анна',
              sender_initials: 'АН',
              sent_at: '2025-01-01T10:00:00Z',
              text: 'Текст реплики',
              reply_count: 0,
              attachments: [],
            },
            snapshot_id: 'snap-large',
            revision_id: 'rev-5',
            text_hash: 'h'.repeat(64),
            sections: [],
            evidence_chain: [],
            supporting_cases: [],
            counterexamples: [],
          })
        }
        return jsonResponse({})
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    )

    await waitFor(() => {
      expect(urls.some((u) => u.startsWith('/api/bootstrap'))).toBe(true)
      expect(urls.some((u) => u.includes('/group-portrait'))).toBe(true)
    })

    // Zero redundant boot calls on large archive landing on «Обзор».
    expect(urls.some((u) => u.startsWith('/api/workspace'))).toBe(false)
    expect(urls.some((u) => u === '/api/corpora')).toBe(false)
    expect(urls.some((u) => u.includes('/messages'))).toBe(false)
    expect(urls.some((u) => u.includes('/microscope'))).toBe(false)
    expect(urls.some((u) => u.includes('/live-claims?view_type=group'))).toBe(false)

    // Opening «Корпусы» lazily loads /messages and /microscope on demand.
    fireEvent.click(screen.getByRole('button', { name: 'Корпусы' }))
    await waitFor(() => {
      expect(urls.some((u) => u.includes('/corpora/c-large/messages'))).toBe(true)
      expect(urls.some((u) => u.includes('/microscope'))).toBe(true)
    })
  })

  it('PeopleInvestigationsView uses lightweight /participants roster instead of full /live-claims', async () => {
    const urls: string[] = []
    let answerPortrait = () => {}
    const portraitAsked = new Promise<void>((resolve) => {
      answerPortrait = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        urls.push(url)
        if (url.includes('/corpora/c1/participants?')) {
          return jsonResponse({
            corpus_id: 'c1',
            snapshot_id: 's1',
            participants: [
              {
                id: 'p1',
                display_name: 'Анна',
                initials: 'АН',
                snapshot_message_count: 142,
                linked_accounts_count: 0,
                live_claim_count: 0,
              },
            ],
          })
        }
        if (url.includes('/participants/p1/portrait')) {
          await portraitAsked
          return jsonResponse({ detail: 'loading' }, 404)
        }
        if (url.includes('/live-claims')) {
          return jsonResponse({
            corpus_id: 'c1',
            view_type: 'participant',
            subject_id: 'p1',
            lens: null,
            available_lenses: [],
            lens_counts: {},
            participants: [],
            items: [],
          })
        }
        return jsonResponse({})
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <PeopleInvestigationsView
          corpusId="c1"
          snapshotId="s1"
          selectedSubjectId=""
          lens=""
          onSelectSubject={vi.fn()}
          onLensChange={vi.fn()}
          onOpenSourceAnchor={vi.fn()}
          onNavigatePlacement={vi.fn()}
          onOpenSavedInvestigation={vi.fn()}
        />
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('option', { name: /Анна/ })).toBeVisible()
    expect(screen.getByText('142')).toBeVisible()
    expect(urls.some((u) => u.includes('/corpora/c1/participants?snapshot_id=s1'))).toBe(true)
    // Must NEVER issue the unscoped participant-roster /live-claims fetch!
    expect(urls.some((u) => u.includes('/live-claims?view_type=participant') && !u.includes('subject_id='))).toBe(false)

    // The conclusions stand below the portrait, so they wait for it instead of being pushed down.
    expect(screen.queryByLabelText('Живые выводы об участнике')).toBeNull()
    answerPortrait()
    expect(await screen.findByLabelText('Живые выводы об участнике')).toBeVisible()
  })

  it('SavedInvestigationsView requests ?summary=true list and fetches detail for selected study', async () => {
    const urls: string[] = []
    const summaryRow = {
      id: 'inv-1',
      corpus_id: 'c1',
      title: 'Сжатый список',
      question: 'Вопрос?',
      scope: {},
      notes: '',
      pinned_snapshot_id: 'snap-1',
      pinned_snapshot_manifest_hash: 'a'.repeat(64),
      latest_snapshot_id: 'snap-1',
      newer_snapshot_available: false,
      live_claim_status_changed: false,
      pinned_revisions_count: 2,
      pinned_evidence_sets_count: 1,
      pinned_comparisons_count: 0,
      created_at: '2026-01-01T00:00:00Z',
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        urls.push(url)
        if (url.includes('/saved-investigations?summary=true')) {
          return jsonResponse([summaryRow])
        }
        if (url.includes('/saved-investigations/inv-1')) {
          return jsonResponse({
            ...summaryRow,
            pinned_revisions: [],
            pinned_evidence_sets: [],
            pinned_comparisons: [],
            content_hash: 'h'.repeat(64),
          })
        }
        return jsonResponse({})
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <SavedInvestigationsView
          corpusId="c1"
          selectedInvestigationId="inv-1"
          onSelectInvestigation={vi.fn()}
          onOpenSourceAnchor={vi.fn()}
          onNavigatePlacement={vi.fn()}
        />
      </QueryClientProvider>,
    )

    expect(await screen.findByRole('heading', { name: 'Сжатый список' })).toBeVisible()
    expect(screen.getByText(/2 вывода/)).toBeVisible()
    expect(urls.some((u) => u.includes('/saved-investigations?summary=true'))).toBe(true)
    expect(urls.some((u) => u.includes('/saved-investigations/inv-1'))).toBe(true)
  })

  it('CollapsibleFold with lazy=true defers mounting body children until opened', () => {
    const mountSpy = vi.fn()
    function HeavyChild() {
      mountSpy()
      return <p>Тяжёлый график</p>
    }

    render(
      <CollapsibleFold title="Активность" takeaway="итог" lazy>
        <HeavyChild />
      </CollapsibleFold>,
    )

    expect(mountSpy).not.toHaveBeenCalled()
    expect(screen.queryByText('Тяжёлый график')).not.toBeInTheDocument()

    fireEvent.click(screen.getByText('Активность'))
    expect(mountSpy).toHaveBeenCalledTimes(1)
    expect(screen.getByText('Тяжёлый график')).toBeInTheDocument()
  })

  it('WindowedList renders natively at <=100 items and windows DOM rows above 100 items', () => {
    const smallItems = Array.from({ length: 20 }, (_, i) => ({ id: `s-${i}`, label: `Item ${i}` }))
    const { rerender } = render(
      <WindowedList
        role="listbox"
        ariaLabel="Список"
        items={smallItems}
        getKey={(it) => it.id}
        renderItem={(it) => (
          <button key={it.id} type="button" role="option" aria-selected={false}>
            {it.label}
          </button>
        )}
      />,
    )
    expect(screen.getByRole('listbox')).not.toHaveAttribute('data-windowed')
    expect(screen.getAllByRole('option')).toHaveLength(20)

    const largeItems = Array.from({ length: 250 }, (_, i) => ({ id: `l-${i}`, label: `Large ${i}` }))
    rerender(
      <WindowedList
        role="listbox"
        ariaLabel="Список"
        items={largeItems}
        getKey={(it) => it.id}
        renderItem={(it) => (
          <button key={it.id} type="button" role="option" aria-selected={false}>
            {it.label}
          </button>
        )}
      />,
    )
    expect(screen.getByRole('listbox')).toHaveAttribute('data-windowed', 'true')
    const renderedCount = screen.getAllByRole('option').length
    expect(renderedCount).toBeGreaterThan(10)
    expect(renderedCount).toBeLessThan(50)
  })

  it('removeDeletedCorpusQueries evicts Infinity entries for deleted corpus without touching others', () => {
    const client = new QueryClient()
    client.setQueryData(['group-portrait', 'c-del', 's1', '', ''], { ok: true })
    client.setQueryData(['corpus-participants', 'c-del', 's1'], { ok: true })
    client.setQueryData(['group-portrait', 'c-keep', 's2', '', ''], { ok: true })

    removeDeletedCorpusQueries(client, 'c-del')

    expect(client.getQueryData(['group-portrait', 'c-del', 's1', '', ''])).toBeUndefined()
    expect(client.getQueryData(['corpus-participants', 'c-del', 's1'])).toBeUndefined()
    expect(client.getQueryData(['group-portrait', 'c-keep', 's2', '', ''])).toEqual({ ok: true })
  })

  it('shows honest loading and error/retry states on Корпусы when lazy /messages is pending or fails', async () => {
    let failMessages = true
    const pendingResolvers: Array<(res: Response) => void> = []
    let mode: 'pending' | 'error' | 'ok' = 'pending'

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.startsWith('/api/bootstrap')) return jsonResponse(bootstrapPayload)
        if (url.includes('/group-portrait')) return jsonResponse(minimalGroupPortrait)
        if (url.includes('/observatory')) return jsonResponse({}, 404)
        if (url.includes('/recalculation-status')) {
          return jsonResponse({
            corpus_id: 'c-large',
            snapshot_id: 'snap-large',
            recalculation_state: 'idle',
            calculated_run_types: [],
            stale_run_types: [],
            pending_run_types: [],
          })
        }
        if (url.includes('/corpora/c-large/messages')) {
          if (mode === 'pending') {
            return new Promise<Response>((resolve) => {
              pendingResolvers.push(resolve)
            })
          }
          if (mode === 'error' && failMessages) {
            return new Response('backend unavailable', { status: 500 })
          }
          return jsonResponse([
            {
              id: 'msg-5',
              external_id: '5',
              sender_id: 'p1',
              sender_name: 'Анна',
              sender_initials: 'АН',
              sent_at: '2025-01-01T10:00:00Z',
              text: 'Восстановленная реплика',
              reply_count: 0,
              attachments: [],
            },
          ])
        }
        if (url.includes('/microscope')) return jsonResponse({}, 404)
        return jsonResponse({})
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>,
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Корпусы' })).toBeVisible()
    })

    // 1. Pending state shows explicit role="status" loading indicator and NEVER says "0 из 100 000".
    fireEvent.click(screen.getByRole('button', { name: 'Корпусы' }))
    expect(await screen.findByText('Загружаем ленту переписки…')).toBeVisible()
    expect(screen.queryByText(/Загружены 0 реплик/)).not.toBeInTheDocument()
    expect(screen.queryByText(/0 из 100/)).not.toBeInTheDocument()

    // 2. Rejecting /messages transitions to role="alert" error with retry button (never "0 реплик").
    mode = 'error'
    pendingResolvers.shift()?.(new Response('backend unavailable', { status: 500 }))
    const timeline = screen.getByLabelText('Лента переписки')
    expect(await within(timeline).findByRole('alert')).toHaveTextContent(
      /Не удалось загрузить ленту переписки/,
    )
    expect(within(timeline).queryByText(/Загружены 0 реплик/)).not.toBeInTheDocument()

    // 3. Clicking «Повторить» recovers and renders loaded timeline messages.
    failMessages = false
    mode = 'ok'
    fireEvent.click(within(timeline).getByRole('button', { name: 'Повторить' }))
    expect(await within(timeline).findByText('Восстановленная реплика')).toBeVisible()
  })
})
