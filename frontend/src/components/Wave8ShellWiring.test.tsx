import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'

import { AnnotationWorkbench } from './AnnotationWorkbench'
import { ExperimentalDynamicsWorkbench } from './ExperimentalDynamicsWorkbench'
import { MethodsHubView } from './MethodsHubView'
import { TooltipProvider } from './MetricTip'
import { ObservatoryOverview } from './ObservatoryOverview'
import { ParticipantPortraitPanel } from './ParticipantPortraitPanel'
import { Sidebar } from './Sidebar'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

const PRIMARY = ['Обзор', 'Участники', 'Отношения', 'Идеи и споры', 'Исследования', 'Корпусы']

it('keeps exactly six primary sidebar views', () => {
  renderQuery(<Sidebar active="Обзор" onChange={vi.fn()} />)
  const aside = screen.getByLabelText('Основная навигация')
  const primaryButtons = PRIMARY.map((label) => aside.querySelector(`button[aria-label="${label}"]`))
  expect(primaryButtons.every((button) => button != null)).toBe(true)
  expect(primaryButtons).toHaveLength(6)
  expect(screen.queryByRole('button', { name: 'Как мы говорим' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Экспериментальная лаборатория' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'Упоминания, связи и культура чата' })).toBeNull()
})

it('switches ObservatoryOverview to Как мы говорим and honours the experiments redirect', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/observatory')) {
        return json({
          artifact_id: 'art-1',
          analysis_version: 'v1',
          content_hash: 'hash',
          generated_at: '2025-01-15T10:00:00Z',
          corpus: { id: 'c1', name: 'чат', privacy_policy: 'local_only' },
          snapshot: { id: 'snap-1', manifest_hash: 'mh', message_count: 10 },
          findings: [],
          dimensions: {
            temporal: {
              monthly_activity: [{ month: '2025-01', messages: 10 }],
              busiest_month: { month: '2025-01', messages: 10 },
              change_points: [],
              change_method: 'cusum',
              total_messages: 10,
            },
            participation: {
              top_participants: [],
              gini: 0.2,
              normalized_entropy: 0.8,
              active_participants: 2,
            },
            network: {
              total_edges: 2,
              directed_dyads: 2,
              reciprocal_pairs: 1,
              interaction_communities: [],
              top_nodes: [],
            },
            lexical_evolution: { periods: [], themes: [], drifting_terms: [], emerging_terms: [] },
            semantic_themes: { themes: [], status: 'unavailable' },
            reply_structure: {
              explicit_replies: 2,
              resolved_reply_relations: 2,
              target_resolution_rate: 1,
              missing_reply_targets: 0,
              median_response_minutes: 5,
              p90_response_minutes: 15,
              missingness_bounds: null,
            },
            source: {
              unresolved_sender_messages: 0,
              service_events: 0,
              participants: 2,
              sessions_8h: 1,
              total_messages: 10,
            },
            health_primitives: { dyadic_reciprocity: 0.5, missing_dimensions: [] },
          },
          multiple_testing_families: [],
          limitations: [],
        })
      }
      if (url.includes('/recalculation-status')) {
        return json({ stale_run_types: [], calculated_run_types: [], status: 'idle' })
      }
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          facts_ready: false,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/census/sets')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          items: [],
          latest_set_id: null,
        })
      }
      return json({ detail: 'not found' }, 404)
    }),
  )

  renderQuery(
    <ObservatoryOverview corpusId="c1" snapshotId="snap-1" onOpenEvidence={vi.fn()} />,
  )
  expect(await screen.findByRole('tab', { name: 'Обзор сообщества' })).toBeTruthy()
  fireEvent.click(screen.getByRole('tab', { name: 'Как мы говорим' }))
  expect(await screen.findByRole('heading', { name: 'Как мы говорим' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '← Обзор сообщества' }))
  expect(await screen.findByRole('tab', { name: 'Обзор сообщества' })).toBeTruthy()

  const onOpenHowWeSpeak = vi.fn()
  cleanup()
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      json({
        semantic_information_dynamics: {
          status: 'available',
          representation: 'weekly_dominant_tfidf_kmeans_state',
          bias_warning: 'finite_sample_bias_and_discretization_sensitivity',
          family_size: 1,
          minimum_attainable_p: 0.01,
          hypothesis_family: {
            id: 'te-family',
            family_key: 'semantic-transfer-entropy@1',
            test_universe: [{ id: 'h1', label: 'a → b', metadata: {} }],
            monte_carlo: { execution_draws: 200, minimum_attainable_p: 0.01 },
            correction: { method: 'holm', rationale: 'dependent tests' },
          },
          transfer_entropy: [
            {
              source_id: 'source-a',
              target_id: 'target-b',
              status: 'available',
              complete_transitions: 30,
              transfer_entropy_bits: 0.12,
              raw_p: 0.02,
              adjusted_p: 0.04,
              correction: 'holm',
            },
          ],
          partial_information: [],
        },
        linguistic_affect_dynamics: {
          status: 'retired',
          method: 'lexicon_affect_retired',
          messages: 0,
          messages_with_nonzero_signal: null,
          interpretation: 'lexicon_affect_retired_see_tone_surface',
          monthly_trajectory: [],
          redirect: 'Обзор → Как мы говорим',
        },
        guardrail: 'Predictive association only.',
      }),
    ),
  )
  renderQuery(
    <ExperimentalDynamicsWorkbench corpusId="c1" onOpenHowWeSpeak={onOpenHowWeSpeak} />,
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Открыть «Обзор → Как мы говорим»' }))
  expect(onOpenHowWeSpeak).toHaveBeenCalledTimes(1)

  cleanup()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          facts_ready: false,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/census/sets')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          items: [],
          latest_set_id: null,
        })
      }
      if (url.includes('/observatory') || url.includes('/recalculation-status')) {
        return json({
          snapshot: { id: 'snap-1' },
          dimensions: null,
          stale_run_types: [],
          calculated_run_types: [],
          status: 'idle',
        })
      }
      return json({}, 404)
    }),
  )
  renderQuery(
    <ObservatoryOverview
      corpusId="c1"
      snapshotId="snap-1"
      onOpenEvidence={vi.fn()}
      howWeSpeakRequest={1}
    />,
  )
  expect(await screen.findByRole('heading', { name: 'Как мы говорим' })).toBeTruthy()
  expect(window.location.search.includes('чат')).toBe(false)
})

