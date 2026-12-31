import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import type {
  LiveClaimItem,
  LiveClaimsResponse,
  SavedInvestigationRead,
  ScopedSource,
} from '../api/types'

const corpus1 = {
  id: 'c1',
  name: 'Архив команды',
  language: 'ru',
  source_type: 'telegram',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2025-01-01T00:00:00Z',
}

const corpus2 = {
  id: 'c2',
  name: 'Второй архив',
  language: 'ru',
  source_type: 'telegram',
  privacy_policy: 'LOCAL_ONLY',
  is_validated_language: true,
  created_at: '2025-01-02T00:00:00Z',
}

const workspace1 = {
  corpus: corpus1,
  messages: [
    {
      id: 'm1',
      external_id: '1',
      sender_id: 'p-anna',
      sender_name: 'Анна',
      sender_initials: 'А',
      sent_at: '2025-01-01T09:00:00Z',
      text: '📗 Редкая цитата. Ёлка помогает проверить границы.',
      reply_count: 0,
      selected: true,
    },
  ],
  selected_message_id: 'm1',
  microscope: {
    message: {
      id: 'm1',
      external_id: '1',
      sender_id: 'p-anna',
      sender_name: 'Анна',
      sender_initials: 'А',
      sent_at: '2025-01-01T09:00:00Z',
      text: '📗 Редкая цитата. Ёлка помогает проверить границы.',
      reply_count: 0,
      selected: true,
    },
    snapshot_id: 'snap-s1111111',
    revision_id: 'rev-s1-m1',
    text_hash: 'a'.repeat(64),
    sections: [],
    evidence_chain: [],
    supporting_cases: [],
    counterexamples: [],
  },
  run: null,
  overview: {
    message_count: 20,
    participant_count: 2,
    validated_language: true,
    epistemic_levels: ['L0'],
    snapshot_id: 'snap-s1111111',
    snapshot_manifest_hash: 'manifest111111111111',
  },
}

const observatory = {
  artifact_id: 'art-1',
  content_hash: 'a'.repeat(64),
  run_id: 'run-1',
  schema: 'hetaira.observatory-overview.v1',
  analysis_version: 'observatory-overview@1.4.2',
  corpus: { id: 'c1', name: 'Архив команды', language: 'ru', privacy_policy: 'LOCAL_ONLY' },
  snapshot: {
    id: 'snap-s1111111',
    manifest_hash: 'manifest111111111111',
    message_count: 20,
    created_at: '2025-01-01T00:00:00Z',
  },
  dimensions: {
    source: { sessions_8h: 1, participants: 2, unresolved_sender_messages: 0 },
    temporal: {
      monthly_activity: [{ month: '2025-01', messages: 20 }],
      busiest_month: { month: '2025-01', messages: 20 },
      change_points: [],
      change_method: 'test',
      partial_month_warning: false,
      descriptive_only: true,
      inference_status: 'unavailable',
      inference_reason: 'test',
      hypothesis_family: {
        id: 'f0',
        family_key: 'k',
        test_universe: [],
        correction: {
          method: 'none',
          rationale: 'test',
          discovery_flag_policy: 'disabled',
          promotion_flag_policy: 'disabled',
        },
      },
    },
    participation: {
      normalized_entropy: 1,
      gini: 0,
      top_1_share: 0.5,
      top_10_share: 1,
      top_participants: [],
      interpretation_guardrail: 'Не влияние.',
    },
    reply_structure: {
      resolved_reply_relations: 0,
      target_resolution_rate: 0,
      median_response_minutes: 0,
      p90_response_minutes: 0,
    },
    network: {
      participants: 2,
      directed_dyads: 0,
      interaction_communities: [],
      top_nodes: [],
      interpretation_guardrail: 'Не власть.',
    },
    roles: { participant_profiles: [] },
    lexical_evolution: { method: 'test', themes: [], guardrail: 'Навигация.' },
    semantic_themes: {
      method: 'test',
      status: 'provisional_semantic_navigation',
      unit: 'episode_window',
      structural_episode_count: 1,
      window_message_limit: 40,
      episode_count: 1,
      cluster_count: 0,
      silhouette: null,
      separation_quality: 'low',
      quality_note: '',
      explained_variance: 0,
      descriptive_only: true,
      term_inference_status: 'unavailable',
      change_inference_status: 'unavailable',
      term_hypothesis_family: {
        id: 'f1',
        family_key: 'k1',
        test_universe: [],
        correction: {
          method: 'none',
          rationale: 'test',
          discovery_flag_policy: 'disabled',
          promotion_flag_policy: 'disabled',
        },
      },
      change_hypothesis_family: {
        id: 'f2',
        family_key: 'k2',
        test_universe: [],
        correction: {
          method: 'none',
          rationale: 'test',
          discovery_flag_policy: 'disabled',
          promotion_flag_policy: 'disabled',
        },
      },
      themes: [],
      change_events: [],
      guardrail: '',
    },
    health_primitives: {
      participation_balance: 1,
      reply_target_resolution: 0,
      dyadic_reciprocity: 0,
      median_response_minutes: 0,
      missing_dimensions: [],
    },
    data_quality: {},
  },
  findings: [],
  measurement_result_ids: {},
  epistemic_status: 'descriptive_provisional',
  generated_at: '2025-01-01T00:00:00Z',
}

