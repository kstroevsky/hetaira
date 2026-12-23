import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { GroupPortraitPanel } from './GroupPortraitPanel'
import { ObservatoryOverview } from './ObservatoryOverview'
import { ParticipantScoreSvg } from './ui/ParticipantScoreSvg'
import { WindowedList } from './ui/WindowedList'
import {
  FACTS_PACK_MAGIC,
  FACTS_PACK_VERSION,
  FLAG_HAS_OTHER_RESOLVED_REPLY,
  FLAG_HAS_UNRESOLVED_REPLY,
  FLAG_IS_QUESTION,
  computeGroupPeriodComparisonLocal,
  computeParticipantSliceLocal,
  parseFactsPack,
} from '../workers/columnarMath'

function buildTestHfp1Buffer(params: {
  participants: string[]
  threads?: Array<{ thread_key: string; title: string }>
  linkedClusters?: number[][]
  messages: Array<{
    sentAtIso: string
    senderIdx: number
    charCount: number
    flags: number
  }>
  edges?: Array<[number, number]>
  threadMemberships?: Array<[number, number]>
}): ArrayBuffer {
  const nMessages = params.messages.length
  const edges = params.edges ?? []
  const threadMemberships = params.threadMemberships ?? []
  const metaJson = JSON.stringify({
    corpus_id: 'c-parity',
    snapshot_id: 's-parity',
    manifest_hash: 'mh-1',
    archive_min_sent_at: params.messages[0]?.sentAtIso ?? null,
    archive_max_sent_at: params.messages[nMessages - 1]?.sentAtIso ?? null,
    participants: params.participants,
    threads: params.threads ?? [],
    linked_clusters: params.linkedClusters ?? [],
  })
  const rawMeta = new TextEncoder().encode(metaJson)
  const paddedMetaLen = Math.ceil(rawMeta.byteLength / 8) * 8
  const flagsPad = Math.ceil(nMessages / 4) * 4
  const thIdxPad = Math.ceil((threadMemberships.length * 2) / 4) * 4
  const totalBytes =
    32 +
    paddedMetaLen +
    nMessages * 8 +
    nMessages * 4 +
    nMessages * 4 +
    flagsPad +
    edges.length * 8 +
    thIdxPad +
    threadMemberships.length * 4

  const buf = new ArrayBuffer(totalBytes)
  const view = new DataView(buf)
  const u8 = new Uint8Array(buf)
  for (let i = 0; i < 4; i += 1) view.setUint8(i, FACTS_PACK_MAGIC.charCodeAt(i))
  view.setUint32(4, FACTS_PACK_VERSION, true)
  view.setUint32(8, nMessages, true)
  view.setUint32(12, edges.length, true)
  view.setUint32(16, threadMemberships.length, true)
  view.setUint32(20, paddedMetaLen, true)
  view.setUint32(24, 0, true)
  view.setUint32(28, 0, true)

  u8.set(rawMeta, 32)
  for (let i = rawMeta.byteLength; i < paddedMetaLen; i += 1) u8[32 + i] = 0x20

  let off = 32 + paddedMetaLen
  const sentArr = new BigInt64Array(buf, off, nMessages)
  off += nMessages * 8
  const senderArr = new Int32Array(buf, off, nMessages)
  off += nMessages * 4
  const charArr = new Int32Array(buf, off, nMessages)
  off += nMessages * 4
  const flagsArr = new Uint8Array(buf, off, nMessages)
  off += flagsPad
  const edgeSrcArr = new Uint32Array(buf, off, edges.length)
  off += edges.length * 4
  const edgeTgtArr = new Uint32Array(buf, off, edges.length)
  off += edges.length * 4
  const thIdxArr = new Uint16Array(buf, off, threadMemberships.length)
  off += thIdxPad
  const thMsgArr = new Uint32Array(buf, off, threadMemberships.length)

  for (let i = 0; i < nMessages; i += 1) {
    sentArr[i] = BigInt(Date.parse(params.messages[i].sentAtIso)) * 1000n
    senderArr[i] = params.messages[i].senderIdx
    charArr[i] = params.messages[i].charCount
    flagsArr[i] = params.messages[i].flags
  }
  for (let i = 0; i < edges.length; i += 1) {
    edgeSrcArr[i] = edges[i][0]
    edgeTgtArr[i] = edges[i][1]
  }
  for (let i = 0; i < threadMemberships.length; i += 1) {
    thIdxArr[i] = threadMemberships[i][0]
    thMsgArr[i] = threadMemberships[i][1]
  }
  return buf
}

