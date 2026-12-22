import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { AnalysisMicroscope } from './AnalysisMicroscope'
import { ArchiveSearchPanel } from './ArchiveSearchPanel'
import { TooltipProvider } from './MetricTip'
import { ThreadSuggestionsPanel } from './ThreadSuggestionsPanel'
import { Topbar } from './Topbar'
import type { ArchiveSearchResponse, Corpus, Microscope, ThreadSuggestionsResponse } from '../api/types'
import { DEFAULT_ARCHIVE_SEARCH_FILTERS } from '../archiveSearchState'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('Redesign audit UI fixes', () => {
  it('AnalysisMicroscope renders attachment pills even when message has text and highlighted annotation spans', () => {
    const microscope: Microscope = {
      message: {
        id: 'm-14',
        external_id: '14',
        sender_id: 'p1',
        sender_name: 'Алексей К.',
        sender_initials: 'АК',
        sent_at: '2024-11-10T10:51:00Z',
        text: 'Принято, сниму оба квантиля на одинаковом объёме данных.',
        reply_count: 1,
        selected: true,
        attachments: [
          {
            media_type: 'image/jpeg',
            label: 'Фото (не включено в экспорт)',
            included: false,
          },
        ],
      },
      revision_id: 'rev-14',
      text_hash: '493a49a2fe9e0000',
      sections: [
        {
          key: 'dialogue_act',
          title: 'Диалоговые акты',
          annotations: [
            {
              id: 'ann-1',
              kind: 'dialogue_act',
              value: { label: 'ASSERT' },
              evidence: [
                {
                  object_type: 'message',
                  object_id: 'm-14',
                  start_codepoint: 0,
                  end_codepoint: 15,
                },
              ],
              status: 'provisional',
              raw_confidence: 0.85,
              calibrated_confidence: null,
            },
          ],
        },
      ],
      evidence_chain: [],
      supporting_cases: [],
      counterexamples: [],
    }

    render(
      <TooltipProvider>
        <AnalysisMicroscope microscope={microscope} />
      </TooltipProvider>,
    )

    expect(screen.getByText('Фото (не включено в экспорт)')).toBeInTheDocument()
    expect(screen.getByText(/Принято, сниму/)).toBeInTheDocument()
  })

  it('ArchiveSearchPanel hides lexical zero-matches banner when switching to empty semantic search mode', () => {
    const zeroLexicalResponse: ArchiveSearchResponse = {
      trace_id: 'trace-1',
      snapshot_id: 'snap-1',
      snapshot_manifest_hash: 'man-1',
      status: 'complete',
      status_message: null,
      effective_mode: 'lexical',
      strategy: 'sqlite-bounded-lexical-v2',
      policy_version: 'archive-search-v2',
      normalization_policy: 'nfc-casefold',
      index_status: 'ready',
      scan_order: 'sent_at_desc',
      snapshot_message_count: 89,
      indexed_revision_count: 89,
      scanned_message_count: 89,
      scan_complete: true,
      candidate_count: 0,
      lexical_candidate_count: 0,
      phrase_candidate_count: 0,
      candidate_set_complete: true,
      truncation_reasons: [],
      warnings: [],
      bounds: {
        lexical_candidate_cap: 5000,
        phrase_candidate_cap: 2000,
        scan_cap: 250000,
      },
      filters: {
        participant_id: null,
        conversation_id: null,
        date_from: null,
        date_to_exclusive: null,
      },
      has_more: false,
      next_cursor: null,
      page_size: 20,
      hits: [],
    }

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <ArchiveSearchPanel
          corpusId="c1"
          snapshotId="snap-1"
          activeWorkspaceSnapshotId="snap-1"
          filtersOpen={false}
          filters={DEFAULT_ARCHIVE_SEARCH_FILTERS}
          onFiltersChange={() => {}}
          onApplyFilters={() => {}}
          onResetFilters={() => {}}
          onSwitchToLatestSnapshot={() => {}}
          response={zeroLexicalResponse}
          hits={[]}
          pageCount={1}
          selectedMessageId=""
          selectedRevisionId=""
          loading={false}
          loadingMore={false}
          error={null}
          expiredRefNotice={null}
          restartRequiredMessage={null}
          onRestartSearch={() => {}}
          onLoadMore={() => {}}
          onSelectHit={() => {}}
          onCloseSearch={() => {}}
        />
      </QueryClientProvider>,
    )

    // Initially in lexical mode, zero-matches banner is visible
    expect(screen.getByText(/Совпадений не найдено в полном просмотре снимка/i)).toBeInTheDocument()

    // Switch to Semantic mode: lexical zero-matches banner disappears, idle hint appears
    fireEvent.click(screen.getByRole('button', { name: /Семантический \(локальный\)/i }))
    expect(
      screen.queryByText(/Совпадений не найдено в полном просмотре снимка/i),
    ).not.toBeInTheDocument()
    expect(
      screen.getByText(/Введите запрос выше и нажмите «Искать по смыслу»/i),
    ).toBeInTheDocument()
  })

  it('Topbar shows non-truncated corpus metadata badge and honest deletion scope note', () => {
    const corpora: Corpus[] = [
      {
        id: 'c1',
        name: 'Дискуссионный клуб · 2024–2026',
        language: 'ru',
        source_type: 'telegram',
        privacy_policy: 'LOCAL_ONLY',
        is_validated_language: true,
        created_at: '2025-01-01T00:00:00Z',
        message_count: 89,
        min_sent_at: '2024-11-10T10:00:00Z',
        max_sent_at: '2025-05-04T12:00:00Z',
        is_date_slice: false,
      },
      {
        id: 'c2',
        name: 'Весенний срез',
        language: 'ru',
        source_type: 'date_slice',
        privacy_policy: 'LOCAL_ONLY',
        is_validated_language: true,
        created_at: '2025-05-05T00:00:00Z',
        message_count: 55,
        min_sent_at: '2025-03-22T18:30:00Z',
        max_sent_at: '2025-05-04T12:00:00Z',
        is_date_slice: true,
      },
    ]

    render(
      <Topbar
        corpora={corpora}
        corpusId="c1"
        query=""
        onCorpusChange={() => {}}
        onQueryChange={() => {}}
        onSearchSubmit={() => {}}
        onSearchClear={() => {}}
        filtersOpen={false}
        activeFilterCount={0}
        onToggleFilters={() => {}}
        onImport={() => {}}
        onRenameCorpus={async () => {}}
        onDeleteCorpus={async () => {}}
      />,
    )

    expect(screen.getByLabelText('Сводка выбранного корпуса')).toHaveTextContent(
      /89 сообщ\. · 2024-11\.\.2025-05/,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Управление корпусом' }))
    expect(
      screen.getByText(/неиспользуемые копии экспортов из локального хранилища/i),
    ).toBeInTheDocument()
  })

  it('ThreadSuggestionsPanel submits all member_refs (not just 6 sample_members) on accept', async () => {
    const memberRefs = Array.from({ length: 10 }, (_, idx) => ({
      message_id: `msg-${idx + 1}`,
      revision_id: `rev-${idx + 1}`,
      snapshot_id: 'snap-1',
      suggested_transition_kind: (idx === 0 ? 'first_observed' : 'formulation') as
        | 'first_observed'
        | 'formulation',
    }))
    const sampleMembers = memberRefs.slice(0, 6).map((m, idx) => ({
      ...m,
      sender_name: idx % 2 === 0 ? 'Анна' : 'Борис',
      sent_at: `2025-03-01T10:0${idx}:00Z`,
      excerpt: `Реплика ${idx + 1}`,
    }))
    const payload: ThreadSuggestionsResponse = {
      corpus_id: 'c1',
      snapshot_id: 'snap-1',
      method: 'local_russian_reply_cluster_pymorphy3_v1',
      privacy_mode: 'LOCAL_ONLY',
      requires_human_confirmation: true,
      suggestions: [
        {
          suggestion_id: 'sug-10',
          suggested_title: 'Обсуждение: миграция, очередь, стенд',
          suggested_category: 'fact',
          keywords: ['миграция', 'очередь', 'стенд'],
          message_count: 10,
          distinct_participants: 2,
          participant_names: ['Анна', 'Борис'],
          first_sent_at: '2025-03-01T10:00:00Z',
          last_sent_at: '2025-03-03T14:00:00Z',
          span_hours: 52,
          sample_members: sampleMembers,
          member_refs: memberRefs,
          members_truncated: false,
        },
      ],
    }

    let postedBody: Record<string, unknown> | null = null
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/thread-suggestions')) {
        return new Response(JSON.stringify(payload), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      if (url.includes('/threads') && init?.method === 'POST') {
        postedBody = JSON.parse(String(init.body)) as Record<string, unknown>
        return new Response(
          JSON.stringify({
            id: 'th-1',
            thread_key: 'suggested-sug-10',
            version: 1,
            snapshot_id: 'snap-1',
          }),
          { status: 201, headers: { 'Content-Type': 'application/json' } },
        )
      }
      return new Response('{}', { status: 200 })
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const onCreated = vi.fn()
    render(
      <QueryClientProvider client={qc}>
        <ThreadSuggestionsPanel
          corpusId="c1"
          snapshotId="snap-1"
          onOpenSourceAnchor={() => {}}
          onThreadCreated={onCreated}
        />
      </QueryClientProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: /Найти кандидатов/i }))
    await waitFor(() => {
      expect(screen.getByText(/при принятии будут включены все 10 реплик/i)).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /Принять как ветку/i }))
    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith('suggested-sug-10')
    })
    expect(postedBody).not.toBeNull()
    expect((postedBody as unknown as { memberships: unknown[] }).memberships).toHaveLength(10)
  })
})