function makeLiveClaim(overrides: Partial<LiveClaimItem> = {}): LiveClaimItem {
  return {
    placement_id: 'pl-group-1',
    interpretation_key: 'resp-shift-1',
    view_type: 'group',
    subject_id: null,
    lens: 'social',
    live_status: 'current',
    invalidation_reason: null,
    invalidated_by_event_id: null,
    updated_at: '2025-01-01T10:00:00Z',
    shared_placements: [
      {
        placement_id: 'pl-group-1',
        view_type: 'group',
        subject_id: null,
        lens: 'social',
        live_status: 'current',
      },
      {
        placement_id: 'pl-anna-1',
        view_type: 'participant',
        subject_id: 'p-anna',
        lens: 'social',
        live_status: 'current',
      },
    ],
    revision: {
      id: 'rev-interp-v1',
      corpus_id: 'c1',
      snapshot_id: 'snap-s1111111',
      interpretation_key: 'resp-shift-1',
      version: 1,
      predecessor_id: null,
      evidence_set_id: 'ev-1',
      comparison_id: 'cmp-1',
      lens: 'social',
      subject_type: 'group',
      subject_id: null,
      claim: 'Общая доля ответов упала из-за сдвига состава, а внутри контекстов выросла.',
      scope_statement: '200 вопросов снимка S1 в двух контекстах.',
      alternative_explanation: 'Спорные реплики могли ослабить сдвиг.',
      next_question: 'Что изменило долю открытых реплик?',
      status: 'accepted',
      producer_kind: 'human',
      reviewer: 'operator',
      consumed_dependencies: [],
      content_hash: 'c'.repeat(64),
      created_at: '2025-01-01T10:00:00Z',
    },
    evidence_set: {
      id: 'ev-1',
      corpus_id: 'c1',
      snapshot_id: 'snap-s1111111',
      snapshot_manifest_hash: 'manifest111111111111',
      title: 'Ключевые реплики',
      selection_provenance: {},
      items: [
        {
          role: 'support',
          message_id: 'm1',
          revision_id: 'rev-s1-m1',
          external_id: '1',
          conversation_id: 'conv-1',
          sender_id: 'p-anna',
          sender_name: 'Анна',
          sent_at: '2025-01-01T09:00:00Z',
          start_codepoint: 17,
          end_codepoint: 21,
          start_utf16: 18,
          end_utf16: 22,
          exact_text: 'Ёлка',
          exact_text_hash: 'b'.repeat(64),
          note: 'Прямой пример ответа',
        },
        {
          role: 'exception',
          message_id: 'm2',
          revision_id: 'rev-s1-m2',
          external_id: '2',
          conversation_id: 'conv-1',
          sender_id: 'p-boris',
          sender_name: 'Борис',
          sent_at: '2025-01-01T09:05:00Z',
          start_codepoint: null,
          end_codepoint: null,
          start_utf16: null,
          end_utf16: null,
          exact_text: 'Исключение: в этом контексте вывод требует оговорки.',
          exact_text_hash: 'e'.repeat(64),
          note: 'Осложняющий пример',
        },
      ],
      consumed_dependencies: [],
      content_hash: 'd'.repeat(64),
      created_at: '2025-01-01T10:00:00Z',
    },
    comparison: {
      id: 'cmp-1',
      corpus_id: 'c1',
      snapshot_id: 'snap-s1111111',
      evidence_set_id: 'ev-1',
      question: 'Ухудшилась ли отзывчивость или изменился состав?',
      comparison_kind: 'period_rates',
      unit: 'question',
      slices: {
        before_label: 'Ранний период',
        after_label: 'Поздний период',
        before_strata: [],
        after_strata: [],
      },
      computed_result: {
        status: 'available',
        reason: null,
        pooled_before: '37/50',
        pooled_after: '9/25',
        total_change: '-19/50',
        pooled_before_pp: 74.0,
        pooled_after_pp: 36.0,
        total_change_pp: -38.0,
        missingness_bounds: {
          before_lower: '2/5',
          before_upper: '4/5',
          after_lower: '3/5',
          after_upper: '7/10',
          before_lower_pp: 40.0,
          before_upper_pp: 80.0,
          after_lower_pp: 60.0,
          after_upper_pp: 70.0,
          diff_lower: '-1/5',
          diff_upper: '3/10',
          diff_lower_pp: -20.0,
          diff_upper_pp: 30.0,
          crosses_zero: true,
          direction_ambiguous: true,
          decisive_unresolved_count: 5,
          decisive_strata: [],
        },
        kitagawa_decomposition: {
          status: 'available',
          reason: null,
          common_strata: [],
          dropped_before_strata: [],
          dropped_after_strata: [],
          within_context_change: '1/10',
          composition_change: '-12/25',
          total_common_change: '-19/50',
          within_context_change_pp: 10.0,
          composition_change_pp: -48.0,
          total_common_change_pp: -38.0,
          direction_reversal: true,
        },
      },
      limitations: [
        'Обнаружен сдвиг состава (парадокс Симпсона).',
      ],
      consumed_dependencies: [],
      content_hash: 'f'.repeat(64),
      created_at: '2025-01-01T10:00:00Z',
    },
    challenges: [],
    revision_history: [
      {
        id: 'rev-interp-v1',
        version: 1,
        status: 'accepted',
        claim: 'Общая доля ответов упала из-за сдвига состава, а внутри контекстов выросла.',
        reviewer: 'operator',
        created_at: '2025-01-01T10:00:00Z',
      },
    ],
    ...overrides,
  }
}