it('lets a controlled overview leave Как мы говорим after an experiments redirect', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          facts_ready: false,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/census/sets')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          items: [],
          latest_set_id: null,
        })
      }
      if (url.includes('/observatory')) {
        return json({
          snapshot: { id: 'snap-1' },
          dimensions: null,
        })
      }
      if (url.includes('/recalculation-status')) {
        return json({ stale_run_types: [], calculated_run_types: [], status: 'idle' })
      }
      return json({ detail: 'not found' }, 404)
    }),
  )

  function ControlledOverview() {
    const [page, setPage] = useState<'community' | 'how-we-speak'>('community')
    const [howWeSpeakRequest, setHowWeSpeakRequest] = useState(0)
    return (
      <>
        <button
          type="button"
          onClick={() => {
            setPage('how-we-speak')
            setHowWeSpeakRequest((count) => count + 1)
          }}
        >
          redirect-to-tone
        </button>
        <ObservatoryOverview
          corpusId="c1"
          snapshotId="snap-1"
          onOpenEvidence={vi.fn()}
          page={page}
          onPageChange={(next) => {
            setPage(next)
            if (next !== 'how-we-speak') setHowWeSpeakRequest(0)
          }}
          howWeSpeakRequest={howWeSpeakRequest}
        />
      </>
    )
  }

  renderQuery(<ControlledOverview />)
  fireEvent.click(screen.getByRole('button', { name: 'redirect-to-tone' }))
  expect(await screen.findByRole('heading', { name: 'Как мы говорим' })).toBeTruthy()

  fireEvent.click(screen.getByRole('tab', { name: 'Обзор сообщества' }))
  expect(await screen.findByRole('tab', { name: 'Обзор сообщества' })).toBeTruthy()
  expect(screen.queryByRole('heading', { name: 'Как мы говорим' })).toBeNull()
  expect(screen.getByRole('tab', { name: 'Обзор сообщества' }).getAttribute('aria-selected')).toBe(
    'true',
  )

  fireEvent.click(screen.getByRole('button', { name: 'redirect-to-tone' }))
  expect(await screen.findByRole('heading', { name: 'Как мы говорим' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '← Обзор сообщества' }))
  expect(await screen.findByRole('tab', { name: 'Обзор сообщества' })).toBeTruthy()
  expect(screen.queryByRole('heading', { name: 'Как мы говорим' })).toBeNull()
  expect(screen.getByRole('tab', { name: 'Обзор сообщества' }).getAttribute('aria-selected')).toBe(
    'true',
  )
})

