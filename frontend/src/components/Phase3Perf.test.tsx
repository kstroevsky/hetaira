import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { attachIdbQueryCachePersistence } from '../api/idbCache'
import { removeDeletedCorpusQueries } from '../api/queryOptions'
import { GroupPortraitPanel } from './GroupPortraitPanel'
import { MetricTip, TooltipProvider } from './MetricTip'
import { ObservatoryOverview } from './ObservatoryOverview'
import { ParticipantScoreSvg } from './ui/ParticipantScoreSvg'
import { WindowedList } from './ui/WindowedList'
import * as columnarClient from '../workers/columnarClient'
import {
  FACTS_PACK_MAGIC,
  FACTS_PACK_VERSION,
  FLAG_HAS_OTHER_RESOLVED_REPLY,
  FLAG_HAS_UNRESOLVED_REPLY,
  FLAG_IS_QUESTION,
  computeGroupPeriodComparisonLocal,
  computeParticipantSliceLocal,
  parseFactsPack,
  pyFormatFixed,
  rat,
  ratPp,
  ratio4,
} from '../workers/columnarMath'

function buildTestHfp1Buffer(params: {
  participants: string[]
  threads?: Array<{ thread_key: string; title: string }>
  linkedClusters?: number[][]
  messages: Array<{
    sentAtIso: string
    senderIdx: number
    charCount: number
    ownCharCount?: number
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
  const ownCharArr = new Int32Array(buf, off, nMessages)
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
    ownCharArr[i] = params.messages[i].ownCharCount ?? params.messages[i].charCount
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

  it('leaves forwarded messages and quoted text out of the text measures, not out of the replies', () => {
    const at = (day: number) => `2025-01-0${day}T10:00:00Z`
    const pack = parseFactsPack(
      buildTestHfp1Buffer({
        participants: ['p-anna', 'p-boris'],
        messages: [
          { sentAtIso: at(1), senderIdx: 0, charCount: 26, flags: FLAG_IS_QUESTION },
          { sentAtIso: at(2), senderIdx: 0, charCount: 240, ownCharCount: 12, flags: 0 },
          {
            sentAtIso: at(3),
            senderIdx: 0,
            charCount: 300,
            ownCharCount: -1,
            flags: FLAG_HAS_OTHER_RESOLVED_REPLY,
          },
        ],
      }),
    )
    const rest = computeParticipantSliceLocal(pack, {
      participantId: 'p-anna',
      dimension: 'purpose',
      censorWindowHours: 0,
    }).slice_b
    expect(rest.eligible_messages).toBe(2)
    expect(rest.own_messages).toBe(1)
    expect(rest.substantive_count).toBe(0)
    expect(rest.median_chars).toBe(12)
    expect(rest.confirmed_replied_to).toBe(1)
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

  it('matches CPython half-to-even rounding and emits cohort sign-reversal warning + exact stratum labels (F2, F6)', () => {
    // 1. Exact CPython IEEE-754 float rounding boundary parity
    expect(ratPp(rat(1, 16000))).toBe(0.0063)
    expect(ratPp(rat(3, 16000))).toBe(0.0187)
    expect(ratio4(1, 32)).toBe(0.0312)
    expect(ratio4(3, 32)).toBe(0.0938)
    expect(pyFormatFixed(6.25, 1, true)).toBe('+6.2')
    expect(pyFormatFixed(-6.25, 1, true)).toBe('-6.2')
    expect(pyFormatFixed(6.35, 1, true)).toBe('+6.3')

    // 2. Cohort turnover sign reversal:
    // Continuing participant p0 improves from 1/4 (25%) -> 3/4 (75%) (+50.0 pp).
    // Before-only participant p1 has 6/6 (100%); after-only participant p2 has 0/6 (0%).
    // All participants drop from 7/10 (70%) -> 3/10 (30%) (-40.0 pp)!
    const messages: Array<{ sentAtIso: string; senderIdx: number; charCount: number; flags: number }> = []
    const add = (day: number, hour: number, senderIdx: number, charCount: number, replied: boolean) => {
      const dd = String(day).padStart(2, '0')
      const hh = String(hour).padStart(2, '0')
      messages.push({
        sentAtIso: `2025-01-${dd}T${hh}:00:00Z`,
        senderIdx,
        charCount,
        flags: replied ? FLAG_HAS_OTHER_RESOLVED_REPLY : 0,
      })
    }
    // Early period (Jan 1..3): p0 1/4, p1 6/6
    add(1, 1, 0, 25, true)
    add(1, 2, 0, 25, false)
    add(1, 3, 0, 120, false)
    add(1, 4, 0, 240, false)
    for (let i = 0; i < 6; i += 1) add(2, i + 1, 1, 120, true)
    // Late period (Jan 10..12): p0 3/4, p2 0/6
    add(10, 1, 0, 25, true)
    add(10, 2, 0, 25, true)
    add(10, 3, 0, 120, true)
    add(10, 4, 0, 240, false)
    for (let i = 0; i < 6; i += 1) add(11, i + 1, 2, 120, false)

    const pack = parseFactsPack(
      buildTestHfp1Buffer({
        participants: ['p-cont', 'p-early', 'p-late'],
        messages,
      }),
    )
    const res = computeGroupPeriodComparisonLocal(pack, {
      splitAtIso: '2025-01-06T00:00:00Z',
      censorWindowHours: 0,
    })
    expect(res.period_comparison.available).toBe(true)
    const strata = res.period_comparison.all_participants!.result!.kitagawa_decomposition.common_strata
    expect(strata.map((s) => s.label)).toEqual([
      'Развёрнутые (≥200 симв.)',
      'Средние (50–199 симв.)',
      'Короткие (<50 симв.)',
    ])
    expect(res.period_comparison.reversals_or_notes).toContain(
      'Смена состава участников меняет знак тренда: у постоянных участников сдвиг +50.0 п.п., а по всем участникам -40.0 п.п.',
    )

    // 3. No continuing cohort uses exact server unavailable_reason text
    const noOverlapPack = parseFactsPack(
      buildTestHfp1Buffer({
        participants: ['p-early', 'p-late'],
        messages: [
          { sentAtIso: '2025-01-01T01:00:00Z', senderIdx: 0, charCount: 25, flags: 0 },
          { sentAtIso: '2025-01-01T02:00:00Z', senderIdx: 0, charCount: 25, flags: 0 },
          { sentAtIso: '2025-01-10T01:00:00Z', senderIdx: 1, charCount: 25, flags: 0 },
          { sentAtIso: '2025-01-10T02:00:00Z', senderIdx: 1, charCount: 25, flags: 0 },
        ],
      }),
    )
    const noOverlapRes = computeGroupPeriodComparisonLocal(noOverlapPack, {
      splitAtIso: '2025-01-05T00:00:00Z',
      censorWindowHours: 0,
    })
    expect(noOverlapRes.period_comparison.continuing_participants?.unavailable_reason).toBe(
      'Нет участников с сообщениями в обоих периодах; сравнение постоянной когорты недоступно.',
    )
  })

  it('GroupPortraitPanel shows pending state while worker computes and falls back to server split_at on worker failure (F1)', async () => {
    const makePortrait = (splitAt: string, withinPp: number) => ({
      corpus_id: 'c1',
      snapshot_id: 's1',
      snapshot_manifest_hash: 'mh1',
      archive_min_sent_at: '2025-01-01T00:00:00Z',
      archive_max_sent_at: '2025-01-31T00:00:00Z',
      coverage: {
        total_messages: 20,
        resolved_sender_messages: 20,
        unresolved_sender_messages: 0,
        resolved_participants_count: 2,
        total_corpus_participants_count: 2,
        conversations_count: 1,
        explicit_replies_in_snapshot: 10,
        missing_reply_targets_count: 0,
        question_messages_count: 4,
        right_censored_messages_count: 0,
        censor_window_hours: 24,
        continuing_threads_count: 0,
        live_group_claims_count: 0,
        archive_bounded_note: '',
        unresolved_excluded_note: '',
      },
      period_comparison: {
        available: true,
        unavailable_reason: null,
        split_at: splitAt,
        split_strategy: 'explicit',
        outcome_definition: 'received_explicit_reply_from_other_resolved_participant',
        all_participants: {
          result: {
            status: 'available',
            reason: null,
            pooled_before: '1/2',
            pooled_after: '3/5',
            total_change: '1/10',
            pooled_before_pp: 50,
            pooled_after_pp: 60,
            total_change_pp: withinPp,
            totals: {
              before: { eligible: 10, confirmed: 5, unresolved: 0 },
              after: { eligible: 10, confirmed: 6, unresolved: 0 },
            },
            missingness_bounds: {
              before_lower: '1/2',
              before_upper: '1/2',
              after_lower: '3/5',
              after_upper: '3/5',
              before_lower_pp: 50,
              before_upper_pp: 50,
              after_lower_pp: 60,
              after_upper_pp: 60,
              diff_lower: '1/10',
              diff_upper: '1/10',
              diff_lower_pp: withinPp,
              diff_upper_pp: withinPp,
              crosses_zero: false,
              direction_ambiguous: false,
              decisive_unresolved_count: 0,
              decisive_strata: [],
            },
            kitagawa_decomposition: {
              status: 'available',
              reason: null,
              common_strata: [],
              dropped_before_strata: [],
              dropped_after_strata: [],
              within_context_change: '1/10',
              composition_change: '0/1',
              total_common_change: '1/10',
              within_context_change_pp: withinPp,
              composition_change_pp: 0,
              total_common_change_pp: withinPp,
              direction_reversal: false,
            },
          },
          limitations: [],
        },
        continuing_participants: null,
        continuing_participants_count: 2,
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
    })

    let resolveWorker!: (val: null) => void
    vi.spyOn(columnarClient, 'useSnapshotFactsPack').mockReturnValue({
      packKey: 'c1:s1',
      etag: 'W/"p1"',
      nMessages: 20,
      fromOpfs: false,
      archiveMinSentAt: '2025-01-01T00:00:00Z',
      archiveMaxSentAt: '2025-01-31T00:00:00Z',
    })
    vi.spyOn(columnarClient, 'runLocalGroupPeriodCompare').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveWorker = resolve
        }),
    )

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('split_at=2025-01-05')) {
        return new Response(JSON.stringify(makePortrait('2025-01-05T00:00:00Z', 12.5)), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response(JSON.stringify(makePortrait('2025-01-12T00:00:00Z', 0.4)), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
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

    // Initial auto-split renders +0,4 п.п. — also expand 'Как посчитали' (N1) to verify
    // stale disclosure totals/notes are hidden while a new split is pending!
    expect(await screen.findByText('+0,4 п.п.')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Как посчитали'))
    expect(screen.getByText(/Общий сдвиг \+0,4 п\.п\./)).toBeInTheDocument()

    // User picks custom split date 2025-01-05 while worker is pending:
    // MUST show pending status and MUST NOT show auto-split +0,4 п.п. in EITHER hero or 'Как посчитали'!
    const dateInput = screen.getByLabelText('Граница периодов') as HTMLInputElement
    fireEvent.change(dateInput, { target: { value: '2025-01-05' } })

    expect(await screen.findByText('Пересчитываем…')).toBeInTheDocument()
    expect(screen.queryByText('+0,4 п.п.')).not.toBeInTheDocument()
    expect(screen.queryByText(/Общий сдвиг \+0,4 п\.п\./)).not.toBeInTheDocument()
    expect(screen.getByText('Пересчитываем показатели периода и окна отклика…')).toBeInTheDocument()

    // Simulate worker crash returning `null`: panel MUST fall back to server `split_at=2025-01-05`!
    resolveWorker(null)

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('split_at=2025-01-05T00%3A00%3A00Z'),
        expect.anything(),
      )
    })
    expect(await screen.findByText('+12,5 п.п.')).toBeInTheDocument()
    expect(screen.getByText(/Общий сдвиг \+12,5 п\.п\./)).toBeInTheDocument()
  })

  it('idbCache ignores routine TanStack GC removals and prevents BroadcastChannel echo storms (F3)', async () => {
    // Wire a deterministic in-memory BroadcastChannel bus between two simulated tabs.
    const peers = new Set<FakeBroadcastChannel>()
    const postedMessages: Array<{ sender: number; msg: unknown }> = []
    let nextPeerId = 1
    class FakeBroadcastChannel {
      readonly id = nextPeerId++
      onmessage: ((event: MessageEvent) => void) | null = null
      constructor(public readonly name: string) {
        peers.add(this)
      }
      postMessage(msg: unknown) {
        postedMessages.push({ sender: this.id, msg })
        for (const peer of peers) {
          if (peer !== this && peer.name === this.name && peer.onmessage) {
            peer.onmessage({ data: msg } as MessageEvent)
          }
        }
      }
      close() {
        peers.delete(this)
      }
    }
    vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel)

    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const detach1 = attachIdbQueryCachePersistence(qc1)
    const detach2 = attachIdbQueryCachePersistence(qc2)

    try {
      // Seed 3 active queries in BOTH tabs using real QueryObservers.
      const keys = [
        ['group-portrait', 'c1', 's1', '', ''],
        ['corpus-participants', 'c1', 's1'],
        ['relationship-pairs', 'c1', 's1'],
      ] as const
      let totalFetches = 0
      const unsubs: Array<() => void> = []
      for (const qc of [qc1, qc2]) {
        for (const key of keys) {
          qc.setQueryData(key, { ok: true })
          const observer = new QueryObserver(qc, {
            queryKey: key,
            staleTime: Number.POSITIVE_INFINITY,
            queryFn: async () => {
              totalFetches += 1
              return { ok: true, seq: totalFetches }
            },
          })
          unsubs.push(observer.subscribe(() => {}))
        }
      }
      expect(totalFetches).toBe(0)

      // 1. Routine GC removal of an idle query in Tab 1 MUST NOT broadcast delete-corpus or evict Tab 2!
      qc1.setQueryData(['archive-search-facets', 'c1', 's1'], { idle: true })
      qc1.removeQueries({ queryKey: ['archive-search-facets', 'c1', 's1'] })
      await Promise.resolve()
      expect(postedMessages).toHaveLength(0)
      for (const key of keys) {
        expect(qc2.getQueryData(key)).toBeDefined()
      }

      // 2. Invalidating all 3 active queries for c1 in Tab 1 MUST coalesce to EXACTLY 1
      //    BroadcastChannel message and trigger ZERO echo back to Tab 1!
      await Promise.all(keys.map((key) => qc1.invalidateQueries({ queryKey: key })))
      await waitFor(() => {
        expect(totalFetches).toBe(6)
      })
      await new Promise((r) => setTimeout(r, 20))
      expect(postedMessages).toHaveLength(1)
      expect(postedMessages[0].msg).toEqual({ type: 'invalidate-corpus', corpusId: 'c1' })
      // 3 active queries in Tab 1 + 3 active queries in Tab 2 = exactly 6 fetches (no echo storm!).
      expect(totalFetches).toBe(6)

      // 3. Repeat invalidation from a tab whose queries are INACTIVE and ALREADY invalidated
      //    MUST still reach sibling tabs with zero echo (N2)!
      for (const fn of unsubs.splice(0, keys.length)) fn() // detach Tab 1 observers -> inactive
      postedMessages.length = 0
      totalFetches = 0
      await qc1.invalidateQueries({ queryKey: ['group-portrait', 'c1'] })
      await waitFor(() => {
        expect(totalFetches).toBe(3) // Tab 2's 3 active queries refetch
      })
      expect(postedMessages).toHaveLength(1)

      // Second consecutive invalidation while Tab 1's query is STILL inactive & already invalidated
      await qc1.invalidateQueries({ queryKey: ['group-portrait', 'c1'] })
      await waitFor(() => {
        expect(totalFetches).toBe(6) // Tab 2 refreshes again!
      })
      expect(postedMessages).toHaveLength(2)

      // 4. Explicit corpus deletion via removeDeletedCorpusQueries broadcasts delete-corpus ONCE
      //    and evicts c1 from Tab 2 without echo.
      postedMessages.length = 0
      removeDeletedCorpusQueries(qc1, 'c1')
      await Promise.resolve()
      expect(postedMessages).toHaveLength(1)
      expect(postedMessages[0].msg).toEqual({ type: 'delete-corpus', corpusId: 'c1' })
      for (const key of keys) {
        expect(qc2.getQueryData(key)).toBeUndefined()
      }

      for (const fn of unsubs) fn()
    } finally {
      detach1()
      detach2()
    }
  })

  it('columnarClient terminates a silently hung Web Worker on timeout and returns null for server fallback (N4)', async () => {
    const terminated = vi.fn()
    class SilentHangingWorker {
      onmessage: ((event: MessageEvent) => void) | null = null
      onerror: ((event: ErrorEvent) => void) | null = null
      onmessageerror: ((event: MessageEvent) => void) | null = null
      postMessage() {
        // Deliberately never replies and never emits an error event
      }
      terminate() {
        terminated()
      }
    }
    vi.stubGlobal('Worker', SilentHangingWorker)
    const uaSpy = vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 Chrome/135')
    columnarClient.setColumnarWorkerTimeoutMsForTests(40)
    try {
      const res = await columnarClient.runLocalGroupPeriodCompare('c1:s1', '2025-01-05T00:00:00Z', 24)
      expect(res).toBeNull()
      expect(terminated).toHaveBeenCalledTimes(1)
    } finally {
      columnarClient.setColumnarWorkerTimeoutMsForTests(null)
      uaSpy.mockRestore()
    }
  })

  it('MetricTip toggles cleanly without React render-phase subscriber warnings (F7)', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    render(
      <TooltipProvider>
        <MetricTip title="Проверка">Описание метрики</MetricTip>
      </TooltipProvider>,
    )
    const btn = screen.getByRole('button', { name: 'Что означает: Проверка' })
    fireEvent.click(btn)
    expect(screen.getByRole('tooltip')).toHaveTextContent('Описание метрики')
    fireEvent.click(btn)
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    expect(errorSpy).not.toHaveBeenCalled()
  })
})
