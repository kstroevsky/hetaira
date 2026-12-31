import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'

const corpus1 = {
  id: 'c1',
  name: 'Русский архив',
  language: 'ru',
  is_validated_language: true,
  description: '',
  created_at: '2025-01-01T00:00:00Z',
}

const workspacePayload = {
  corpus: corpus1,
  overview: {
    message_count: 10,
    loaded_message_count: 10,
    participant_count: 3,
    validated_language: true,
    epistemic_levels: ['L0', 'L1', 'L2', 'L3', 'L4'],
    snapshot_id: 'snap-s1-1111',
    snapshot_manifest_hash: 'aaaa1111bbbb2222cccc3333',
  },
  run: null,
  messages: [],
  selected_message_id: null,
  microscope: null,
}

const pairsResponse = {
  corpus_id: 'c1',
  snapshot_id: 'snap-s1-1111',
  participants: [
    { id: 'p-anna', display_name: 'Анна', initials: 'АН' },
    { id: 'p-boris', display_name: 'Борис', initials: 'БО' },
    { id: 'p-vera', display_name: 'Вера', initials: 'ВЕ' },
  ],
  pairs: [
    {
      pair_key: 'p-anna:p-boris',
      participant_a: { id: 'p-anna', display_name: 'Анна', initials: 'АН' },
      participant_b: { id: 'p-boris', display_name: 'Борис', initials: 'БО' },
      a_to_b_replies: 2,
      b_to_a_replies: 2,
      total_directed_replies: 4,
      live_claim_count: 0,
    },
    {
      pair_key: 'p-anna:p-vera',
      participant_a: { id: 'p-anna', display_name: 'Анна', initials: 'АН' },
      participant_b: { id: 'p-vera', display_name: 'Вера', initials: 'ВЕ' },
      a_to_b_replies: 0,
      b_to_a_replies: 1,
      total_directed_replies: 1,
      live_claim_count: 0,
    },
  ],
}

function makePairAtlas(overrides: Record<string, unknown> = {}) {
  return {
    corpus_id: 'c1',
    snapshot_id: 'snap-s1-1111',
    pair_key: 'p-anna:p-boris',
    topic_thread_key: null,
    topic_thread_title: null,
    available_topics: [
      {
        thread_key: 'debate-evidence',
        title: 'Стандарты доказательств',
        version: 1,
        debate_category: 'evidence_standard',
      },
    ],
    participant_a: { id: 'p-anna', display_name: 'Анна', initials: 'АН' },
    participant_b: { id: 'p-boris', display_name: 'Борис', initials: 'БО' },
    interaction_status: 'observed',
    availability_note: 'Наблюдается устойчивое взаимодействие (4 направленных ответов).',
    engagement: {
      total_directed_replies: 4,
      a_to_b_replies: 2,
      b_to_a_replies: 2,
      a_initiations: 1,
      b_initiations: 1,
      sustained_exchange_count: 1,
      median_a_to_b_latency_seconds: 600,
      median_b_to_a_latency_seconds: 900,
      substantive_turn_count: 4,
      substantive_turn_share: 1.0,
      episodes: [],
    },
    expressed_alignment: {
      status: 'observed',
      note: 'Согласие, возражения и неопределённые/уточняющие ходы показаны отдельно.',
      agreeing_count: 1,
      disagreeing_count: 1,
      uncertain_or_repair_count: 0,
      agreeing_episodes: [
        {
          origin: 'continuing_thread',
          thread_key: 'debate-evidence',
          thread_title: 'Стандарты доказательств',
          relation_type: 'endorsement',
          status: 'accepted',
          speaker_id: 'p-anna',
          speaker_name: 'Анна',
          target_speaker_id: 'p-boris',
          target_speaker_name: 'Борис',
          message_id: 'm9',
          revision_id: 'r9',
          sent_at: '2025-02-15T10:15:00Z',
          excerpt: 'Согласна с этим разграничением.',
          source_anchor: {
            corpus_id: 'c1',
            snapshot_id: 'snap-s1-1111',
            message_id: 'm9',
            revision_id: 'r9',
          },
        },
      ],
      disagreeing_episodes: [
        {
          origin: 'discourse_relation',
          relation_type: 'REJECTS',
          status: 'provisional',
          speaker_id: 'p-boris',
          speaker_name: 'Борис',
          target_speaker_id: 'p-anna',
          target_speaker_name: 'Анна',
          message_id: 'm2',
          revision_id: 'r2',
          sent_at: '2025-01-01T09:10:00Z',
          excerpt: 'Возражаю против приравнивания одиночных кейсов.',
          source_anchor: {
            corpus_id: 'c1',
            snapshot_id: 'snap-s1-1111',
            message_id: 'm2',
            revision_id: 'r2',
          },
        },
      ],
      uncertain_or_repair_episodes: [],
    },
    baseline: {
      scope_snapshot_id: 'snap-s1-1111',
      a_total_messages: 5,
      a_total_explicit_replies: 4,
      a_full_snapshot_to_b_replies: 2,
      a_share_directed_to_b: 0.5,
      b_total_messages: 5,
      b_total_explicit_replies: 4,
      b_full_snapshot_to_a_replies: 2,
      b_share_directed_to_a: 0.5,
      pair_baseline_comparisons: [],
    },
    triad_episodes: [
      {
        third_participant_id: 'p-vera',
        third_participant_name: 'Вера',
        direction: 'third_replied_to_pair',
        message_id: 'm4',
        revision_id: 'r4',
        target_message_id: 'm3',
        target_sender_name: 'Анна',
        sent_at: '2025-01-01T09:30:00Z',
        excerpt: 'Поддержу разграничение Анны и добавлю ветку.',
        source_anchor: {
          corpus_id: 'c1',
          snapshot_id: 'snap-s1-1111',
          message_id: 'm4',
          revision_id: 'r4',
        },
      },
    ],
    live_claims: {
      corpus_id: 'c1',
      view_type: 'pair',
      subject_id: 'p-anna:p-boris',
      lens: null,
      available_lenses: [],
      all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
      participants: pairsResponse.participants,
      items: [],
    },
    ...overrides,
  }
}