it('opens ParticipantProfileSections from the portrait without dropping the portrait heading', async () => {
  const portrait = {
    corpus_id: 'corpus-1',
    snapshot_id: 'snap-1',
    snapshot_manifest_hash: 'manifest-abc123',
    archive_min_sent_at: '2025-01-01T10:00:00+00:00',
    archive_max_sent_at: '2025-01-20T10:00:00+00:00',
    participant: { id: 'p-alice', display_name: 'Анна', initials: 'АН' },
    coverage: {
      snapshot_total_messages: 42,
      snapshot_resolved_messages: 40,
      snapshot_unresolved_sender_messages: 2,
      participant_messages_count: 18,
      first_observed_at: '2025-01-01T10:00:00+00:00',
      last_observed_at: '2025-01-19T10:00:00+00:00',
      censor_window_hours: 24,
      archive_bounded_note: 'Портрет отражает только наблюдаемое поведение в этом снимке.',
      available_conversations: [],
      available_threads: [],
      available_partners: [],
    },
    outgoing_contributions: {
      messages_sent: 18,
      share_of_resolved_messages: 0.45,
      forwarded_messages: 0,
      own_messages: 18,
      questions_asked: 1,
      question_rate: 0.1,
      explicit_replies_sent: 1,
      unsolicited_or_opening_messages: 1,
      substantive_messages_count: 1,
      substantive_rate: 0.1,
      median_message_chars: 20,
      distinct_partners_addressed: 1,
      conversations_active_in: 1,
      group_baseline: { available: false, people: 0 },
      representative_turns: [],
      atypical_or_exception_turns: [],
    },
    incoming_reception: {
      explicit_replies_received: 1,
      questions_received_from_others: 0,
      distinct_partners_replying: 1,
      messages_with_at_least_one_reply: 1,
      eligible_messages_for_reply_rate: 1,
      right_censored_messages: 0,
      unresolved_outcome_messages: 0,
      unresolved_sender_replies_received: 0,
      incoming_reply_rate_confirmed: 0.5,
      incoming_reply_rate_lower_bound: 0.5,
      incoming_reply_rate_upper_bound: 0.5,
      group_baseline_reply_rate_confirmed: 0.3,
      group_baseline_reply_rate_upper_bound: 0.3,
      expressed_alignment_received: {
        available: false,
        agreeing_count: 0,
        disagreeing_count: 0,
        uncertain_or_repair_count: 0,
        total_classified: 0,
        unavailable_reason: 'мало данных',
      },
      incoming_examples: [],
      unacknowledged_examples: [],
    },
    score: {
      own_total: 0,
      own_offset: 0,
      own_shown: 0,
      own_answered: 0,
      own_unanswered: 0,
      own_unknown: 0,
      messages: [],
      replies: [],
    },
    top_partners: [],
    top_threads: [],
    live_claims: {
      corpus_id: 'corpus-1',
      view_type: 'participant',
      subject_id: 'p-alice',
      lens: null,
      available_lenses: [],
      all_lenses: [],
      participants: [],
      items: [],
    },
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/portrait')) return json(portrait)
      if (url.includes('/compare')) return json({ detail: 'skip' }, 404)
      if (url.includes('/account-links')) {
        return json({ corpus_id: 'corpus-1', participant_id: 'p-alice', items: [] })
      }
      if (url.includes('/profile-settings')) {
        return json({
          corpus_id: 'corpus-1',
          participant_id: 'p-alice',
          profile_off: false,
          local_portrait_llm: false,
        })
      }
      if (url.includes('/visibility-policy')) {
        return json({
          corpus_id: 'corpus-1',
          domains_visible: {},
          public_safe_view: false,
          hours_visible: true,
        })
      }
      if (url.includes('/profile') && !url.includes('profile-settings')) {
        return json({
          corpus_id: 'corpus-1',
          snapshot_id: 'snap-1',
          participant_id: 'p-alice',
          profile_off: false,
          measures: [],
          findings: [
            {
              id: 'finding-real-1',
              participant_id: 'p-alice',
              kind: 'own_word',
              subject_key: 'ладно',
              payload: { state: 'shown' },
              state: 'shown',
              evidence: [],
              counter: [],
            },
          ],
        })
      }
      if (url.includes('/facts')) {
        return json({
          corpus_id: 'corpus-1',
          snapshot_id: 'snap-1',
          participant_id: 'p-alice',
          self: { items: [] },
          peer: { items: [] },
          reconciliation: { items: [] },
        })
      }
      if (url.includes('/review-queue')) {
        return json({ corpus_id: 'corpus-1', snapshot_id: 'snap-1', items: [] })
      }
      if (url.includes('/challenge-packets/')) {
        return json({
          corpus_id: 'corpus-1',
          snapshot_id: 'snap-1',
          packet_id: 'packet-1',
          claim_id: 'finding-real-1',
          support: [],
          contradict: [],
          competing: [],
          state: 'ready',
        })
      }
      return json({ items: [], participant_id: 'p-alice' })
    }),
  )

  renderQuery(
    <ParticipantPortraitPanel
      corpusId="corpus-1"
      participantId="p-alice"
      snapshotId="snap-1"
      lens=""
      onOpenSourceAnchor={vi.fn()}
      onNavigatePlacement={vi.fn()}
    />,
  )

  expect(await screen.findByRole('heading', { name: 'Анна' })).toBeTruthy()
  expect(screen.getByText('Прочитать самому')).toBeTruthy()
  expect(screen.queryByRole('tab', { name: 'Привычки и ситуации' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Открыть профиль участника' }))
  expect(await screen.findByRole('tab', { name: 'Привычки и ситуации' })).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Анна' })).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: 'Оспорить этот вывод' }))
  expect(await screen.findByLabelText('Пакет оспаривания')).toBeTruthy()
})

it('clears an open challenge packet when the portrait snapshot changes', async () => {
  const portraitFor = (snapshotId: string) => ({
    corpus_id: 'corpus-1',
    snapshot_id: snapshotId,
    snapshot_manifest_hash: 'manifest-abc123',
    archive_min_sent_at: '2025-01-01T10:00:00+00:00',
    archive_max_sent_at: '2025-01-20T10:00:00+00:00',
    participant: { id: 'p-alice', display_name: 'Анна', initials: 'АН' },
    coverage: {
      snapshot_total_messages: 42,
      snapshot_resolved_messages: 40,
      snapshot_unresolved_sender_messages: 2,
      participant_messages_count: 18,
      first_observed_at: '2025-01-01T10:00:00+00:00',
      last_observed_at: '2025-01-19T10:00:00+00:00',
      censor_window_hours: 24,
      archive_bounded_note: 'Портрет отражает только наблюдаемое поведение в этом снимке.',
      available_conversations: [],
      available_threads: [],
      available_partners: [],
    },
    outgoing_contributions: {
      messages_sent: 18,
      share_of_resolved_messages: 0.45,
      forwarded_messages: 0,
      own_messages: 18,
      questions_asked: 1,
      question_rate: 0.1,
      explicit_replies_sent: 1,
      unsolicited_or_opening_messages: 1,
      substantive_messages_count: 1,
      substantive_rate: 0.1,
      median_message_chars: 20,
      distinct_partners_addressed: 1,
      conversations_active_in: 1,
      group_baseline: { available: false, people: 0 },
      representative_turns: [],
      atypical_or_exception_turns: [],
    },
    incoming_reception: {
      explicit_replies_received: 1,
      questions_received_from_others: 0,
      distinct_partners_replying: 1,
      messages_with_at_least_one_reply: 1,
      eligible_messages_for_reply_rate: 1,
      right_censored_messages: 0,
      unresolved_outcome_messages: 0,
      unresolved_sender_replies_received: 0,
      incoming_reply_rate_confirmed: 0.5,
      incoming_reply_rate_lower_bound: 0.5,
      incoming_reply_rate_upper_bound: 0.5,
      group_baseline_reply_rate_confirmed: 0.3,
      group_baseline_reply_rate_upper_bound: 0.3,
      expressed_alignment_received: {
        available: false,
        agreeing_count: 0,
        disagreeing_count: 0,
        uncertain_or_repair_count: 0,
        total_classified: 0,
        unavailable_reason: 'мало данных',
      },
      incoming_examples: [],
      unacknowledged_examples: [],
    },
    score: {
      own_total: 0,
      own_offset: 0,
      own_shown: 0,
      own_answered: 0,
      own_unanswered: 0,
      own_unknown: 0,
      messages: [],
      replies: [],
    },
    top_partners: [],
    top_threads: [],
    live_claims: {
      corpus_id: 'corpus-1',
      view_type: 'participant',
      subject_id: 'p-alice',
      lens: null,
      available_lenses: [],
      all_lenses: [],
      participants: [],
      items: [],
    },
  })

  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const snapshotId = url.includes('snapshot_id=snap-2') ? 'snap-2' : 'snap-1'
    if (url.includes('/portrait')) return json(portraitFor(snapshotId))
    if (url.includes('/compare')) return json({ detail: 'skip' }, 404)
    if (url.includes('/account-links')) {
      return json({ corpus_id: 'corpus-1', participant_id: 'p-alice', items: [] })
    }
    if (url.includes('/profile-settings')) {
      return json({
        corpus_id: 'corpus-1',
        participant_id: 'p-alice',
        profile_off: false,
        local_portrait_llm: false,
      })
    }
    if (url.includes('/visibility-policy')) {
      return json({
        corpus_id: 'corpus-1',
        domains_visible: {},
        public_safe_view: false,
        hours_visible: true,
      })
    }
    if (url.includes('/profile') && !url.includes('profile-settings')) {
      return json({
        corpus_id: 'corpus-1',
        snapshot_id: snapshotId,
        participant_id: 'p-alice',
        profile_off: false,
        measures: [],
        findings: [
          {
            id: 'finding-real-1',
            participant_id: 'p-alice',
            kind: 'own_word',
            subject_key: 'ладно',
            payload: { state: 'shown' },
            state: 'shown',
            evidence: [],
            counter: [],
          },
        ],
      })
    }
    if (url.includes('/facts')) {
      return json({
        corpus_id: 'corpus-1',
        snapshot_id: snapshotId,
        participant_id: 'p-alice',
        self: { items: [] },
        peer: { items: [] },
        reconciliation: { items: [] },
      })
    }
    if (url.includes('/review-queue')) {
      return json({ corpus_id: 'corpus-1', snapshot_id: snapshotId, items: [] })
    }
    if (url.includes('/challenge-packets/')) {
      if (url.includes('snapshot_id=snap-2')) {
        return json({ detail: 'claim_foreign_snapshot' }, 404)
      }
      return json({
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        packet_id: 'packet-1',
        claim_id: 'finding-real-1',
        support: [],
        contradict: [],
        competing: [],
        state: 'ready',
      })
    }
    return json({ items: [], participant_id: 'p-alice' })
  })
  vi.stubGlobal('fetch', fetchMock)

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const view = render(
    <QueryClientProvider client={client}>
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />
    </QueryClientProvider>,
  )

  expect(await screen.findByRole('heading', { name: 'Анна' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Открыть профиль участника' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Оспорить этот вывод' }))
  expect(await screen.findByLabelText('Пакет оспаривания')).toBeTruthy()

  view.rerender(
    <QueryClientProvider client={client}>
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-2"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />
    </QueryClientProvider>,
  )

  expect(await screen.findByRole('heading', { name: 'Анна' })).toBeTruthy()
  await waitFor(() => {
    expect(screen.queryByLabelText('Пакет оспаривания')).toBeNull()
  })
  expect(screen.getByRole('button', { name: 'Открыть профиль участника' })).toBeTruthy()
  expect(
    fetchMock.mock.calls.some(
      (call) =>
        String(call[0]).includes('/challenge-packets/finding-real-1') &&
        String(call[0]).includes('snapshot_id=snap-2'),
    ),
  ).toBe(false)
})