const scopedSourceForM1: ScopedSource = {
  corpus_id: 'c1',
  snapshot_id: 'snap-s1111111',
  snapshot_manifest_hash: 'manifest111111111111',
  is_latest_snapshot: true,
  latest_snapshot_id: 'snap-s1111111',
  newer_revision_exists: false,
  conversation_id: 'conv-1',
  conversation_title: 'Основной чат',
  conversation_platform: 'telegram',
  anchor: {
    message_id: 'm1',
    external_id: '1',
    revision_id: 'rev-s1-m1',
    revision_number: 1,
    revision_kind: 'original',
    conversation_id: 'conv-1',
    sender_id: 'p-anna',
    sender_name: 'Анна',
    sender_initials: 'А',
    sender_identity_status: 'resolved',
    sent_at: '2025-01-01T09:00:00Z',
    text: '📗 Редкая цитата. Ёлка помогает проверить границы.',
    text_hash: 'a'.repeat(64),
    reply_to_external_id: null,
  },
  selected_span: {
    start_codepoint: 17,
    end_codepoint: 21,
    start_utf16: 18,
    end_utf16: 22,
    exact_text: 'Ёлка',
    exact_text_hash: 'b'.repeat(64),
    hash_algorithm: 'sha256-utf8-stored-revision-v1',
    verified: true,
  },
  reply_target_status: 'not_applicable',
  reply_target_external_id: null,
  reply_target: null,
  neighbors_before: [],
  neighbors_after: [],
  provenance: {
    fidelity_level: 'stored_normalized_revision',
    normalization_applied: 'NFC + LF line endings',
    raw_export_verified: false,
    edited_at: null,
    source_artifact_id: 'art-src-1',
    source_artifact_name: 'chat.json',
    source_artifact_sha256: '1'.repeat(64),
    source_artifact_media_type: 'application/json',
  },
  proposed_links: [],
}

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  window.history.replaceState({}, '', '/')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.history.replaceState({}, '', '/')
})