function makeIdeaDetail(version: number, linkStatus: 'provisional' | 'accepted' | 'rejected') {
  return {
    id: version === 1 ? 'th-v1' : 'th-v2',
    corpus_id: 'c1',
    snapshot_id: 'snap-s1-1111',
    thread_key: 'debate-evidence',
    version,
    latest_version: linkStatus === 'provisional' ? 1 : 2,
    predecessor_id: version === 1 ? null : 'th-v1',
    title: 'Стандарты доказательств',
    topic_summary: 'Как группа соотносит личный опыт и контролируемые исследования.',
    debate_category: 'evidence_standard',
    status: 'active',
    reviewer: 'operator',
    membership_hash: 'mh1',
    content_hash: version === 1 ? 'ch1' : 'ch2',
    created_at: '2025-01-01T10:00:00Z',
    first_observed_at: '2025-01-01T09:00:00Z',
    archive_earliest_at: '2025-01-01T08:00:00Z',
    archive_latest_at: '2025-02-20T12:00:00Z',
    archive_bound_note: 'Первое наблюдаемое появление ограничено границами загруженного архива.',
    separated_evidence_counts: {
      attention_turns: 3,
      formulations: 0,
      objections: 1,
      distinctions: 1,
      qualifications: 0,
      revisions: 0,
      repetitions: 0,
      reuses_without_endorsement: 1,
      endorsements: 0,
      unresolved_branches: 1,
    },
    episodes: [
      {
        episode_index: 1,
        started_at: '2025-01-01T09:00:00Z',
        ended_at: '2025-01-01T09:10:00Z',
        turn_count: 2,
        gap_hours_since_previous: null,
        is_long_gap: false,
        turns: [
          {
            membership_id: 'mem-1',
            message_id: 'm1',
            revision_id: 'r1',
            external_id: '1',
            conversation_id: 'conv1',
            sender_id: 'p-anna',
            sender_name: 'Анна',
            sender_identity_status: 'resolved',
            sent_at: '2025-01-01T09:00:00Z',
            text: 'Какие источники считать убедительными?',
            text_hash: 'h1',
            episode_index: 1,
            position_in_thread: 0,
            transition_kind: 'first_observed',
            branch_label: 'main',
            membership_status: 'primary',
            attribution_note: '',
            also_in_threads: [
              {
                thread_id: 'th-other',
                thread_key: 'seminar-logistics',
                title: 'Расписание семинаров',
                version: 1,
                membership_status: 'plausible_alternative',
                branch_label: 'main',
              },
            ],
            source_anchor: {
              corpus_id: 'c1',
              snapshot_id: 'snap-s1-1111',
              message_id: 'm1',
              revision_id: 'r1',
            },
          },
          {
            membership_id: 'mem-2',
            message_id: 'm2',
            revision_id: 'r2',
            external_id: '2',
            conversation_id: 'conv1',
            sender_id: null,
            sender_name: 'Неизвестный автор',
            sender_identity_status: 'unresolved',
            sent_at: '2025-01-01T09:10:00Z',
            text: 'Повторяю ссылку без одобрения.',
            text_hash: 'h2',
            episode_index: 1,
            position_in_thread: 1,
            transition_kind: 'reuse_without_endorsement',
            branch_label: 'main',
            membership_status: 'primary',
            attribution_note: '',
            also_in_threads: [],
            source_anchor: {
              corpus_id: 'c1',
              snapshot_id: 'snap-s1-1111',
              message_id: 'm2',
              revision_id: 'r2',
            },
          },
        ],
      },
      {
        episode_index: 2,
        started_at: '2025-02-15T10:00:00Z',
        ended_at: '2025-02-15T10:00:00Z',
        turn_count: 1,
        gap_hours_since_previous: 1080.8,
        is_long_gap: true,
        turns: [
          {
            membership_id: 'mem-3',
            message_id: 'm8',
            revision_id: 'r8',
            external_id: '8',
            conversation_id: 'conv1',
            sender_id: 'p-boris',
            sender_name: 'Борис',
            sender_identity_status: 'resolved',
            sent_at: '2025-02-15T10:00:00Z',
            text: 'Возвращаюсь к январскому спору с новым различением.',
            text_hash: 'h8',
            episode_index: 2,
            position_in_thread: 2,
            transition_kind: 'unresolved_branch',
            branch_label: 'verification-protocol',
            membership_status: 'primary',
            attribution_note: '',
            also_in_threads: [],
            source_anchor: {
              corpus_id: 'c1',
              snapshot_id: 'snap-s1-1111',
              message_id: 'm8',
              revision_id: 'r8',
            },
          },
        ],
      },
    ],
    branches: [
      {
        branch_label: 'main',
        turn_count: 2,
        has_unresolved: false,
        status: 'active',
        first_seen_at: '2025-01-01T09:00:00Z',
        last_seen_at: '2025-01-01T09:10:00Z',
      },
      {
        branch_label: 'verification-protocol',
        turn_count: 1,
        has_unresolved: true,
        status: 'unresolved',
        first_seen_at: '2025-02-15T10:00:00Z',
        last_seen_at: '2025-02-15T10:00:00Z',
      },
    ],
    turns: [],
    links: [
      {
        id: 'lnk-cross-1',
        source_message_id: 'm8',
        source_revision_id: 'r8',
        target_message_id: 'm1',
        target_revision_id: 'r1',
        link_kind: 'cross_episode_continuation',
        evidence_rationale: 'Явная ссылка на январскую дискуссию.',
        time_gap_hours: 1080.8,
        provenance: { origin: 'curated' },
        review_status: linkStatus,
        reviewer: linkStatus === 'provisional' ? null : 'operator',
        reviewed_at: linkStatus === 'provisional' ? null : '2025-02-16T09:00:00Z',
        review_note: '',
      },
    ],
    participant_contributions: [
      {
        participant_id: 'p-anna',
        display_name: 'Анна',
        initials: 'АН',
        total_turns: 1,
        roles: { first_observed: 1 },
      },
      {
        participant_id: 'p-boris',
        display_name: 'Борис',
        initials: 'БО',
        total_turns: 1,
        roles: { unresolved_branch: 1 },
      },
    ],
    versions:
      linkStatus === 'provisional'
        ? [{ id: 'th-v1', version: 1, reviewer: 'operator', content_hash: 'ch1', created_at: '2025-01-01T10:00:00Z' }]
        : [
            { id: 'th-v1', version: 1, reviewer: 'operator', content_hash: 'ch1', created_at: '2025-01-01T10:00:00Z' },
            { id: 'th-v2', version: 2, reviewer: 'operator', content_hash: 'ch2', created_at: '2025-02-16T09:00:00Z' },
          ],
    live_claims: {
      corpus_id: 'c1',
      view_type: 'idea',
      subject_id: 'debate-evidence',
      lens: null,
      available_lenses: [],
      all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
      participants: pairsResponse.participants,
      items: [],
    },
  }
}