it('does not fetch a stale challenge packet when returning to a cached snapshot', async () => {
  const portraitFor = (snapshotId: string) => ({
    corpus_id: 'corpus-1',
    snapshot_id: snapshotId,
    snapshot_manifest_hash: 'manifest-abc123',
    archive_min_sent_at: '2025-01-01T10:00:00+00:00',
    archive_max_sent_at: '2025-01-20T10:00:00+00:00',
    participant: { id: 'p-alice', display_name: 'Анна', initials: 'АН' },
    coverage: {
      snapshot_total_messages: 42,
      snapshot_resolved_messages: 40,
      snapshot_unresolved_sender_messages: 2,
      participant_messages_count: 18,
      first_observed_at: '2025-01-01T10:00:00+00:00',
      last_observed_at: '2025-01-19T10:00:00+00:00',
      censor_window_hours: 24,
      archive_bounded_note: 'Портрет отражает только наблюдаемое поведение в этом снимке.',
      available_conversations: [],
      available_threads: [],
      available_partners: [],
    },
    outgoing_contributions: {
      messages_sent: 18,
      share_of_resolved_messages: 0.45,
      forwarded_messages: 0,
      own_messages: 18,
      questions_asked: 1,
      question_rate: 0.1,
      explicit_replies_sent: 1,
      unsolicited_or_opening_messages: 1,
      substantive_messages_count: 1,
      substantive_rate: 0.1,
      median_message_chars: 20,
      distinct_partners_addressed: 1,
      conversations_active_in: 1,
      group_baseline: { available: false, people: 0 },
      representative_turns: [],
      atypical_or_exception_turns: [],
    },
    incoming_reception: {
      explicit_replies_received: 1,
      questions_received_from_others: 0,
      distinct_partners_replying: 1,
      messages_with_at_least_one_reply: 1,
      eligible_messages_for_reply_rate: 1,
      right_censored_messages: 0,
      unresolved_outcome_messages: 0,
      unresolved_sender_replies_received: 0,
      incoming_reply_rate_confirmed: 0.5,
      incoming_reply_rate_lower_bound: 0.5,
      incoming_reply_rate_upper_bound: 0.5,
      group_baseline_reply_rate_confirmed: 0.3,
      group_baseline_reply_rate_upper_bound: 0.3,
      expressed_alignment_received: {
        available: false,
        agreeing_count: 0,
        disagreeing_count: 0,
        uncertain_or_repair_count: 0,
        total_classified: 0,
        unavailable_reason: 'мало данных',
      },
      incoming_examples: [],
      unacknowledged_examples: [],
    },
    score: {
      own_total: 0,
      own_offset: 0,
      own_shown: 0,
      own_answered: 0,
      own_unanswered: 0,
      own_unknown: 0,
      messages: [],
      replies: [],
    },
    top_partners: [],
    top_threads: [],
    live_claims: {
      corpus_id: 'corpus-1',
      view_type: 'participant',
      subject_id: 'p-alice',
      lens: null,
      available_lenses: [],
      all_lenses: [],
      participants: [],
      items: [],
    },
  })

  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const snapshotId = url.includes('snapshot_id=snap-2') ? 'snap-2' : 'snap-1'
    if (url.includes('/portrait')) return json(portraitFor(snapshotId))
    if (url.includes('/compare')) return json({ detail: 'skip' }, 404)
    if (url.includes('/account-links')) {
      return json({ corpus_id: 'corpus-1', participant_id: 'p-alice', items: [] })
    }
    if (url.includes('/profile-settings')) {
      return json({
        corpus_id: 'corpus-1',
        participant_id: 'p-alice',
        profile_off: false,
        local_portrait_llm: false,
      })
    }
    if (url.includes('/visibility-policy')) {
      return json({
        corpus_id: 'corpus-1',
        domains_visible: {},
        public_safe_view: false,
        hours_visible: true,
      })
    }
    if (url.includes('/profile') && !url.includes('profile-settings')) {
      return json({
        corpus_id: 'corpus-1',
        snapshot_id: snapshotId,
        participant_id: 'p-alice',
        profile_off: false,
        measures: [],
        findings: [
          {
            id: 'finding-real-1',
            participant_id: 'p-alice',
            kind: 'own_word',
            subject_key: 'ладно',
            payload: { state: 'shown' },
            state: 'shown',
            evidence: [],
            counter: [],
          },
        ],
      })
    }
    if (url.includes('/facts')) {
      return json({
        corpus_id: 'corpus-1',
        snapshot_id: snapshotId,
        participant_id: 'p-alice',
        self: { items: [] },
        peer: { items: [] },
        reconciliation: { items: [] },
      })
    }
    if (url.includes('/review-queue')) {
      return json({ corpus_id: 'corpus-1', snapshot_id: snapshotId, items: [] })
    }
    if (url.includes('/challenge-packets/')) {
      if (url.includes('snapshot_id=snap-2')) {
        return json({ detail: 'claim_foreign_snapshot' }, 404)
      }
      return json({
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        packet_id: 'packet-1',
        claim_id: 'finding-real-1',
        support: [],
        contradict: [],
        competing: [],
        state: 'ready',
      })
    }
    return json({ items: [], participant_id: 'p-alice' })
  })
  vi.stubGlobal('fetch', fetchMock)

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const panel = (snapshotId: string) => (
    <QueryClientProvider client={client}>
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId={snapshotId}
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />
    </QueryClientProvider>
  )
  const view = render(panel('snap-2'))
  expect(await screen.findByRole('heading', { name: 'Анна' })).toBeTruthy()

  view.rerender(panel('snap-1'))
  expect(await screen.findByRole('heading', { name: 'Анна' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Открыть профиль участника' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Оспорить этот вывод' }))
  expect(await screen.findByLabelText('Пакет оспаривания')).toBeTruthy()

  view.rerender(panel('snap-2'))
  expect(await screen.findByRole('heading', { name: 'Анна' })).toBeTruthy()
  expect(screen.queryByLabelText('Пакет оспаривания')).toBeNull()
  expect(screen.getByRole('button', { name: 'Открыть профиль участника' })).toBeTruthy()
  expect(
    fetchMock.mock.calls.filter(
      (call) =>
        String(call[0]).includes('/challenge-packets/finding-real-1') &&
        String(call[0]).includes('snapshot_id=snap-2'),
    ),
  ).toHaveLength(0)
})