describe('Phase 3 columnar engine, WindowedList hardening, and UI regression fixes', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('computes exact BigInt rational Kitagawa Simpson reversal, Manski bounds, right-censoring, and linked-account slices from HFP1 pack', () => {
    // Construct a Simpson's reversal across short (<50) vs long (>=200) length strata:
    // Early period (Jan 1..5):
    //   short: 1/2 (50%), long: 9/10 (90%) -> pooled 10/12 = 83.3333%
    // Late period (Jan 10..15):
    //   short: 6/10 (60%), long: 2/2 (100%) -> pooled 8/12 = 66.6667% (pooled drops -16.6667 pp!)
    //   Kitagawa within-context change is +10.0 pp (BOTH strata improved +10 pp!), composition -26.6667 pp!
    const messages: Array<{ sentAtIso: string; senderIdx: number; charCount: number; flags: number }> = []
    const pushDay = (day: number, senderIdx: number, charCount: number, flags: number) => {
      const dd = String(day).padStart(2, '0')
      const hh = String(messages.length % 24).padStart(2, '0')
      messages.push({ sentAtIso: `2025-01-${dd}T${hh}:00:00Z`, senderIdx, charCount, flags })
    }

    // Early: 2 short (1 confirmed, 1 neg), 10 long (9 confirmed, 1 neg)
    pushDay(1, 0, 20, FLAG_HAS_OTHER_RESOLVED_REPLY | FLAG_IS_QUESTION)
    pushDay(1, 1, 20, 0)
    for (let i = 0; i < 9; i += 1) {
      pushDay(2 + (i % 3), i % 2, 240, FLAG_HAS_OTHER_RESOLVED_REPLY)
    }
    pushDay(4, 2, 240, 0) // alias account of participant 0

    // Add 1 unresolved-sender message in early period (MUST be excluded from person aggregates!)
    pushDay(5, -1, 120, 0)

    // Late: 10 short (6 confirmed, 4 neg), 2 long (2 confirmed)
    for (let i = 0; i < 6; i += 1) {
      pushDay(10 + (i % 3), i % 2, 20, FLAG_HAS_OTHER_RESOLVED_REPLY)
    }
    for (let i = 0; i < 4; i += 1) {
      pushDay(13, i % 2, 20, i === 3 ? FLAG_HAS_UNRESOLVED_REPLY : 0)
    }
    pushDay(15, 0, 240, FLAG_HAS_OTHER_RESOLVED_REPLY)
    pushDay(15, 1, 240, FLAG_HAS_OTHER_RESOLVED_REPLY)

    const buf = buildTestHfp1Buffer({
      participants: ['p-anna', 'p-boris', 'p-anna-alt'],
      threads: [{ thread_key: 'th-norms', title: 'Нормы чата' }],
      linkedClusters: [[0, 2]],
      messages,
      edges: [
        [1, 0], // p-boris replies to p-anna's msg 0
        [11, 10], // p-anna-alt reply edge
      ],
      threadMemberships: [
        [0, 0],
        [0, 2],
      ],
    })

    const pack = parseFactsPack(buf)
    expect(pack.nMessages).toBe(25)

    // Split right at 2025-01-08T00:00:00Z with 0h censor window to isolate exact Simpson math.
    const groupRes = computeGroupPeriodComparisonLocal(pack, {
      splitAtIso: '2025-01-08T00:00:00Z',
      censorWindowHours: 0,
    })
    expect(groupRes.period_comparison.available).toBe(true)
    const result = groupRes.period_comparison.all_participants!.result!
    // Unresolved sender message (index 12) MUST be excluded (12 early + 12 late = 24, not 25).
    expect(result.totals?.before.eligible).toBe(12)
    expect(result.totals?.after.eligible).toBe(12)
    expect(result.pooled_before).toBe('5/6')
    expect(result.pooled_after).toBe('2/3')
    expect(result.total_change).toBe('-1/6')
    expect(result.kitagawa_decomposition.status).toBe('available')
    expect(result.kitagawa_decomposition.within_context_change).toBe('1/10')
    expect(result.kitagawa_decomposition.within_context_change_pp).toBe(10)
    expect(result.kitagawa_decomposition.direction_reversal).toBe(true)
    // Manski bounds account for the 1 unresolved-reply message in the late period!
    expect(result.missingness_bounds?.decisive_unresolved_count).toBe(1)
    expect(result.missingness_bounds?.after_upper).toBe('3/4')

    // Increasing censor window to 72h right-censors the 3 negative Jan 13 messages (within 72h of Jan 15).
    const censoredRes = computeGroupPeriodComparisonLocal(pack, {
      splitAtIso: '2025-01-08T00:00:00Z',
      censorWindowHours: 72,
    })
    expect(censoredRes.right_censored_messages_count).toBeGreaterThan(0)
    expect(
      censoredRes.period_comparison.all_participants!.result!.missingness_bounds!
        .decisive_unresolved_count,
    ).toBeGreaterThan(1)

    // Participant slice with includeLinkedAccounts=true includes p-anna-alt's messages!
    const singleSlice = computeParticipantSliceLocal(pack, {
      participantId: 'p-anna',
      dimension: 'purpose',
      includeLinkedAccounts: false,
    })
    const clusterSlice = computeParticipantSliceLocal(pack, {
      participantId: 'p-anna',
      dimension: 'purpose',
      includeLinkedAccounts: true,
    })
    expect(clusterSlice.slice_a.eligible_messages + clusterSlice.slice_b.eligible_messages).toBe(
      singleSlice.slice_a.eligible_messages + singleSlice.slice_b.eligible_messages + 1,
    )

    // Topic slice partitions p-anna's thread membership cleanly.
    const topicSlice = computeParticipantSliceLocal(pack, {
      participantId: 'p-anna',
      dimension: 'topic',
      sliceA: 'th-norms',
    })
    expect(topicSlice.available).toBe(true)
    expect(topicSlice.slice_a.eligible_messages).toBe(2)
  })

  it('WindowedList renders all items natively on compact viewports (<=900px) and auto-scrolls selectedKey on desktop', () => {
    const items = Array.from({ length: 150 }, (_, i) => ({ id: `id-${i}`, label: `Участник ${i}` }))

    // 1. Compact viewport (mobile/tablet <= 900px): ALL 150 items rendered directly without windowing!
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('900px'),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    )
    const { rerender } = render(
      <WindowedList
        className="vw-picks"
        role="listbox"
        ariaLabel="Выбор участника"
        items={items}
        getKey={(it) => it.id}
        selectedKey="id-140"
        renderItem={(it) => (
          <button key={it.id} type="button" role="option" aria-selected={it.id === 'id-140'}>
            {it.label}
          </button>
        )}
      />,
    )
    expect(screen.getByRole('listbox')).not.toHaveAttribute('data-windowed')
    expect(screen.getAllByRole('option')).toHaveLength(150)

    // 2. Desktop viewport (> 900px): windows list AND auto-mounts selectedKey #140!
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    )
    rerender(
      <WindowedList
        key="desktop"
        className="vw-picks"
        role="listbox"
        ariaLabel="Выбор участника"
        items={items}
        getKey={(it) => it.id}
        selectedKey="id-140"
        renderItem={(it) => (
          <button key={it.id} type="button" role="option" aria-selected={it.id === 'id-140'}>
            {it.label}
          </button>
        )}
      />,
    )
    const listbox = screen.getByRole('listbox')
    expect(listbox).toHaveAttribute('data-windowed', 'true')
    expect(screen.getByRole('option', { name: 'Участник 140' })).toBeInTheDocument()
  })

  it('ParticipantScoreSvg loads conversation-graph on >200-message archives when messages=[] but hasWorkspaceMessages=true', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/conversation-graph')) {
        return new Response(
          JSON.stringify({
            run: { snapshot_id: 's1', status: 'completed' },
            messages: [
              {
                id: 'm1',
                external_id: '1',
                sender_id: 'p1',
                sender_name: 'Анна',
                sent_at: '2025-01-01T10:00:00Z',
                text: 'Привет?',
              },
              {
                id: 'm2',
                external_id: '2',
                sender_id: 'p2',
                sender_name: 'Борис',
                sent_at: '2025-01-01T10:05:00Z',
                text: 'Привет!',
              },
            ],
            explicit_replies: [{ source_message_id: 'm2', target_message_id: 'm1' }],
            response_relations: [],
            discourse_relations: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <ParticipantScoreSvg
          corpusId="c-big"
          snapshotId="s1"
          participantId="p1"
          participantName="Анна"
          messages={[]}
          hasWorkspaceMessages
          topPartners={[
            {
              participant_id: 'p2',
              display_name: 'Борис',
              pair_key: 'p1:p2',
              sent_to_partner: 1,
              received_from_partner: 1,
            },
          ]}
        />
      </QueryClientProvider>,
    )

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/api/corpora/c-big/conversation-graph'),
        expect.anything(),
      )
    })
  })

  it('GroupPortraitPanel preserves split-date input focus during pending refetch and resets cleanly', async () => {
    const basePortrait = {
      corpus_id: 'c1',
      snapshot_id: 's1',
      snapshot_manifest_hash: 'mh1',
      archive_min_sent_at: '2025-01-01T00:00:00Z',
      archive_max_sent_at: '2025-01-31T00:00:00Z',
      coverage: {
        total_messages: 10,
        resolved_sender_messages: 10,
        unresolved_sender_messages: 0,
        resolved_participants_count: 2,
        total_corpus_participants_count: 2,
        conversations_count: 1,
        explicit_replies_in_snapshot: 4,
        missing_reply_targets_count: 0,
        question_messages_count: 2,
        right_censored_messages_count: 0,
        censor_window_hours: 24,
        continuing_threads_count: 0,
        live_group_claims_count: 0,
        archive_bounded_note: '',
        unresolved_excluded_note: '',
      },
      period_comparison: {
        available: false,
        unavailable_reason: 'Недостаточно сообщений',
        split_at: '2025-01-15T00:00:00Z',
        split_strategy: 'midpoint_messages',
        outcome_definition: 'received_explicit_reply_from_other_resolved_participant',
        all_participants: null,
        continuing_participants: null,
        continuing_participants_count: 0,
        before_only_participants_count: 0,
        after_only_participants_count: 0,
        reversals_or_notes: [],
      },
      attention_and_roles: {
        participants: [],
        total_active_resolved_participants: 0,
        unresolved_sender_messages_excluded: 0,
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
      live_claims: { corpus_id: 'c1', items: [], lens_counts: {}, participants: [] },
    }

    let resolveSecond!: (res: Response) => void
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('split_at=')) {
        return new Promise<Response>((resolve) => {
          resolveSecond = resolve
        })
      }
      return Promise.resolve(
        new Response(JSON.stringify(basePortrait), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
    })
    vi.stubGlobal('fetch', fetchMock)

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <GroupPortraitPanel
          corpusId="c1"
          snapshotId="s1"
          lens=""
          onOpenSourceAnchor={vi.fn()}
          onNavigatePlacement={vi.fn()}
        />
      </QueryClientProvider>,
    )

    const dateInput = (await screen.findByLabelText('Граница периодов')) as HTMLInputElement
    dateInput.focus()
    expect(document.activeElement).toBe(dateInput)

    // Trigger a custom split_at refetch that stays pending; input MUST stay mounted & focused!
    fireEvent.change(dateInput, { target: { value: '2025-01-20' } })
    expect(screen.getByLabelText('Граница периодов')).toBe(dateInput)
    expect(document.activeElement).toBe(dateInput)
    expect(await screen.findByText('Обновляем…')).toBeVisible()

    // Resolve and clear date input back to empty -> resets to auto-midpoint cleanly.
    resolveSecond(
      new Response(
        JSON.stringify({
          ...basePortrait,
          period_comparison: { ...basePortrait.period_comparison, split_at: '2025-01-20T00:00:00Z' },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    await waitFor(() => {
      expect(screen.queryByText('Обновляем…')).not.toBeInTheDocument()
    })
    fireEvent.change(dateInput, { target: { value: '' } })
    expect(screen.queryByRole('button', { name: 'Авто-середина' })).not.toBeInTheDocument()
  })

  it('ObservatoryOverview resets lazy fold open state across corpus switches', async () => {
    const makeOverview = (corpusId: string, snapId: string, hashMarker: string) => ({
      artifact_id: `art-${corpusId}`,
      analysis_version: 'v1',
      content_hash: `${hashMarker}0123456789abcdef`,
      generated_at: '2025-01-15T10:00:00Z',
      corpus: { id: corpusId, name: hashMarker, privacy_policy: 'local_only' },
      snapshot: { id: snapId, manifest_hash: `mh-${corpusId}-12345678`, message_count: 10 },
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
        roles: { participants: [], participant_profiles: [], communities: [], taxonomy: [] },
        lexical_evolution: { periods: [], themes: [], drifting_terms: [], emerging_terms: [] },
        semantic_themes: { themes: [], status: 'unavailable' },
        reply_structure: {
          explicit_replies: 2,
          resolved_reply_relations: 2,
          target_resolution_rate: 1.0,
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

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/c-a/observatory')) {
          return new Response(JSON.stringify(makeOverview('c-a', 's-a', 'ALPHA_HASH_')), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.includes('/c-b/observatory')) {
          return new Response(JSON.stringify(makeOverview('c-b', 's-b', 'BETA_HASH__')), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.includes('/recalculation-status')) {
          return new Response(
            JSON.stringify({ stale_run_types: [], recalculation_state: 'idle' }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          )
        }
        return new Response('{}', { status: 404 })
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { rerender } = render(
      <QueryClientProvider client={client}>
        <ObservatoryOverview corpusId="c-a" snapshotId="s-a" onOpenEvidence={vi.fn()} />
      </QueryClientProvider>,
    )

    const detailsSummary = await screen.findByText('Технические сведения')
    fireEvent.click(detailsSummary)
    expect(await screen.findByText(/ALPHA_HASH_/)).toBeInTheDocument()

    // Switch to Corpus B -> lazy fold MUST reset to closed/unmounted!
    rerender(
      <QueryClientProvider client={client}>
        <ObservatoryOverview corpusId="c-b" snapshotId="s-b" onOpenEvidence={vi.fn()} />
      </QueryClientProvider>,
    )
    await screen.findByText('Технические сведения')
    expect(screen.queryByText(/BETA_HASH__/)).not.toBeInTheDocument()
  })
})