describe('Slice 4: Shared findings, Kitagawa & missingness bounds, People portraits & Saved investigations', () => {
  it('renders shared claim with Kitagawa reversal and missingness bounds in Group view and cross-links to People view', async () => {
    const groupClaim = makeLiveClaim({ placement_id: 'pl-group-1', view_type: 'group' })
    const peopleClaim = makeLiveClaim({
      placement_id: 'pl-anna-1',
      view_type: 'participant',
      subject_id: 'p-anna',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/live-claims')) {
          const parsed = new URL(url, 'http://localhost')
          const viewType = parsed.searchParams.get('view_type')
          const lens = parsed.searchParams.get('lens')
          const baseResp: LiveClaimsResponse = {
            corpus_id: 'c1',
            view_type: viewType,
            subject_id: parsed.searchParams.get('subject_id'),
            lens: (lens as LiveClaimsResponse['lens']) || null,
            available_lenses: ['social'],
            all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
            participants: [
              { id: 'p-anna', display_name: 'Анна', initials: 'А' },
              { id: 'p-boris', display_name: 'Борис', initials: 'Б' },
            ],
            items:
              lens && lens !== 'social'
                ? []
                : viewType === 'participant'
                  ? [peopleClaim]
                  : [groupClaim],
          }
          return new Response(JSON.stringify(baseResp), { status: 200 })
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatory), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    renderApp()

    // Group view renders shared claim, Kitagawa decomposition, missingness bounds, and both evidence columns
    expect(
      await screen.findByText(/Общая доля ответов упала из-за сдвига состава/),
    ).toBeVisible()
    const comparison = screen.getByLabelText('Количественное сравнение и разложение')
    expect(comparison).toHaveTextContent(/внутри одинаковых групп\?.*Да, выросла\+10,0\sп\.п\./)
    expect(comparison).toHaveTextContent(/сменился состав\?.*Да, состав перевесил−48,0\sп\.п\./)
    expect(comparison).toHaveTextContent(/от −20,0 до \+30,0\sп\.п\./)
    expect(comparison).toHaveTextContent('Направление не доказано')
    expect(screen.getByText('Опирается на 1 реплику')).toBeVisible()
    expect(screen.getByText('Осложняет вывод: 1')).toBeVisible()

    // Clicking shared placement pill jumps directly to People view for Анна with the same shared claim!
    fireEvent.click(screen.getByRole('button', { name: 'Участник: Анна' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Анна' })).toBeVisible()
    expect(
      await screen.findByText(/Общая доля ответов упала из-за сдвига состава/),
    ).toBeVisible()
    expect(window.location.search).toContain('view=people')
    expect(window.location.search).toContain('subject=p-anna')
  })

  it('retains selected participant when switching lenses and shows scoped unavailable state for empty lenses', async () => {
    const peopleClaim = makeLiveClaim({
      placement_id: 'pl-anna-1',
      view_type: 'participant',
      subject_id: 'p-anna',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/live-claims')) {
          const parsed = new URL(url, 'http://localhost')
          const lens = parsed.searchParams.get('lens')
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              view_type: 'participant',
              subject_id: parsed.searchParams.get('subject_id'),
              lens: lens || null,
              available_lenses: ['social'],
              all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
              participants: [{ id: 'p-anna', display_name: 'Анна', initials: 'А' }],
              items: !lens || lens === 'social' ? [peopleClaim] : [],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatory), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=people&subject=p-anna&lens=social')
    renderApp()
    expect(await screen.findByRole('heading', { level: 1, name: 'Анна' })).toBeVisible()
    expect(screen.getByText(/Общая доля ответов упала/)).toBeVisible()

    // Switch to Культурная lens -> Анна stays selected, honest scoped unavailable message appears!
    fireEvent.click(screen.getByRole('button', { name: 'Культурная' }))
    expect(
      await screen.findByText('В линзе «Культурная» выводов об участнике пока нет'),
    ).toBeVisible()
    expect(screen.getByRole('heading', { level: 1, name: 'Анна' })).toBeVisible()
  })

  it('opens exact source anchor in SourceContextReader and returns via Browser Back', async () => {
    const requestedSources: string[] = []
    const peopleClaim = makeLiveClaim({
      placement_id: 'pl-anna-1',
      view_type: 'participant',
      subject_id: 'p-anna',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/source')) {
          requestedSources.push(url)
          return new Response(JSON.stringify(scopedSourceForM1), { status: 200 })
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspace1.microscope), { status: 200 })
        }
        if (url.includes('/live-claims')) {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              view_type: 'participant',
              subject_id: 'p-anna',
              lens: 'social',
              available_lenses: ['social'],
              all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
              participants: [{ id: 'p-anna', display_name: 'Анна', initials: 'А' }],
              items: [peopleClaim],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatory), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    const peopleHref = '/?view=people&subject=p-anna&lens=social'
    window.history.replaceState({}, '', peopleHref)
    renderApp()

    const openBtns = await screen.findAllByRole('button', { name: 'Открыть источник' })
    fireEvent.click(openBtns[0])

    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    await waitFor(() => expect(requestedSources.length).toBeGreaterThan(0))
    expect(requestedSources[0]).toContain('/snapshots/snap-s1111111/messages/m1/source')
    expect(requestedSources[0]).toContain('revision_id=rev-s1-m1')
    expect(requestedSources[0]).toContain('start_codepoint=17')
    expect(requestedSources[0]).toContain('end_codepoint=21')
    expect(window.location.search).not.toContain('view=people')

    // Browser Back restores People view cleanly!
    act(() => {
      window.history.replaceState({}, '', peopleHref)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByRole('heading', { level: 1, name: 'Анна' })).toBeVisible()
  })

  it('challenges and supersedes a shared claim, updating BOTH Group and People live views', async () => {
    let currentClaim = makeLiveClaim({ placement_id: 'pl-group-1', view_type: 'group' })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/challenges') && init?.method === 'POST') {
          const body = JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>
          currentClaim = {
            ...currentClaim,
            revision: {
              ...currentClaim.revision,
              id: 'rev-interp-v2',
              version: 2,
              predecessor_id: 'rev-interp-v1',
              claim: String(body.updated_claim),
              scope_statement: String(body.updated_scope_statement),
              status: 'narrowed',
            },
          }
          return new Response(
            JSON.stringify({
              id: 'ch-1',
              corpus_id: 'c1',
              interpretation_revision_id: 'rev-interp-v1',
              outcome: body.outcome,
              contrary_evidence_set_id: null,
              rationale: body.rationale,
              next_question: '',
              reviewer: 'operator',
              resulting_revision_id: 'rev-interp-v2',
              content_hash: '9'.repeat(64),
              created_at: '2025-01-01T11:00:00Z',
            }),
            { status: 201 },
          )
        }
        if (url.includes('/live-claims')) {
          const parsed = new URL(url, 'http://localhost')
          const viewType = parsed.searchParams.get('view_type')
          const item =
            viewType === 'participant'
              ? { ...currentClaim, placement_id: 'pl-anna-1', view_type: 'participant', subject_id: 'p-anna' }
              : currentClaim
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              view_type: viewType,
              subject_id: parsed.searchParams.get('subject_id'),
              lens: null,
              available_lenses: ['social'],
              all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
              participants: [{ id: 'p-anna', display_name: 'Анна', initials: 'А' }],
              items: [item],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatory), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    renderApp()
    expect(await screen.findByText(/Общая доля ответов упала из-за сдвига состава/)).toBeVisible()

    // Open challenge form and submit atomic narrowing revision v2
    fireEvent.click(screen.getByRole('button', { name: 'Оспорить' }))
    fireEvent.change(screen.getByPlaceholderText(/Какие реплики или ограничения/), {
      target: { value: 'Оговорка Бориса сужает область до адресных вопросов.' },
    })
    fireEvent.change(screen.getByLabelText('Новая формулировка вывода'), {
      target: { value: 'Сужено v2: рост отзывчивости подтверждён в адресных вопросах.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Записать оспаривание' }))

    // Group view updates to v2 immediately!
    expect(
      await screen.findByText('Сужено v2: рост отзывчивости подтверждён в адресных вопросах.', {
        selector: 'p',
      }),
    ).toBeVisible()

    // Navigating to People view also shows v2!
    fireEvent.click(screen.getByRole('button', { name: 'Участник: Анна' }))
    expect(
      await screen.findByText('Сужено v2: рост отзывчивости подтверждён в адресных вопросах.', {
        selector: 'p',
      }),
    ).toBeVisible()
  })

  it('saves an investigation pinned at S1 v1 and replays it unchanged alongside newer-snapshot and live-update badges', async () => {
    const v1Claim = makeLiveClaim()
    const savedInv: SavedInvestigationRead = {
      id: 'inv-pinned-1',
      corpus_id: 'c1',
      title: 'Историческое исследование S1',
      question: 'Почему упала доля ответов?',
      scope: { lens: 'social' },
      notes: 'Зафиксировано до импорта S2.',
      pinned_snapshot_id: 'snap-s1111111',
      pinned_snapshot_manifest_hash: 'manifest111111111111',
      latest_snapshot_id: 'snap-s2222222',
      newer_snapshot_available: true,
      live_claim_status_changed: true,
      pinned_revisions: [
        {
          revision: v1Claim.revision,
          evidence_set: v1Claim.evidence_set,
          comparison: v1Claim.comparison,
          challenges: [],
          revision_history: v1Claim.revision_history,
          live_state: {
            latest_revision_id: 'rev-interp-v2',
            latest_version: 2,
            superseded_in_live: true,
            pending_review_in_live: true,
            live_statuses: ['pending_review'],
            live_invalidation_reasons: ['Обновлена карта псевдонимов Анны'],
          },
        },
      ],
      pinned_evidence_sets: v1Claim.evidence_set ? [v1Claim.evidence_set] : [],
      pinned_comparisons: v1Claim.comparison ? [v1Claim.comparison] : [],
      content_hash: '8'.repeat(64),
      created_at: '2025-01-01T10:30:00Z',
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/saved-investigations') && init?.method === 'POST') {
          return new Response(JSON.stringify(savedInv), { status: 201 })
        }
        if (url.includes('/saved-investigations/inv-pinned-1')) {
          return new Response(JSON.stringify(savedInv), { status: 200 })
        }
        if (url.includes('/saved-investigations')) {
          return new Response(JSON.stringify([savedInv]), { status: 200 })
        }
        if (url.includes('/live-claims')) {
          return new Response(
            JSON.stringify({
              corpus_id: 'c1',
              view_type: 'group',
              subject_id: null,
              lens: null,
              available_lenses: ['social'],
              all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
              participants: [{ id: 'p-anna', display_name: 'Анна', initials: 'А' }],
              items: [v1Claim],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatory), { status: 200 })
        if (url.includes('/api/corpora')) return new Response(JSON.stringify([corpus1]), { status: 200 })
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    renderApp()
    expect(
      await screen.findByText(/Общая доля ответов упала из-за сдвига состава/),
    ).toBeVisible()

    // Save investigation from the live card
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить исследование' }))
    fireEvent.click(screen.getByRole('button', { name: 'Закрепить исследование' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Открыть сохранённое исследование' }))

    // Saved view replays pinned v1 at S1 while flagging newer S2 snapshot & live revision/invalidation!
    expect(await screen.findByRole('heading', { name: 'Историческое исследование S1' })).toBeVisible()
    expect(screen.getByText(/Доступен более новый снимок архива/)).toBeVisible()
    expect(screen.getByText(/Живой вывод изменился после сохранения/)).toBeVisible()
    expect(screen.getByText(/Сейчас действует версия 2, здесь закреплена версия 1/)).toBeVisible()
    expect(screen.getByText(/Обновлена карта псевдонимов Анны/)).toBeVisible()
    // Pinned view is strictly read-only (no live mutation buttons)
    expect(screen.queryByRole('button', { name: 'Новая версия' })).not.toBeInTheDocument()
  })

  it('displays pending_review invalidation banner across Group and People views and clears view params on corpus switch', async () => {
    const staleClaim = makeLiveClaim({
      live_status: 'pending_review',
      invalidation_reason: 'Изменена привязка псевдонима Анны (итоговые счётчики не менялись).',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/live-claims')) {
          const isCorpus2 = url.includes('/corpora/c2/')
          return new Response(
            JSON.stringify({
              corpus_id: isCorpus2 ? 'c2' : 'c1',
              view_type: 'group',
              subject_id: null,
              lens: null,
              available_lenses: isCorpus2 ? [] : ['social'],
              all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
              participants: isCorpus2 ? [] : [{ id: 'p-anna', display_name: 'Анна', initials: 'А' }],
              items: isCorpus2 ? [] : [staleClaim],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/observatory')) return new Response(JSON.stringify(observatory), { status: 200 })
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1, corpus2]), { status: 200 })
        }
        if (url.includes('corpus_id=c2')) {
          return new Response(JSON.stringify({ ...workspace1, corpus: corpus2 }), { status: 200 })
        }
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    window.history.replaceState({}, '', '/?view=people&subject=p-anna&lens=social')
    renderApp()

    expect(await screen.findByText(/Требует пересмотра: изменилась зависимость/)).toBeVisible()
    expect(screen.getByText(/Изменена привязка псевдонима Анны/)).toBeVisible()

    // Switching corpus clears subject/lens query params and pins view to corpus c2!
    const selector = screen.getByLabelText('Корпус')
    fireEvent.change(selector, { target: { value: 'c2' } })
    await waitFor(() => expect(window.location.search).not.toContain('subject=p-anna'))
    expect(window.location.search).not.toContain('lens=social')
    expect(window.location.search).toContain('corpus=c2')
  })

  it('returns to Group view when pressing Back from SourceContextReader to "/" and prevents cross-corpus 404s on Back/tab switch', async () => {
    const requestedLiveClaimUrls: string[] = []
    const groupClaim = makeLiveClaim({ placement_id: 'pl-group-1', view_type: 'group' })
    const peopleClaim = makeLiveClaim({
      placement_id: 'pl-anna-1',
      view_type: 'participant',
      subject_id: 'p-anna',
    })

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/live-claims')) {
          requestedLiveClaimUrls.push(url)
          const isCorpus2 = url.includes('/corpora/c2/')
          const parsed = new URL(url, 'http://localhost')
          const viewType = parsed.searchParams.get('view_type')
          const subjectId = parsed.searchParams.get('subject_id')
          if (isCorpus2 && subjectId === 'p-anna') {
            return new Response('Participant not found', { status: 404 })
          }
          return new Response(
            JSON.stringify({
              corpus_id: isCorpus2 ? 'c2' : 'c1',
              view_type: viewType,
              subject_id: subjectId,
              lens: null,
              available_lenses: isCorpus2 ? [] : ['social'],
              all_lenses: [
                'intellectual',
                'social',
                'relational',
                'cultural',
                'personal',
                'historical',
              ],
              participants: isCorpus2
                ? [{ id: 'p-c2', display_name: 'Участник C2', initials: 'У' }]
                : [{ id: 'p-anna', display_name: 'Анна', initials: 'А' }],
              items: isCorpus2 ? [] : viewType === 'participant' ? [peopleClaim] : [groupClaim],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/source')) {
          return new Response(JSON.stringify(scopedSourceForM1), { status: 200 })
        }
        if (url.includes('/microscope')) {
          return new Response(JSON.stringify(workspace1.microscope), { status: 200 })
        }
        if (url.includes('/observatory')) {
          return new Response(JSON.stringify(observatory), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1, corpus2]), { status: 200 })
        }
        if (url.includes('corpus_id=c2')) {
          return new Response(JSON.stringify({ ...workspace1, corpus: corpus2 }), { status: 200 })
        }
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    // 1. Start at root '/', click "Открыть в источнике" in Group view, then press Back to '/'.
    renderApp()
    expect(
      await screen.findByText(/Общая доля ответов упала из-за сдвига состава/),
    ).toBeVisible()
    fireEvent.click(screen.getAllByRole('button', { name: 'Открыть источник' })[0])
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()

    act(() => {
      window.history.replaceState({}, '', '/')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByLabelText('Живые выводы группы')).toBeVisible()

    // 2. Navigate to Участники on c1, switch to c2, then press Back to c1 Участники URL -> NO c2+p-anna 404!
    fireEvent.click(screen.getByRole('button', { name: 'Участник: Анна' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Анна' })).toBeVisible()
    const c1PeopleUrl = window.location.search
    expect(c1PeopleUrl).toContain('corpus=c1')

    fireEvent.change(screen.getByLabelText('Корпус'), { target: { value: 'c2' } })
    expect(await screen.findByRole('heading', { level: 1, name: 'Участник C2' })).toBeVisible()
    expect(
      requestedLiveClaimUrls.some((u) => u.includes('/corpora/c2/') && u.includes('p-anna')),
    ).toBe(false)

    // Back to c1 People URL restores c1 & Анна cleanly!
    act(() => {
      window.history.replaceState({}, '', `/${c1PeopleUrl}`)
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByRole('heading', { level: 1, name: 'Анна' })).toBeVisible()

    // Switching to an unrelated sidebar tab ('Корпусы') strips investigation view params!
    fireEvent.click(screen.getByRole('button', { name: 'Корпусы' }))
    expect(window.location.search).not.toContain('view=people')
    expect(window.location.search).not.toContain('subject=p-anna')

    // Opening a source deep link and clicking Sidebar 'Корпусы' MUST preserve 'corpus=' in URL!
    act(() => {
      window.history.replaceState(
        {},
        '',
        '/?corpus=c1&snapshot=snap-s1111111&message=m1&revision=rev-s1-m1',
      )
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByLabelText('Точный источник и контекст')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Корпусы' }))
    expect(window.location.search).toContain('corpus=c1')
    expect(window.location.search).toContain('snapshot=snap-s1111111')
  })

  it('prevents cross-corpus saved-investigation 404 after Back/Forward corpus transition and preserves alternative_explanation on direct supersede', async () => {
    const requestedSavedUrls: string[] = []
    const supersedePayloads: Array<Record<string, unknown>> = []
    const groupClaim = makeLiveClaim({ placement_id: 'pl-group-1', view_type: 'group' })
    const invC1: SavedInvestigationRead = {
      id: 'inv-c1',
      corpus_id: 'c1',
      title: 'Исследование C1',
      question: 'Вопрос C1',
      scope: {},
      notes: '',
      pinned_snapshot_id: 'snap-s1111111',
      pinned_snapshot_manifest_hash: 'manifest111111111111',
      latest_snapshot_id: 'snap-s1111111',
      newer_snapshot_available: false,
      live_claim_status_changed: false,
      pinned_revisions: [],
      pinned_evidence_sets: [],
      pinned_comparisons: [],
      content_hash: '7'.repeat(64),
      created_at: '2025-01-01T10:00:00Z',
    }
    const invC2: SavedInvestigationRead = {
      ...invC1,
      id: 'inv-c2',
      corpus_id: 'c2',
      title: 'Исследование C2',
    }

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/supersede') && init?.method === 'POST') {
          supersedePayloads.push(JSON.parse(String(init.body ?? '{}')))
          return new Response(JSON.stringify({ revision: { ...groupClaim.revision, version: 2 } }), {
            status: 201,
          })
        }
        if (url.includes('/saved-investigations')) {
          requestedSavedUrls.push(url)
          const isC2 = url.includes('/corpora/c2/')
          if (isC2 && url.includes('/inv-c1')) {
            return new Response('Not found', { status: 404 })
          }
          if (url.endsWith('/inv-c1')) return new Response(JSON.stringify(invC1), { status: 200 })
          if (url.endsWith('/inv-c2')) return new Response(JSON.stringify(invC2), { status: 200 })
          return new Response(JSON.stringify(isC2 ? [invC2] : [invC1]), { status: 200 })
        }
        if (url.includes('/live-claims')) {
          const isC2 = url.includes('/corpora/c2/')
          return new Response(
            JSON.stringify({
              corpus_id: isC2 ? 'c2' : 'c1',
              view_type: 'group',
              subject_id: null,
              lens: null,
              available_lenses: isC2 ? [] : ['social'],
              all_lenses: [
                'intellectual',
                'social',
                'relational',
                'cultural',
                'personal',
                'historical',
              ],
              participants: [],
              items: isC2 ? [] : [groupClaim],
            }),
            { status: 200 },
          )
        }
        if (url.includes('/observatory')) {
          return new Response(JSON.stringify(observatory), { status: 200 })
        }
        if (url.includes('/api/corpora')) {
          return new Response(JSON.stringify([corpus1, corpus2]), { status: 200 })
        }
        if (url.includes('corpus_id=c2')) {
          return new Response(JSON.stringify({ ...workspace1, corpus: corpus2 }), { status: 200 })
        }
        return new Response(JSON.stringify(workspace1), { status: 200 })
      }),
    )

    // 1. Direct supersede preserves alternative_explanation and next_question!
    renderApp()
    expect(
      await screen.findByText(/Общая доля ответов упала из-за сдвига состава/),
    ).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Новая версия' }))
    fireEvent.click(screen.getByRole('button', { name: 'Принять новую версию' }))
    await waitFor(() => expect(supersedePayloads.length).toBe(1))
    expect(supersedePayloads[0]?.alternative_explanation).toBe(
      'Спорные реплики могли ослабить сдвиг.',
    )
    expect(supersedePayloads[0]?.next_question).toBe('Что изменило долю открытых реплик?')

    // 2. Back to c1 Исследования (inv-c1) -> Forward to c2 Обзор -> click Исследования -> NO /c2/.../inv-c1 404!
    act(() => {
      window.history.replaceState({}, '', '/?view=investigations&corpus=c1&investigation=inv-c1')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    expect(await screen.findByRole('heading', { name: 'Исследование C1' })).toBeVisible()

    act(() => {
      window.history.replaceState({}, '', '/?view=group&corpus=c2')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Исследования' }))
    expect(await screen.findByRole('heading', { name: 'Исследование C2' })).toBeVisible()
    expect(
      requestedSavedUrls.some((u) => u.includes('/corpora/c2/') && u.includes('inv-c1')),
    ).toBe(false)
  })
})