it('opens lab consent and community frontier panels from MethodsHubView', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/recalculation-status')) {
      return json({
        corpus_id: 'c1',
        snapshot_id: 'snap-1',
        status: 'idle',
        calculated_run_types: [],
        stale_run_types: [],
      })
    }
    if (url.includes('/experimental-lab/settings')) {
      return json({
        lab_enabled: false,
        clinical_signals: false,
        cognitive_complexity: false,
        sensitivity_triggers: false,
        comparative_rankings: false,
        csd_patterns: false,
        bradley_terry: false,
        cutler_breiman: false,
        signed_balance: false,
        consent_text_version: null,
        consented_at: null,
      })
    }
    if (url.includes('/experimental-lab/')) {
      throw new Error(`lab data fetched too early: ${url}`)
    }
    if (url.includes('/cpie/') || url.includes('/multiplex') || url.includes('/culture')) {
      return json({ corpus_id: 'c1', snapshot_id: 'snap-1', items: [] })
    }
    return json({ items: [] })
  })
  vi.stubGlobal('fetch', fetchMock)

  renderQuery(
    <MethodsHubView
      corpusId="c1"
      snapshotId="snap-1"
      onOpenMethod={vi.fn()}
      onOpenGuide={vi.fn()}
    />,
  )

  expect(screen.getByRole('heading', { name: 'Методы и проверка' })).toBeTruthy()
  expect(screen.getAllByRole('button', { name: /Эксперименты/ }).length).toBeGreaterThan(0)
  expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('/experimental-lab/'))).toBe(
    false,
  )

  fireEvent.click(screen.getByRole('button', { name: /Экспериментальная лаборатория/ }))
  expect(await screen.findByText(/Выключено по умолчанию/)).toBeTruthy()
  expect((await screen.findAllByText(/Лаборатория выключена по умолчанию/)).length).toBeGreaterThan(0)
  expect(screen.getByRole('heading', { name: 'Согласие перед включением' })).toBeTruthy()
  expect(
    fetchMock.mock.calls.some((call) => String(call[0]).includes('/experimental-lab/settings')),
  ).toBe(true)
  expect(
    fetchMock.mock.calls.some(
      (call) =>
        String(call[0]).includes('/experimental-lab/') &&
        !String(call[0]).includes('/experimental-lab/settings'),
    ),
  ).toBe(false)

  fireEvent.click(screen.getByRole('button', { name: '← Методы и проверка' }))
  fireEvent.click(screen.getByRole('button', { name: /Упоминания, связи и культура чата/ }))
  expect(await screen.findByRole('heading', { name: 'Упоминания, связи и культура чата' })).toBeTruthy()
  expect(await screen.findByLabelText('Методы сообщества')).toBeTruthy()
})