function makeSavedInv(id: string, title: string, version: number) {
  return {
    id,
    corpus_id: 'c1',
    title,
    question: 'Един ли стандарт доказательств?',
    scope: {},
    notes: '',
    pinned_snapshot_id: 'snap-s1-1111',
    pinned_snapshot_manifest_hash: 'aaaa1111bbbb2222',
    latest_snapshot_id: 'snap-s1-1111',
    newer_snapshot_available: false,
    live_claim_status_changed: version === 1,
    pinned_revisions: [
      {
        revision: {
          id: `rev-v${version}`,
          corpus_id: 'c1',
          snapshot_id: 'snap-s1-1111',
          interpretation_key: 'evidence-norm',
          version,
          predecessor_id: version === 1 ? null : 'rev-v1',
          evidence_set_id: 'ev1',
          comparison_id: null,
          lens: 'intellectual',
          subject_type: 'group',
          subject_id: null,
          claim:
            version === 1
              ? 'Группа применяет единый стандарт.'
              : 'Стандарт различается между теорией и практикой.',
          scope_statement: 'Снимок S1.',
          alternative_explanation: '',
          next_question: '',
          status: version === 1 ? 'accepted' : 'narrowed',
          producer_kind: 'human',
          reviewer: 'operator',
          consumed_dependencies: [],
          content_hash: `hash-v${version}`,
          created_at: '2025-01-02T00:00:00Z',
        },
        evidence_set: null,
        comparison: null,
        challenges: [],
        revision_history: [],
        live_state: {
          latest_revision_id: 'rev-v2',
          latest_version: 2,
          superseded_in_live: version === 1,
          pending_review_in_live: false,
          live_statuses: ['current'],
          live_invalidation_reasons: [],
        },
      },
    ],
    pinned_evidence_sets: [],
    pinned_comparisons: [],
    content_hash: `inv-hash-${id}`,
    created_at: '2025-01-02T00:00:00Z',
  }
}

function renderApp() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState({}, '', '/')
})