it('forwards onOpenSourceAnchor from MethodsHubView to frontier and lab panels', async () => {
  const onOpenSourceAnchor = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/recalculation-status')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          status: 'idle',
          calculated_run_types: [],
          stale_run_types: [],
        })
      }
      if (url.includes('/experimental-lab/settings')) {
        return json({
          lab_enabled: true,
          clinical_signals: true,
          cognitive_complexity: false,
          sensitivity_triggers: false,
          comparative_rankings: false,
          csd_patterns: false,
          bradley_terry: false,
          cutler_breiman: false,
          signed_balance: false,
          consent_text_version: 'lab-consent-ru@0.1.0',
          consented_at: '2024-03-01T00:00:00+00:00',
        })
      }
      if (url.includes('/snapshots')) {
        return json([
          {
            id: 'snap-1',
            corpus_id: 'c1',
            parent_snapshot_id: null,
            manifest_hash: 'abc',
            message_count: 12,
            label: 'latest',
            is_latest: true,
            created_at: '2024-03-01T00:00:00Z',
          },
        ])
      }
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          participants: [
            {
              id: 'p1',
              display_name: 'Анна',
              initials: 'А',
              snapshot_message_count: 40,
              linked_accounts_count: 1,
              live_claim_count: 0,
            },
          ],
        })
      }
      if (url.includes('/e1-clinical')) {
        return json({
          run_id: 'run-1',
          items: [
            {
              id: 'e1-1',
              participant_id: 'p1',
              signal_key: 'absolutist_rate',
              window_start_day: 20,
              window_end_day: 33,
              baseline_median: 0.04,
              window_median: 0.09,
              mad: 0.01,
              effect: 5,
              boot_low: 0.02,
              boot_high: 0.08,
              days_baseline: 20,
              days_window: 12,
              state: 'shown',
              competing: { explanations: ['событие всего чата'] },
              evidence: null,
              split_half_stability: 0.8,
              entropy_norm: 0.2,
            },
          ],
        })
      }
      if (url.includes('/experimental-lab/evidence/e1-1')) {
        return json({
          card_id: 'e1-1',
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          submodule: 'clinical_signals',
          items: [
            {
              message_id: 'm-lab',
              revision_id: 'r-lab',
              span_start: 0,
              span_end: 4,
              text: 'текст',
            },
          ],
        })
      }
      if (url.includes('/culture/lineages')) {
        return json({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'lin-1',
              phrase_key: 'ну такое',
              variant_keys: ['ну такое'],
              origin_message_id: 'm-9',
              origin_revision_id: 'r-9',
              origin_span_start: 0,
              origin_span_end: 7,
              origin_participant_id: 'p-4',
              state_lifecycle: 'peak',
              peak_day: 12,
              evidence: {},
            },
          ],
        })
      }
      if (url.includes('/cpie/') || url.includes('/multiplex') || url.includes('/culture')) {
        return json({ corpus_id: 'c1', snapshot_id: 'snap-1', items: [] })
      }
      if (url.includes('/experimental-lab/')) {
        return json({ run_id: 'run-1', items: [] })
      }
      return json({ items: [] })
    }),
  )

  renderQuery(
    <MethodsHubView
      corpusId="c1"
      snapshotId="snap-1"
      onOpenMethod={vi.fn()}
      onOpenGuide={vi.fn()}
      onOpenSourceAnchor={onOpenSourceAnchor}
    />,
  )

  fireEvent.click(screen.getByRole('button', { name: /Упоминания, связи и культура чата/ }))
  fireEvent.click(await screen.findByRole('tab', { name: 'Культура и нормы' }))
  fireEvent.click(await screen.findByRole('button', { name: 'm-9 / r-9' }))
  expect(onOpenSourceAnchor).toHaveBeenCalledWith({
    corpusId: 'c1',
    snapshotId: 'snap-1',
    messageId: 'm-9',
    revisionId: 'r-9',
    startCodepoint: 0,
    endCodepoint: 7,
  })

  fireEvent.click(screen.getByRole('button', { name: '← Методы и проверка' }))
  fireEvent.click(screen.getByRole('button', { name: /Экспериментальная лаборатория/ }))
  expect(await screen.findByText('Выключить лабораторию')).toBeTruthy()
  fireEvent.click(await screen.findByRole('button', { name: 'Показать число' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Показать первоисточник' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Открыть в контексте' }))
  expect(onOpenSourceAnchor).toHaveBeenLastCalledWith({
    corpusId: 'c1',
    snapshotId: 'snap-1',
    messageId: 'm-lab',
    revisionId: 'r-lab',
    startCodepoint: 0,
    endCodepoint: 4,
  })
})

it('treats single_reader_census_v1 as task judgments and keeps tone payload fields', async () => {
  const posted: Array<[string, unknown]> = []
  const text = 'ок😀да'
  const unit = {
    id: 'unit-1',
    ordinal: 0,
    object_type: 'message',
    object_id: 'm1',
    revision_id: 'revision-1',
    group_id: 'g1',
    split: 'census',
    strata: {},
    status: 'pending',
    sender_id: 'p1',
    sent_at: '2026-01-01T00:00:00Z',
    text,
    text_hash: 'a'.repeat(64),
    annotations: [],
  }
  const set = {
    id: 'set-tone',
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    name: 'перепись тона',
    language: 'ru',
    codebook_key: 'tone-ru',
    codebook_version: '0.2.0',
    codebook_artifact_hash: 'a'.repeat(64),
    status: 'draft',
    target_size: 1,
    sampling_spec: {
      judgment_protocol: 'single_reader_census_v1',
      required_tasks: ['tone_of_thing'],
    },
    manifest_hash: null,
    frozen_at: null,
    created_at: '2026-01-01T00:00:00Z',
  }
  const context = {
    unit_id: 'unit-1',
    annotation_set_id: 'set-tone',
    split: 'census',
    strata: {},
    slot: 'FINAL',
    blind: true,
    anchor_message_id: 'm1',
    anchor_conversation_id: 'c',
    anchor_revision_id: 'revision-1',
    episode_id: null,
    episode_size: 1,
    context_policy: { next_turns: 0 },
    messages: [
      {
        message_id: 'm1',
        sender_id: 'p1',
        sender_name: 'Анна',
        sent_at: '2026-01-01T00:00:00Z',
        text,
        context_role: 'anchor',
        labelable: true,
      },
    ],
    judgments: [
      {
        id: 'j1',
        task: 'tone_of_thing',
        slot: 'FINAL',
        stage: 'independent',
        status: 'NOT_ANNOTATED',
        annotator: null,
        submitted_at: null,
        annotations: [],
      },
    ],
  }

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (init?.method && init.method !== 'GET') {
        posted.push([url, JSON.parse(String(init.body))])
        return json({ id: 'saved', task: 'tone_of_thing', slot: 'FINAL', stage: 'adjudicated', status: 'PRESENT' })
      }
      if (url.endsWith('/annotation-sets')) return json([set])
      if (url.includes('/units?')) return json({ items: [unit], next_ordinal: null })
      if (url.includes('/statistics')) {
        return json({
          total_units: 1,
          confirmed_units: 0,
          difficult_units: 0,
          freeze_ready: false,
          split_counts: {},
          double_annotation: { completed: 0, required: 0 },
          agreement: { raw_rate: null },
        })
      }
      if (url.includes('/context')) return json(context)
      return json({ detail: 'not found' }, 404)
    }),
  )

  renderQuery(
    <TooltipProvider>
      <AnnotationWorkbench corpusId="c1" />
    </TooltipProvider>,
  )

  expect(await screen.findByText(/Перепись одного читателя/)).toBeTruthy()
  expect(screen.getByLabelText('Есть ли это в реплике')).toBeTruthy()
  await waitFor(() => {
    expect((screen.getByRole('button', { name: 'Сохранить решение' }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })
  fireEvent.change(screen.getByLabelText('Начало цели'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Конец цели'), { target: { value: '3' } })
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(posted).toHaveLength(1))
  expect(String(posted[0]?.[0])).toContain('/judgments/tone_of_thing/FINAL')
  expect(posted[0]?.[1]).toEqual(
    expect.objectContaining({
      status: 'PRESENT',
      annotations: [
        expect.objectContaining({
          kind: 'tone_of_thing',
          value: expect.objectContaining({
            target_start: 2,
            target_end: 3,
            target_span: { start_codepoint: 2, end_codepoint: 3 },
            codepoint_span: { start_codepoint: 2, end_codepoint: 3 },
          }),
        }),
      ],
    }),
  )
})