describe('Slice 8: Release surface (Relationships Atlas, Idea History, P2.1 Refresh)', () => {
  it('exposes the 6-entry release surface plus Methods and review divider in Sidebar', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        if (url.includes('/live-claims')) {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              view_type: 'group',
              subject_id: null,
              lens: null,
              available_lenses: [],
              all_lenses: [],
              participants: [],
              items: [],
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    renderApp()
    expect(await screen.findByRole('button', { name: 'Обзор' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Участники' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Отношения' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Идеи и споры' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Корпусы' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Исследования' })).toBeVisible()
    expect(screen.getByText('Методы и проверка')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Граф диалога' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Методы и проверка' }))
    expect(await screen.findByRole('button', { name: 'Граф диалога' })).toBeVisible()
  })

  it('renders P1.3 Relationship Atlas separating engagement from alignment, triad context, and topic filter', async () => {
    const requestedUrls: string[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        requestedUrls.push(url)
        if (url.includes('/api/corpora/c1/relationships/p-anna/p-boris')) {
          if (url.includes('topic_thread_key=debate-evidence')) {
            return new Response(
              JSON.stringify(
                makePairAtlas({
                  topic_thread_key: 'debate-evidence',
                  topic_thread_title: 'Стандарты доказательств',
                  interaction_status: 'sparse',
                  availability_note: 'В теме обнаружен 1 направленный ответ.',
                  engagement: {
                    ...makePairAtlas().engagement,
                    total_directed_replies: 1,
                    a_to_b_replies: 1,
                    b_to_a_replies: 0,
                  },
                }),
              ),
              { status: 200 },
            )
          }
          return new Response(JSON.stringify(makePairAtlas()), { status: 200 })
        }
        if (url.includes('/api/corpora/c1/relationships')) {
          return new Response(JSON.stringify(pairsResponse), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({ items: [], participants: [], available_lenses: [], all_lenses: [] }), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=relationships&corpus=c1&pair=p-anna:p-boris')
    renderApp()

    expect(await screen.findByRole('heading', { level: 1, name: 'Анна и Борис' })).toBeVisible()
    expect(screen.getByText(/Ответ не означает согласия/)).toBeVisible()
    const labeled = within(screen.getByLabelText('Реплики с метками'))
    expect(labeled.getByText('Согласие')).toBeVisible()
    expect(labeled.getByText('Возражение')).toBeVisible()
    expect(screen.getByLabelText('Кто был рядом')).toHaveTextContent('Вера')

    fireEvent.change(screen.getByLabelText('Тема или ветка'), {
      target: { value: 'debate-evidence' },
    })
    expect(await screen.findByText('Обмен разреженный')).toBeVisible()
    expect(
      requestedUrls.some((u) => u.includes('topic_thread_key=debate-evidence')),
    ).toBe(true)
  })

  it('surfaces explicit sparse interaction and unavailable alignment honestly without conflating counts', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/api/corpora/c1/relationships/p-anna/p-vera')) {
          return new Response(
            JSON.stringify(
              makePairAtlas({
                pair_key: 'p-anna:p-vera',
                participant_b: { id: 'p-vera', display_name: 'Вера', initials: 'ВЕ' },
                interaction_status: 'sparse',
                availability_note: 'Наблюдаемое взаимодействие разрежено (1 направленный ответ).',
                expressed_alignment: {
                  status: 'unavailable',
                  note: 'В этом снимке нет проверенных меток согласия/возражения для пары.',
                  agreeing_count: 0,
                  disagreeing_count: 0,
                  uncertain_or_repair_count: 0,
                  agreeing_episodes: [],
                  disagreeing_episodes: [],
                  uncertain_or_repair_episodes: [],
                },
                triad_episodes: [],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora/c1/relationships')) {
          return new Response(JSON.stringify(pairsResponse), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=relationships&corpus=c1&pair=p-anna:p-vera')
    renderApp()

    expect(await screen.findByText('Обмен разреженный')).toBeVisible()
    expect(screen.getByText('Согласны ли они, пока неизвестно')).toBeVisible()
  })

  it('renders P0.4/P1.4 Idea History with long-gap banner, multi-thread chip, unresolved sender isolation, and versioned link review', async () => {
    let reviewed = false
    const reviewPayloads: Array<Record<string, unknown>> = []

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/links/lnk-cross-1/review') && init?.method === 'POST') {
          reviewed = true
          reviewPayloads.push(JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>)
          return new Response(JSON.stringify(makeIdeaDetail(2, 'accepted')), { status: 201 })
        }
        if (url.includes('/api/corpora/c1/ideas/debate-evidence')) {
          if (url.includes('version=1')) {
            return new Response(
              JSON.stringify({
                ...makeIdeaDetail(1, 'provisional'),
                latest_version: reviewed ? 2 : 1,
                versions: makeIdeaDetail(2, reviewed ? 'accepted' : 'provisional').versions,
              }),
              { status: 200 },
            )
          }
          return new Response(
            JSON.stringify(makeIdeaDetail(reviewed ? 2 : 1, reviewed ? 'accepted' : 'provisional')),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora/c1/threads')) {
          return new Response(
            JSON.stringify([
              {
                id: reviewed ? 'th-v2' : 'th-v1',
                corpus_id: 'c1',
                snapshot_id: 'snap-s1-1111',
                thread_key: 'debate-evidence',
                version: reviewed ? 2 : 1,
                title: 'Стандарты доказательств',
                topic_summary: '',
                debate_category: 'evidence_standard',
                status: 'active',
                turn_count: 3,
                episode_count: 2,
                branch_count: 2,
                link_count: 1,
                provisional_link_count: reviewed ? 0 : 1,
                max_gap_hours: 1080.8,
                has_long_gap: true,
                content_hash: reviewed ? 'ch2' : 'ch1',
                created_at: '2025-01-01T10:00:00Z',
              },
            ]),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=ideas&corpus=c1&idea=debate-evidence')
    renderApp()

    expect(await screen.findByText(/Первое наблюдаемое появление:/)).toBeVisible()
    expect(screen.getByText('К теме не возвращались').closest('li')).toHaveTextContent('45 дн.')
    expect(screen.getByRole('button', { name: 'Также в ветке: Расписание семинаров' })).toBeVisible()
    expect(screen.getByText('автор не установлен')).toBeVisible()
    // Unresolved sender is NOT in participant contribution buttons
    const resolvedSection = screen.getByLabelText('Участники дискуссии')
    expect(resolvedSection).toHaveTextContent('Анна1 реплика')
    expect(resolvedSection).not.toHaveTextContent('Неизвестный автор')

    // Review cross-episode link -> creates immutable v2 and exposes v1/v2 version switcher!
    fireEvent.click(screen.getByRole('button', { name: 'Принять связь' }))
    await waitFor(() => expect(reviewPayloads).toHaveLength(1))
    expect(reviewPayloads[0]).toMatchObject({ decision: 'accepted', expected_version: 1 })
    expect(await screen.findByRole('button', { name: 'Версия 2', pressed: true })).toBeVisible()

    // Switch back to pinned v1 -> replays provisional v1 cleanly!
    fireEvent.click(screen.getByRole('button', { name: 'Версия 1' }))
    expect(await screen.findByRole('button', { name: 'Версия 1', pressed: true })).toBeVisible()
    expect(screen.getByText('Предварительно')).toBeVisible()
  })

  it('supports P2.1 Saved Investigation diff and refresh while preserving the pinned original', async () => {
    const savedList = [makeSavedInv('inv-1', 'Исследование стандартов', 1)]
    const refreshedInv = makeSavedInv('inv-2', 'Исследование стандартов (обновление)', 2)

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/saved-investigations/inv-1/refresh') && init?.method === 'POST') {
          if (!savedList.some((x) => x.id === 'inv-2')) savedList.unshift(refreshedInv)
          return new Response(
            JSON.stringify({
              refreshed_investigation: refreshedInv,
              original_investigation_id: 'inv-1',
              diff: {
                investigation_id: 'inv-1',
                corpus_id: 'c1',
                title: 'Исследование стандартов',
                pinned_snapshot_id: 'snap-s1-1111',
                pinned_snapshot_message_count: 10,
                target_snapshot_id: 'snap-s1-1111',
                target_snapshot_message_count: 10,
                snapshot_changed: false,
                message_count_delta: 0,
                new_message_delta: 0,
                has_changes: true,
                counts_by_change: { weakened: 1 },
                claims: [],
              },
            }),
            { status: 201 },
          )
        }
        if (url.includes('/saved-investigations/inv-1/diff')) {
          return new Response(
            JSON.stringify({
              investigation_id: 'inv-1',
              corpus_id: 'c1',
              title: 'Исследование стандартов',
              pinned_snapshot_id: 'snap-s1-1111',
              pinned_snapshot_message_count: 10,
              target_snapshot_id: 'snap-s1-1111',
              target_snapshot_message_count: 10,
              snapshot_changed: false,
              message_count_delta: 0,
              new_message_delta: 0,
              has_changes: true,
              counts_by_change: { weakened: 1 },
              claims: [
                {
                  interpretation_key: 'evidence-norm',
                  pinned_revision_id: 'rev-v1',
                  pinned_version: 1,
                  pinned_snapshot_id: 'snap-s1-1111',
                  pinned_claim: 'Группа применяет единый стандарт.',
                  latest_revision_id: 'rev-v2',
                  latest_version: 2,
                  latest_snapshot_id: 'snap-s1-1111',
                  latest_claim: 'Стандарт различается между теорией и практикой.',
                  latest_status: 'narrowed',
                  change_status: 'weakened',
                  cause_category: 'human_review',
                  explanation: 'Вывод сужен в ревизии v2.',
                  invalidation_event_id: null,
                  later_challenge_count: 1,
                  later_challenge_outcomes: ['narrower_wording'],
                  edited_anchor_message_ids: [],
                  missing_anchor_message_ids: [],
                  ready_for_target_snapshot: true,
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/saved-investigations/inv-2')) {
          return new Response(JSON.stringify(refreshedInv), { status: 200 })
        }
        if (url.includes('/saved-investigations/inv-1')) {
          return new Response(JSON.stringify(savedList.find((x) => x.id === 'inv-1')), { status: 200 })
        }
        if (url.includes('/saved-investigations')) {
          return new Response(JSON.stringify(savedList), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=investigations&corpus=c1&investigation=inv-1')
    renderApp()

    expect(await screen.findByText('Группа применяет единый стандарт.')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Проверить обновления' }))

    expect(await screen.findByText('Ослаблено или сужено')).toBeVisible()
    expect(screen.getByText(/Причина: проверка человеком, версия 1 → 2/)).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Создать обновлённую копию' }))
    expect(
      await screen.findByRole('heading', { name: 'Исследование стандартов (обновление)' }),
    ).toBeVisible()
    expect(
      await screen.findByText('Стандарт различается между теорией и практикой.'),
    ).toBeVisible()

    // Original pinned investigation remains untouched in the sidebar and replays v1!
    fireEvent.click(screen.getByRole('option', { name: /Исследование стандартов 1 вывод, снимок/ }))
    expect(await screen.findByText('Группа применяет единый стандарт.')).toBeVisible()
  })

  it('restores Relationships and Ideas views cleanly across cross-links and browser Back', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/api/corpora/c1/relationships/p-anna/p-boris')) {
          return new Response(JSON.stringify(makePairAtlas()), { status: 200 })
        }
        if (url.includes('/api/corpora/c1/relationships')) {
          return new Response(JSON.stringify(pairsResponse), { status: 200 })
        }
        if (url.includes('/api/corpora/c1/ideas/debate-evidence')) {
          return new Response(JSON.stringify(makeIdeaDetail(1, 'provisional')), { status: 200 })
        }
        if (url.includes('/api/corpora/c1/threads')) {
          return new Response(
            JSON.stringify([
              {
                id: 'th-v1',
                corpus_id: 'c1',
                snapshot_id: 'snap-s1-1111',
                thread_key: 'debate-evidence',
                version: 1,
                title: 'Стандарты доказательств',
                topic_summary: '',
                debate_category: 'evidence_standard',
                status: 'active',
                turn_count: 3,
                episode_count: 2,
                branch_count: 2,
                link_count: 1,
                provisional_link_count: 1,
                max_gap_hours: 1080.8,
                has_long_gap: true,
                content_hash: 'ch1',
                created_at: '2025-01-01T10:00:00Z',
              },
            ]),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    const pairHref = '/?view=relationships&corpus=c1&pair=p-anna:p-boris'
    window.history.replaceState({}, '', pairHref)
    renderApp()

    expect(await screen.findByLabelText('Атлас отношений и парных взаимодействий')).toBeVisible()
    // Jump from Pair Atlas alignment episode to Ideas view
    const branchBtn = await screen.findByRole('button', {
      name: 'Ветка: Стандарты доказательств',
    })
    fireEvent.click(branchBtn)
    expect(await screen.findByLabelText('История идей, дискуссий и сквозных веток')).toBeVisible()
    expect(window.location.search).toContain('view=ideas')
    expect(window.location.search).toContain('idea=debate-evidence')

    // Browser Back restores Relationships Atlas cleanly!
    act(() => {
      window.history.replaceState({}, '', pairHref)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByLabelText('Атлас отношений и парных взаимодействий')).toBeVisible()
  })

  it('blocks S2 refresh honestly when claims are not ready for S2 instead of silently downgrading to S1', async () => {
    const refreshCalls: Array<Record<string, unknown>> = []
    const invS1 = {
      ...makeSavedInv('inv-1', 'Исследование S1', 1),
      latest_snapshot_id: 'snap-s2-2222',
      newer_snapshot_available: true,
      live_claim_status_changed: false,
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/saved-investigations/inv-1/refresh') && init?.method === 'POST') {
          refreshCalls.push(JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>)
          return new Response(JSON.stringify({}), { status: 409 })
        }
        if (url.includes('/saved-investigations/inv-1/diff')) {
          return new Response(
            JSON.stringify({
              investigation_id: 'inv-1',
              corpus_id: 'c1',
              title: 'Исследование S1',
              pinned_snapshot_id: 'snap-s1-1111',
              pinned_snapshot_message_count: 10,
              target_snapshot_id: 'snap-s2-2222',
              target_snapshot_message_count: 15,
              snapshot_changed: true,
              message_count_delta: 5,
              new_message_delta: 5,
              has_changes: true,
              counts_by_change: { snapshot_expanded: 1 },
              claims: [
                {
                  interpretation_key: 'evidence-norm',
                  pinned_revision_id: 'rev-v1',
                  pinned_version: 1,
                  pinned_snapshot_id: 'snap-s1-1111',
                  pinned_claim: 'Группа применяет единый стандарт.',
                  latest_revision_id: 'rev-v1',
                  latest_version: 1,
                  latest_snapshot_id: 'snap-s1-1111',
                  latest_claim: 'Группа применяет единый стандарт.',
                  latest_status: 'accepted',
                  change_status: 'snapshot_expanded',
                  cause_category: 'new_snapshot',
                  explanation: 'Доступен новый снимок (+5 сообщений).',
                  invalidation_event_id: null,
                  later_challenge_count: 0,
                  later_challenge_outcomes: [],
                  edited_anchor_message_ids: ['m1'],
                  missing_anchor_message_ids: ['m2'],
                  ready_for_target_snapshot: false,
                },
              ],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/saved-investigations/inv-1')) {
          return new Response(JSON.stringify(invS1), { status: 200 })
        }
        if (url.includes('/saved-investigations')) {
          return new Response(JSON.stringify([invS1]), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=investigations&corpus=c1&investigation=inv-1')
    renderApp()

    expect((await screen.findAllByText('Группа применяет единый стандарт.'))[0]).toBeVisible()
    // With a newer snapshot the check runs by itself
    expect(await screen.findByText(/Копию на новом снимке пока не создать/)).toBeVisible()
    expect(screen.getByText('нет версии на снимке snap-s2-')).toBeVisible()
    expect(screen.getByText(/изменился текст доказательств: 1/)).toBeVisible()
    expect(screen.getByText(/доказательств нет в новом снимке: 1/)).toBeVisible()

    const s2Btn = screen.getByRole('button', { name: 'Создать копию на новом снимке' })
    expect(s2Btn).toBeDisabled()
    expect(refreshCalls).toHaveLength(0)
  })

  it('canonicalizes reverse pair=b:a URLs, supports manual 0-reply pair selection, and refreshes Pair Atlas live claims after supersede', async () => {
    let superseded = false
    const makePairClaim = () => ({
      placement_id: 'pl-pair-1',
      interpretation_key: 'pair-claim-1',
      view_type: 'pair' as const,
      subject_id: 'p-anna:p-boris',
      lens: 'relational' as const,
      live_status: 'current' as const,
      invalidation_reason: null,
      invalidated_by_event_id: null,
      updated_at: '2025-01-03T00:00:00Z',
      shared_placements: [],
      revision: {
        id: superseded ? 'pair-rev-v2' : 'pair-rev-v1',
        corpus_id: 'c1',
        snapshot_id: 'snap-s1-1111',
        interpretation_key: 'pair-claim-1',
        version: superseded ? 2 : 1,
        predecessor_id: superseded ? 'pair-rev-v1' : null,
        evidence_set_id: 'ev1',
        comparison_id: null,
        lens: 'relational' as const,
        subject_type: 'pair' as const,
        subject_id: 'p-anna:p-boris',
        claim: superseded ? 'Обновлённый парный вывод v2.' : 'Исходный парный вывод v1.',
        scope_statement: 'Снимок S1.',
        alternative_explanation: '',
        next_question: '',
        status: superseded ? ('narrowed' as const) : ('accepted' as const),
        producer_kind: 'human' as const,
        reviewer: 'operator',
        consumed_dependencies: [],
        content_hash: superseded ? 'h2' : 'h1',
        created_at: '2025-01-03T00:00:00Z',
      },
      evidence_set: null,
      comparison: null,
      challenges: [],
      revision_history: [],
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/interpretations/pair-claim-1/supersede') && init?.method === 'POST') {
          superseded = true
          return new Response(JSON.stringify({ revision: makePairClaim().revision }), { status: 201 })
        }
        if (url.includes('/api/corpora/c1/relationships/p-boris/p-vera')) {
          return new Response(
            JSON.stringify(
              makePairAtlas({
                pair_key: 'p-boris:p-vera',
                participant_a: { id: 'p-boris', display_name: 'Борис', initials: 'БО' },
                participant_b: { id: 'p-vera', display_name: 'Вера', initials: 'ВЕ' },
                interaction_status: 'none',
                availability_note: 'Прямых ответов между Борисом и Верой не обнаружено.',
                engagement: {
                  ...makePairAtlas().engagement,
                  total_directed_replies: 0,
                  a_to_b_replies: 0,
                  b_to_a_replies: 0,
                },
                expressed_alignment: {
                  status: 'unavailable',
                  note: 'Нет меток.',
                  agreeing_count: 0,
                  disagreeing_count: 0,
                  uncertain_or_repair_count: 0,
                  agreeing_episodes: [],
                  disagreeing_episodes: [],
                  uncertain_or_repair_episodes: [],
                },
                triad_episodes: [],
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora/c1/relationships/p-anna/p-boris')) {
          return new Response(
            JSON.stringify(
              makePairAtlas({
                live_claims: {
                  corpus_id: 'c1',
                  view_type: 'pair',
                  subject_id: 'p-anna:p-boris',
                  lens: null,
                  available_lenses: ['relational'],
                  all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
                  participants: pairsResponse.participants,
                  items: [makePairClaim()],
                },
              }),
            ),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora/c1/relationships')) {
          return new Response(JSON.stringify(pairsResponse), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    // Reverse-ordered pair=p-boris:p-anna canonicalizes and highlights p-anna:p-boris in sidebar!
    window.history.replaceState({}, '', '/?view=relationships&corpus=c1&pair=p-boris:p-anna')
    renderApp()

    expect(await screen.findByText('Исходный парный вывод v1.')).toBeVisible()
    expect(screen.getByRole('option', { name: /Анна и Борис/ })).toHaveAttribute(
      'aria-selected',
      'true',
    )

    // Supersede live pair claim in-place -> Pair Atlas invalidates and renders v2 immediately!
    fireEvent.click(screen.getByRole('button', { name: 'Новая версия' }))
    fireEvent.change(screen.getByLabelText('Обновлённый вывод'), {
      target: { value: 'Обновлённый парный вывод v2.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Принять новую версию' }))
    expect(
      await screen.findByText('Обновлённый парный вывод v2.', { selector: 'p' }),
    ).toBeVisible()
    expect(screen.getByText(/^версия 2, снимок/)).toBeVisible()

    // Manual pair picker lets user inspect 0-reply pair Борис ↔ Вера!
    fireEvent.change(screen.getByLabelText('Участник А'), { target: { value: 'p-boris' } })
    fireEvent.change(screen.getByLabelText('Участник Б'), { target: { value: 'p-vera' } })
    fireEvent.click(screen.getByRole('button', { name: 'Открыть пару' }))
    expect(await screen.findByText('Прямых ответов друг другу нет.')).toBeVisible()
  })

  it('exposes lens switcher inside IdeaHistoryView and allows resetting a 404 topic filter in RelationshipAtlasView', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/api/corpora/c1/ideas/debate-evidence')) {
          const isCultural = url.includes('lens=cultural')
          return new Response(
            JSON.stringify({
              ...makeIdeaDetail(1, 'provisional'),
              live_claims: {
                corpus_id: 'c1',
                view_type: 'idea',
                subject_id: 'debate-evidence',
                lens: isCultural ? 'cultural' : null,
                available_lenses: ['intellectual'],
                all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
                participants: pairsResponse.participants,
                items: isCultural
                  ? []
                  : [
                      {
                        placement_id: 'pl-idea-1',
                        interpretation_key: 'idea-claim-1',
                        view_type: 'idea',
                        subject_id: 'debate-evidence',
                        lens: 'intellectual',
                        live_status: 'current',
                        invalidation_reason: null,
                        invalidated_by_event_id: null,
                        updated_at: '2025-01-03T00:00:00Z',
                        shared_placements: [],
                        revision: {
                          id: 'idea-rev-1',
                          corpus_id: 'c1',
                          snapshot_id: 'snap-s1-1111',
                          interpretation_key: 'idea-claim-1',
                          version: 1,
                          predecessor_id: null,
                          evidence_set_id: 'ev1',
                          comparison_id: null,
                          lens: 'intellectual',
                          subject_type: 'idea',
                          subject_id: 'debate-evidence',
                          claim: 'Интеллектуальный вывод по идее виден после сброса линзы.',
                          scope_statement: 'Снимок S1.',
                          alternative_explanation: '',
                          next_question: '',
                          status: 'accepted',
                          producer_kind: 'human',
                          reviewer: 'operator',
                          consumed_dependencies: [],
                          content_hash: 'hi1',
                          created_at: '2025-01-03T00:00:00Z',
                        },
                        evidence_set: null,
                        comparison: null,
                        challenges: [],
                        revision_history: [],
                      },
                    ],
              },
            }),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora/c1/threads')) {
          return new Response(
            JSON.stringify([
              {
                id: 'th-v1',
                corpus_id: 'c1',
                snapshot_id: 'snap-s1-1111',
                thread_key: 'debate-evidence',
                version: 1,
                title: 'Стандарты доказательств',
                topic_summary: '',
                debate_category: 'evidence_standard',
                status: 'active',
                turn_count: 3,
                episode_count: 2,
                branch_count: 2,
                link_count: 1,
                provisional_link_count: 1,
                max_gap_hours: 1080.8,
                has_long_gap: true,
                content_hash: 'ch1',
                created_at: '2025-01-01T10:00:00Z',
              },
            ]),
            { status: 200 },
          )
        }
        if (url.includes('/api/corpora/c1/relationships/p-anna/p-boris')) {
          if (url.includes('topic_thread_key=missing-topic')) {
            return new Response(JSON.stringify({ detail: 'ContinuingThread missing-topic not found' }), {
              status: 404,
            })
          }
          return new Response(JSON.stringify(makePairAtlas()), { status: 200 })
        }
        if (url.includes('/api/corpora/c1/relationships')) {
          return new Response(JSON.stringify(pairsResponse), { status: 200 })
        }
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        if (url.includes('/api/workspace')) return new Response(JSON.stringify(workspacePayload), { status: 200 })
        return new Response(JSON.stringify({}), { status: 200 })
      }),
    )

    // 1. IdeaHistoryView with empty lens shows notice and lens switcher clears it cleanly
    window.history.replaceState({}, '', '/?view=ideas&corpus=c1&idea=debate-evidence&lens=cultural')
    renderApp()
    expect(await screen.findByText('В линзе «Культурная» выводов о ветке пока нет')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Все линзы' }))
    expect(
      await screen.findByText('Интеллектуальный вывод по идее виден после сброса линзы.'),
    ).toBeVisible()

    // 2. RelationshipAtlasView with 404 topic filter offers recovery button
    act(() => {
      window.history.replaceState(
        {},
        '',
        '/?view=relationships&corpus=c1&pair=p-anna:p-boris&topic=missing-topic',
      )
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    const resetBtn = await screen.findByRole('button', { name: 'Сбросить фильтр темы' })
    fireEvent.click(resetBtn)
    expect(await screen.findByRole('heading', { level: 1, name: 'Анна и Борис' })).toBeVisible()
  })
})
