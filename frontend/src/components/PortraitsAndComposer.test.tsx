import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import type {
  EvidenceBasketItem,
  GroupPortraitResponse,
  ParticipantPortraitResponse,
  ParticipantSliceCompareResponse,
} from '../api/types'
import { GroupPortraitPanel } from './GroupPortraitPanel'
import { InvestigationComposerModal } from './InvestigationComposerModal'
import { ParticipantPortraitPanel } from './ParticipantPortraitPanel'

/** The title is on screen from the first moment, so wait for the placeholder to leave. */
async function loadedPortrait() {
  await waitFor(() => expect(screen.queryByText('Загружаем портрет группы…')).toBeNull())
  return screen.findByRole('heading', { name: 'Портрет сообщества' })
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeGroupPortrait(overrides?: Partial<GroupPortraitResponse>): GroupPortraitResponse {
  return {
    corpus_id: 'corpus-1',
    snapshot_id: 'snap-1',
    snapshot_manifest_hash: 'manifest-abc123',
    archive_min_sent_at: '2025-01-01T10:00:00+00:00',
    archive_max_sent_at: '2025-01-20T10:00:00+00:00',
    coverage: {
      total_messages: 42,
      resolved_sender_messages: 40,
      unresolved_sender_messages: 2,
      resolved_participants_count: 4,
      total_corpus_participants_count: 4,
      conversations_count: 1,
      explicit_replies_in_snapshot: 18,
      missing_reply_targets_count: 3,
      question_messages_count: 9,
      right_censored_messages_count: 2,
      censor_window_hours: 24,
      continuing_threads_count: 1,
      live_group_claims_count: 0,
      archive_bounded_note:
        'Все наблюдения ограничены этим снимком архива: первые появления не равны дате вступления.',
      unresolved_excluded_note: 'Сообщений с неразрешённым отправителем: 2.',
    },
    reply_activity: {
      day_basis: 'stored_sent_at_utc',
      days: [
        { date: '2025-01-01', answered: 10, unanswered: 9, outcome_unknown: 1, unresolved_sender: 2, first_message_id: 'm-first' },
        { date: '2025-01-20', answered: 7, unanswered: 11, outcome_unknown: 2, unresolved_sender: 0, first_message_id: 'm-last' },
      ],
      message_outcomes: null,
    },
    period_comparison: {
      available: true,
      unavailable_reason: null,
      split_at: '2025-01-10T00:00:00+00:00',
      split_strategy: 'midpoint_messages',
      outcome_definition: 'received_explicit_reply_from_other_resolved_participant',
      all_participants: {
        result: {
          status: 'available',
          reason: null,
          pooled_before: '10/20',
          pooled_after: '7/20',
          total_change: '-3/20',
          pooled_before_pp: 50.0,
          pooled_after_pp: 35.0,
          total_change_pp: -15.0,
          missingness_bounds: {
            before_lower: '10/20',
            before_upper: '11/20',
            after_lower: '7/20',
            after_upper: '9/20',
            before_lower_pp: 50.0,
            before_upper_pp: 55.0,
            after_lower_pp: 35.0,
            after_upper_pp: 45.0,
            diff_lower: '-4/20',
            diff_upper: '-1/20',
            diff_lower_pp: -20.0,
            diff_upper_pp: -5.0,
            crosses_zero: false,
            direction_ambiguous: false,
            decisive_unresolved_count: 3,
            decisive_strata: [],
          },
          kitagawa_decomposition: {
            status: 'available',
            reason: null,
            common_strata: [],
            dropped_before_strata: [],
            dropped_after_strata: [],
            common_support_share_before: '1/1',
            common_support_share_after: '1/1',
            common_support_share_before_pp: 100.0,
            common_support_share_after_pp: 100.0,
            pooled_before_common: '10/20',
            pooled_after_common: '7/20',
            within_context_change: '1/10',
            composition_change: '-5/20',
            total_common_change: '-3/20',
            within_context_change_pp: 10.0,
            composition_change_pp: -25.0,
            total_common_change_pp: -15.0,
            direction_reversal: true,
          },
        },
        limitations: [],
      },
      continuing_participants: {
        available: true,
        unavailable_reason: null,
        result: {
          status: 'available',
          reason: null,
          pooled_before: '8/16',
          pooled_after: '10/16',
          total_change: '2/16',
          pooled_before_pp: 50.0,
          pooled_after_pp: 62.5,
          total_change_pp: 12.5,
          missingness_bounds: null,
          kitagawa_decomposition: {
            status: 'unavailable',
            reason: null,
            common_strata: [],
            dropped_before_strata: [],
            dropped_after_strata: [],
            common_support_share_before: '0/1',
            common_support_share_after: '0/1',
            common_support_share_before_pp: 0,
            common_support_share_after_pp: 0,
            pooled_before_common: null,
            pooled_after_common: null,
            within_context_change: null,
            composition_change: null,
            total_common_change: null,
            within_context_change_pp: null,
            composition_change_pp: null,
            total_common_change_pp: null,
            direction_reversal: false,
          },
        },
        limitations: [],
      },
      continuing_participants_count: 2,
      before_only_participants_count: 1,
      after_only_participants_count: 1,
      reversals_or_notes: [
        'Обнаружен сдвиг состава (парадокс Симпсона): внутри сопоставимых контекстов рост +10.0 п.п.',
      ],
    },
    attention_and_roles: {
      participants: [
        {
          participant_id: 'p-alice',
          display_name: 'Анна',
          initials: 'АН',
          messages_sent: 18,
          questions_asked: 5,
          replies_sent: 6,
          replies_received: 11,
          distinct_partners: 3,
          threads_participated_in: 1,
          incoming_reply_rate_confirmed: 0.6111,
          incoming_reply_rate_upper_bound: 0.6667,
          messages_with_reply: 11,
          unresolved_outcome_messages: 1,
        },
      ],
      total_active_resolved_participants: 1,
      unresolved_sender_messages_excluded: 2,
    },
    cultural_and_social_entries: {
      first_observed_welcomes: [
        {
          participant_id: 'p-darya',
          participant_name: 'Дарья',
          archive_bounded_first_observed: true,
          replies_count: 2,
          opening_turn: {
            message_id: 'm-welcome',
            revision_id: 'r-welcome',
            conversation_id: 'conv-1',
            conversation_title: 'Основной чат',
            sender_id: 'p-darya',
            sender_name: 'Дарья',
            sender_identity_status: 'resolved',
            sent_at: '2025-01-12T10:00:00+00:00',
            char_count: 55,
            is_question: true,
            reply_count: 2,
            excerpt: 'Привет! Подскажите, как у вас принято оформлять заметки?',
            role_note: 'Первое наблюдаемое сообщение участника в этом снимке',
            source_anchor: {
              corpus_id: 'corpus-1',
              snapshot_id: 'snap-1',
              message_id: 'm-welcome',
              revision_id: 'r-welcome',
            },
          },
          first_reply_turn: {
            message_id: 'm-welcome-r',
            revision_id: 'r-welcome-r',
            conversation_id: 'conv-1',
            conversation_title: 'Основной чат',
            sender_id: 'p-alice',
            sender_name: 'Анна',
            sender_identity_status: 'resolved',
            sent_at: '2025-01-12T10:05:00+00:00',
            char_count: 40,
            is_question: false,
            reply_count: 0,
            excerpt: 'Добро пожаловать! Вот короткий пример.',
            role_note: 'Первый наблюдаемый ответ',
            source_anchor: {
              corpus_id: 'corpus-1',
              snapshot_id: 'snap-1',
              message_id: 'm-welcome-r',
              revision_id: 'r-welcome-r',
            },
          },
        },
      ],
      joint_multi_person_exchanges: [
        {
          anchor_message_id: 'm-joint',
          anchor_revision_id: 'r-joint',
          conversation_id: 'conv-1',
          conversation_title: 'Основной чат',
          distinct_participants_count: 3,
          participant_names: ['Анна', 'Борис', 'Вера'],
          turn_count: 4,
          started_at: '2025-01-05T10:00:00+00:00',
          ended_at: '2025-01-05T10:30:00+00:00',
          excerpt: 'Обсудим единую методику проверки гипотез.',
          counted_as_single_joint_event: true,
          source_anchor: {
            corpus_id: 'corpus-1',
            snapshot_id: 'snap-1',
            message_id: 'm-joint',
            revision_id: 'r-joint',
          },
        },
      ],
      unanswered_questions: [
        {
          message_id: 'm-unans',
          revision_id: 'r-unans',
          conversation_id: 'conv-1',
          conversation_title: 'Основной чат',
          sender_id: 'p-vera',
          sender_name: 'Вера',
          sender_identity_status: 'resolved',
          sent_at: '2025-01-04T10:00:00+00:00',
          char_count: 60,
          is_question: true,
          reply_count: 0,
          excerpt: 'Кто-нибудь сверял старую таблицу определений?',
          role_note: 'Вопрос без наблюдаемого явного ответа',
          source_anchor: {
            corpus_id: 'corpus-1',
            snapshot_id: 'snap-1',
            message_id: 'm-unans',
            revision_id: 'r-unans',
          },
        },
      ],
    },
    continuing_threads_preview: [
      {
        id: 't-1',
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        thread_key: 'criteria-debate',
        version: 1,
        title: 'Критерии доказательности',
        topic_summary: '',
        debate_category: 'evidence_standard',
        status: 'active',
        turn_count: 6,
        episode_count: 2,
        branch_count: 1,
        link_count: 3,
        provisional_link_count: 0,
        has_long_gap: true,
        max_gap_hours: 120,
        content_hash: 'hash-t1',
        created_at: '2025-01-16T00:00:00+00:00',
      },
    ],
    active_pairs_preview: [],
    discovery_leads: [
      {
        lead_id: 'lead-person-p-alice',
        lens: 'personal',
        title: 'Двусторонний профиль: Анна',
        summary: '18 сообщений, 6 исходящих ответов и 11 входящих откликов.',
        why_worth_checking: 'Сравните контексты участника по собеседникам и темам.',
        target_view: 'participant',
        target_subject_id: 'p-alice',
        source_anchor: null,
      },
      {
        lead_id: 'lead-welcome-p-darya',
        lens: 'cultural',
        title: 'Первое наблюдаемое появление: Дарья',
        summary: 'Первая наблюдаемая реплика получила 2 ответа.',
        why_worth_checking: 'Наблюдаемая реакция группы в границах снимка.',
        target_view: 'source',
        target_subject_id: 'p-darya',
        source_anchor: {
          corpus_id: 'corpus-1',
          snapshot_id: 'snap-1',
          message_id: 'm-welcome',
          revision_id: 'r-welcome',
        },
      },
    ],
    live_claims: {
      corpus_id: 'corpus-1',
      view_type: 'group',
      subject_id: null,
      lens: null,
      available_lenses: [],
      all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
      participants: [],
      items: [],
    },
    ...overrides,
  }
}

function makeParticipantPortrait(
  overrides?: Partial<ParticipantPortraitResponse>,
): ParticipantPortraitResponse {
  return {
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
      available_conversations: [{ conversation_id: 'conv-1', title: 'Чат', message_count: 18 }],
      available_threads: [
        {
          thread_key: 'criteria-debate',
          thread_id: 't-1',
          title: 'Критерии доказательности',
          version: 1,
          debate_category: 'evidence_standard',
          participant_message_count: 4,
          total_thread_messages: 6,
        },
      ],
      available_partners: [
        {
          participant_id: 'p-boris',
          display_name: 'Борис',
          initials: 'БО',
          pair_key: 'p-alice:p-boris',
          sent_to_partner: 4,
          received_from_partner: 5,
          questions_to_partner: 2,
          questions_from_partner: 3,
          total_replies: 9,
        },
        {
          participant_id: 'p-vera',
          display_name: 'Вера',
          initials: 'ВЕ',
          pair_key: 'p-alice:p-vera',
          sent_to_partner: 2,
          received_from_partner: 2,
          questions_to_partner: 0,
          questions_from_partner: 1,
          total_replies: 4,
        },
      ],
    },
    outgoing_contributions: {
      messages_sent: 18,
      share_of_resolved_messages: 0.45,
      forwarded_messages: 2,
      own_messages: 16,
      questions_asked: 5,
      question_rate: 0.2778,
      explicit_replies_sent: 6,
      unsolicited_or_opening_messages: 12,
      substantive_messages_count: 10,
      substantive_rate: 0.5556,
      median_message_chars: 94.0,
      distinct_partners_addressed: 2,
      conversations_active_in: 1,
      group_baseline: {
        available: true,
        people: 5,
        min_own_messages: 10,
        question_rate: 0.1818,
        substantive_rate: 0.4091,
        median_message_chars: 62.0,
      },
      representative_turns: [
        {
          message_id: 'm-rep-1',
          revision_id: 'r-rep-1',
          conversation_id: 'conv-1',
          conversation_title: 'Чат',
          sender_id: 'p-alice',
          sender_name: 'Анна',
          sender_identity_status: 'resolved',
          sent_at: '2025-01-03T10:00:00+00:00',
          char_count: 120,
          is_question: false,
          reply_count: 3,
          excerpt: 'Разведём практические примеры и обобщённые выводы по всему корпусу.',
          role_note: 'Показательная содержательная реплика',
          source_anchor: {
            corpus_id: 'corpus-1',
            snapshot_id: 'snap-1',
            message_id: 'm-rep-1',
            revision_id: 'r-rep-1',
          },
        },
      ],
      atypical_or_exception_turns: [
        {
          message_id: 'm-exc-1',
          revision_id: 'r-exc-1',
          conversation_id: 'conv-1',
          conversation_title: 'Чат',
          sender_id: 'p-alice',
          sender_name: 'Анна',
          sender_identity_status: 'resolved',
          sent_at: '2025-01-08T10:00:00+00:00',
          char_count: 25,
          is_question: true,
          reply_count: 0,
          excerpt: 'Кто проверит вторую таблицу?',
          role_note: 'Реплика без наблюдаемого ответа',
          source_anchor: {
            corpus_id: 'corpus-1',
            snapshot_id: 'snap-1',
            message_id: 'm-exc-1',
            revision_id: 'r-exc-1',
          },
        },
      ],
    },
    incoming_reception: {
      explicit_replies_received: 11,
      questions_received_from_others: 4,
      distinct_partners_replying: 2,
      messages_with_at_least_one_reply: 9,
      eligible_messages_for_reply_rate: 18,
      right_censored_messages: 1,
      unresolved_outcome_messages: 1,
      unresolved_sender_replies_received: 0,
      incoming_reply_rate_confirmed: 0.5,
      incoming_reply_rate_lower_bound: 0.5,
      incoming_reply_rate_upper_bound: 0.5556,
      group_baseline_reply_rate_confirmed: 0.3636,
      group_baseline_reply_rate_upper_bound: 0.4091,
      expressed_alignment_received: {
        available: true,
        agreeing_count: 2,
        disagreeing_count: 3,
        uncertain_or_repair_count: 1,
        total_classified: 6,
        unavailable_reason: null,
      },
      incoming_examples: [
        {
          is_incoming_question: true,
          target_turn: {
            message_id: 'm-rep-1',
            revision_id: 'r-rep-1',
            conversation_id: 'conv-1',
            conversation_title: 'Чат',
            sender_id: 'p-alice',
            sender_name: 'Анна',
            sender_identity_status: 'resolved',
            sent_at: '2025-01-03T10:00:00+00:00',
            char_count: 120,
            is_question: false,
            reply_count: 3,
            excerpt: 'Разведём практические примеры и обобщённые выводы.',
            role_note: 'Реплика участника',
            source_anchor: {
              corpus_id: 'corpus-1',
              snapshot_id: 'snap-1',
              message_id: 'm-rep-1',
              revision_id: 'r-rep-1',
            },
          },
          incoming_turn: {
            message_id: 'm-in-1',
            revision_id: 'r-in-1',
            conversation_id: 'conv-1',
            conversation_title: 'Чат',
            sender_id: 'p-boris',
            sender_name: 'Борис',
            sender_identity_status: 'resolved',
            sent_at: '2025-01-03T10:06:00+00:00',
            char_count: 68,
            is_question: true,
            reply_count: 1,
            excerpt: 'Анна, какой минимальный объём выборки здесь нужен?',
            role_note: 'Входящий вопрос к участнику',
            source_anchor: {
              corpus_id: 'corpus-1',
              snapshot_id: 'snap-1',
              message_id: 'm-in-1',
              revision_id: 'r-in-1',
            },
          },
        },
      ],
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
    top_partners: [
      {
        participant_id: 'p-boris',
        display_name: 'Борис',
        initials: 'БО',
        pair_key: 'p-alice:p-boris',
        sent_to_partner: 4,
        received_from_partner: 5,
        questions_to_partner: 2,
        questions_from_partner: 3,
        total_replies: 9,
      },
    ],
    top_threads: [
      {
        thread_key: 'criteria-debate',
        thread_id: 't-1',
        title: 'Критерии доказательности',
        version: 1,
        debate_category: 'evidence_standard',
        participant_message_count: 4,
        total_thread_messages: 6,
      },
    ],
    live_claims: {
      corpus_id: 'corpus-1',
      view_type: 'participant',
      subject_id: 'p-alice',
      lens: null,
      available_lenses: [],
      all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
      participants: [],
      items: [],
    },
    ...overrides,
  }
}

function makeSliceCompare(
  dimension: 'purpose' | 'period' | 'partner' | 'topic',
  overrides?: Partial<ParticipantSliceCompareResponse>,
): ParticipantSliceCompareResponse {
  return {
    corpus_id: 'corpus-1',
    snapshot_id: 'snap-1',
    participant: { id: 'p-alice', display_name: 'Анна', initials: 'АН' },
    dimension,
    slice_a_param: dimension === 'partner' ? 'p-boris' : dimension === 'topic' ? 'criteria-debate' : null,
    slice_b_param: null,
    split_at: null,
    outcome_definition: 'received_explicit_reply_from_other_resolved_participant',
    slice_a: {
      label:
        dimension === 'partner'
          ? 'Адресовано собеседнику: Борис'
          : dimension === 'topic'
            ? 'Тема: Критерии доказательности'
            : dimension === 'period'
              ? 'Ранний период'
              : 'Вопросы и просьбы о совете',
      eligible_messages: 3,
      own_messages: 3,
      sparse_warning: true,
      questions_count: 3,
      question_rate: 1.0,
      substantive_count: 2,
      substantive_rate: 0.6667,
      median_chars: 70,
      replies_sent_count: 2,
      confirmed_replied_to: 3,
      unresolved_replied_to: 0,
      reply_rate_confirmed: 1.0,
      reply_rate_lower_bound: 1.0,
      reply_rate_upper_bound: 1.0,
      expressed_alignment: {
        available: false,
        agreeing_count: 0,
        disagreeing_count: 0,
        uncertain_or_repair_count: 0,
        total_classified: 0,
        unavailable_reason: 'Граф не построен',
      },
      representative_turns: [],
      complicating_turns: [],
    },
    slice_b: {
      label:
        dimension === 'partner'
          ? 'Адресовано остальным собеседникам (кроме Борис)'
          : dimension === 'topic'
            ? 'Вне темы «Критерии доказательности»'
            : dimension === 'period'
              ? 'Поздний период'
              : 'Остальные реплики',
      eligible_messages: 6,
      own_messages: 6,
      sparse_warning: false,
      questions_count: 0,
      question_rate: 0.0,
      substantive_count: 4,
      substantive_rate: 0.6667,
      median_chars: 110,
      replies_sent_count: 2,
      confirmed_replied_to: 3,
      unresolved_replied_to: 1,
      reply_rate_confirmed: 0.5,
      reply_rate_lower_bound: 0.5,
      reply_rate_upper_bound: 0.6667,
      expressed_alignment: {
        available: false,
        agreeing_count: 0,
        disagreeing_count: 0,
        uncertain_or_repair_count: 0,
        total_classified: 0,
        unavailable_reason: 'Граф не построен',
      },
      representative_turns: [],
      complicating_turns: [],
    },
    comparison_available: true,
    comparison_unavailable_reason: null,
    reply_rate_comparison: {
      result: {
        status: 'available',
        reason: null,
        pooled_before: '3/3',
        pooled_after: '3/6',
        total_change: '-1/2',
        pooled_before_pp: 100.0,
        pooled_after_pp: 50.0,
        total_change_pp: -50.0,
        missingness_bounds: {
          before_lower: '1/1',
          before_upper: '1/1',
          after_lower: '1/2',
          after_upper: '2/3',
          before_lower_pp: 100.0,
          before_upper_pp: 100.0,
          after_lower_pp: 50.0,
          after_upper_pp: 66.7,
          diff_lower: '-1/2',
          diff_upper: '-1/3',
          diff_lower_pp: -50.0,
          diff_upper_pp: -33.3,
          crosses_zero: false,
          direction_ambiguous: false,
          decisive_unresolved_count: 1,
          decisive_strata: [],
        },
        kitagawa_decomposition: {
          status: 'available',
          reason: null,
          common_strata: [],
          dropped_before_strata: [],
          dropped_after_strata: [],
          common_support_share_before: '1/1',
          common_support_share_after: '1/1',
          common_support_share_before_pp: 100.0,
          common_support_share_after_pp: 100.0,
          pooled_before_common: '1/1',
          pooled_after_common: '1/2',
          within_context_change: '-2/5',
          composition_change: '-1/10',
          total_common_change: '-1/2',
          within_context_change_pp: -40.0,
          composition_change_pp: -10.0,
          total_common_change_pp: -50.0,
          direction_reversal: false,
        },
      },
      limitations: [],
    },
    caveats: ['Разреженный срез (< 5 сообщений в одном из контекстов).'],
    ...overrides,
  }
}

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  window.history.replaceState({}, '', '/')
})

function openRow(title: string) {
  fireEvent.click(screen.getByText(title, { selector: 'summary, summary b' }))
}

describe('Group Portrait replies over time', () => {
  it.each([
    ['snap-1', true],
    ['snap-newer', false],
  ])('draws messages of snapshot %s: %s', async (messagesSnapshotId, drawn) => {
    const portrait = makeGroupPortrait()
    portrait.reply_activity!.message_outcomes = [{ message_id: 'm1', state: 'unanswered' }]
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse(portrait))
    renderWithQuery(
      <GroupPortraitPanel
        corpusId="corpus-1"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
        messagesSnapshotId={messagesSnapshotId}
        messages={[
          { id: 'm1', external_id: '1', sender_id: 'p1', sender_name: 'Анна', sender_initials: 'А', sent_at: '2025-01-01T10:00:00Z', text: 'Синтетика', reply_count: 0, attachments: [], selected: false },
        ]}
      />,
    )
    expect(await loadedPortrait()).toBeVisible()
    expect(screen.queryAllByRole('button', { name: /#1 · Анна/ })).toHaveLength(drawn ? 1 : 0)
  })

  it('stays usable when the server does not send the daily data yet', async () => {
    const portrait = makeGroupPortrait({ reply_activity: undefined })
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse(portrait))
    renderWithQuery(
      <GroupPortraitPanel corpusId="corpus-1" lens="" onOpenSourceAnchor={vi.fn()} onNavigatePlacement={vi.fn()} />,
    )
    expect(await loadedPortrait()).toBeVisible()
    expect(screen.queryByRole('slider')).toBeNull()
  })
})

describe('Group Portrait newcomers without a reply', () => {
  const show = async (portrait: GroupPortraitResponse) => {
    const onOpenSourceAnchor = vi.fn()
    const onPinEvidence = vi.fn()
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse(portrait))
    renderWithQuery(
      <GroupPortraitPanel
        corpusId="corpus-1"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={onOpenSourceAnchor}
        onNavigatePlacement={vi.fn()}
        onPinEvidence={onPinEvidence}
      />,
    )
    expect(await loadedPortrait()).toBeVisible()
    return { onOpenSourceAnchor, onPinEvidence }
  }

  it('lists the newcomers and opens their first message', async () => {
    const portrait = makeGroupPortrait()
    const entries = portrait.cultural_and_social_entries
    const opening = {
      ...entries.first_observed_welcomes[0].opening_turn,
      message_id: 'm-new',
      revision_id: 'r-new',
      sender_id: 'p-new',
      sender_name: 'Олег',
      sent_at: '2025-05-02T12:00:00+00:00',
      reply_count: 0,
      excerpt: 'Здравствуйте, я здесь впервые',
      source_anchor: { corpus_id: 'corpus-1', snapshot_id: 'snap-1', message_id: 'm-new', revision_id: 'r-new' },
    }
    Object.assign(entries, {
      newcomers_without_reply: [
        {
          participant_id: 'p-new',
          participant_name: 'Олег',
          first_message_at: opening.sent_at,
          messages_in_first_7_days: 3,
          opening_turn: opening,
        },
      ],
      newcomers_total: 6,
      newcomers_answered_within_24h: 3,
      newcomers_outcome_unknown: 1,
    })
    const { onOpenSourceAnchor, onPinEvidence } = await show(portrait)

    expect(screen.getByText('2 из 6 не получили ответа за 24 часа')).toBeVisible()
    openRow('Новички без ответа')
    expect(screen.getByText(/Ответ за 24 часа получили 3, исход неизвестен у 1\./)).toBeVisible()
    expect(screen.getByText('Показаны самые недавние: 1 из 2.')).toBeVisible()
    expect(
      screen.getByText('Считаются только ответы кнопкой «Ответить». Дата вступления неизвестна: взято первое сообщение.'),
    ).toBeVisible()
    const row = screen.getByText('Здравствуйте, я здесь впервые').closest('li')!
    expect(row).toHaveTextContent('Олег')
    expect(row).toHaveTextContent('с 02.05.2025, 3 реплики за первые 7 дней')
    const [open, pin] = Array.from(row.querySelectorAll('button'))
    fireEvent.click(open)
    expect(onOpenSourceAnchor).toHaveBeenLastCalledWith({
      corpusId: 'corpus-1',
      snapshotId: 'snap-1',
      messageId: 'm-new',
      revisionId: 'r-new',
    })
    fireEvent.click(pin)
    expect(onPinEvidence).toHaveBeenCalledWith(expect.objectContaining({ message_id: 'm-new' }))
  })

  it('says so when every newcomer got a reply', async () => {
    const portrait = makeGroupPortrait()
    Object.assign(portrait.cultural_and_social_entries, {
      newcomers_without_reply: [],
      newcomers_total: 2,
      newcomers_answered_within_24h: 2,
      newcomers_outcome_unknown: 0,
    })
    await show(portrait)
    openRow('Новички без ответа')
    expect(screen.getByText('Таких новичков в этом снимке нет.')).toBeVisible()
  })

  it('stays usable with a portrait cached before newcomers were counted', async () => {
    await show(makeGroupPortrait())
    expect(screen.queryByText('Новички без ответа')).toBeNull()
    expect(screen.getByText('Первые реплики', { selector: 'summary, summary b' })).toBeVisible()
  })
})

describe('Group Portrait headline', () => {
  const headline = async (
    after: { eligible: number; confirmed: number; unresolved: number },
    bounds: { diff_lower: string; crosses_zero: boolean },
  ) => {
    const portrait = makeGroupPortrait()
    const result = portrait.period_comparison.all_participants!.result
    result.totals = { before: { eligible: 100, confirmed: 50, unresolved: 0 }, after }
    result.missingness_bounds = { ...result.missingness_bounds!, ...bounds }
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse(portrait))
    renderWithQuery(
      <GroupPortraitPanel corpusId="corpus-1" lens="" onOpenSourceAnchor={vi.fn()} onNavigatePlacement={vi.fn()} />,
    )
    return screen.findByRole('heading', { name: /без ответа/ })
  }

  it('names a direction only when the missing outcomes cannot reverse it', async () => {
    expect(
      await headline({ eligible: 100, confirmed: 20, unresolved: 5 }, { diff_lower: '-3/10', crosses_zero: false }),
    ).toHaveTextContent('Реплики чаще остаются без ответа: было 50 из 100, стало 75 из 100')
    cleanup()
    expect(
      await headline({ eligible: 100, confirmed: 80, unresolved: 5 }, { diff_lower: '3/10', crosses_zero: false }),
    ).toHaveTextContent('Реплики реже остаются без ответа: было 50 из 100, стало 15 из 100')
    cleanup()
    expect(
      await headline({ eligible: 100, confirmed: 45, unresolved: 20 }, { diff_lower: '-1/20', crosses_zero: true }),
    ).toHaveTextContent('Реплики без ответа: было 50 из 100, стало 35 из 100')
  })
})

describe('Slice 10 · P1.1 Group Portrait, P1.2 Bidirectional Participant Portrait & P1.5 Composer', () => {
  it('renders P1.1 Group Portrait with Kitagawa reversal, unresolved disclosure, cultural entries, split_at change, and lead navigation', async () => {
    const requestedUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      requestedUrls.push(url)
      return jsonResponse(makeGroupPortrait())
    })

    const onOpenSourceAnchor = vi.fn()
    const onNavigatePlacement = vi.fn()
    const onPinEvidence = vi.fn()

    renderWithQuery(
      <GroupPortraitPanel
        corpusId="corpus-1"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={onOpenSourceAnchor}
        onNavigatePlacement={onNavigatePlacement}
        onPinEvidence={onPinEvidence}
      />,
    )

    expect(await loadedPortrait()).toBeVisible()
    expect(screen.getByText(/2 реплики без установленного автора/)).toBeVisible()
    expect(screen.getAllByText(/парадокс Симпсона/i)[0]).toBeVisible()

    // Method details and people are folded, but their one-line takeaways are on the page
    const cohort = screen.getByText(/до\s*50,0\s%, после\s*35,0\s%/)
    expect(cohort).not.toBeVisible()
    openRow('Как посчитали')
    expect(cohort).toBeVisible()
    expect(cohort).toHaveTextContent(/писал в обоих периодах \(2\): \+12,5\sп\.п\./)
    expect(screen.getByText(/1 цепочка по 4 реплики, в каждой 3 человека/)).toBeVisible()
    openRow('Общие обмены')
    expect(screen.getByText(/единое совместное событие/i)).toBeVisible()
    openRow('Вопросы без ответа')
    expect(screen.getByText(/молчание ≠ отказ/i)).toBeVisible()
    openRow('Участники')
    expect(screen.getByText(/61,1–66,7\s%/)).toBeVisible()
    openRow('Активные ветки')
    fireEvent.click(screen.getByRole('button', { name: 'Критерии доказательности' }))
    expect(onNavigatePlacement).toHaveBeenLastCalledWith('idea', 'criteria-debate', '')

    // The by-day chart covers the snapshot although no messages were passed, and opens its source
    fireEvent.click(screen.getByRole('button', { name: 'Открыть первое сообщение дня' }))
    expect(onOpenSourceAnchor).toHaveBeenLastCalledWith({
      corpusId: 'corpus-1',
      snapshotId: 'snap-1',
      messageId: 'm-last',
    })

    // Click discovery lead jumping to participant
    fireEvent.click(screen.getByRole('button', { name: 'Анна: больше полученных ответов, чем своих' }))
    expect(onNavigatePlacement).toHaveBeenCalledWith('participant', 'p-alice', '')

    // Click cultural discovery lead jumping directly to source anchor
    fireEvent.click(screen.getByRole('button', { name: 'Первое наблюдаемое появление: Дарья' }))
    expect(onOpenSourceAnchor).toHaveBeenCalledWith({
      corpusId: 'corpus-1',
      snapshotId: 'snap-1',
      messageId: 'm-welcome',
      revisionId: 'r-welcome',
    })

    // Pin welcome turn to Evidence Basket
    openRow('Первые реплики')
    const pinButtons = screen.getAllByRole('button', { name: /В доказательства/i })
    fireEvent.click(pinButtons[0])
    expect(onPinEvidence).toHaveBeenCalledWith(
      expect.objectContaining({
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        message_id: 'm-welcome',
        revision_id: 'r-welcome',
      }),
    )

    // Change split_at date -> refetches with split_at query param
    fireEvent.change(screen.getByLabelText('Граница периодов'), {
      target: { value: '2025-01-12' },
    })
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('split_at=2025-01-12T00%3A00%3A00Z'))).toBe(true)
    })
  })

  it('renders honest unavailable state and HTTP 500 error alert on GroupPortraitPanel', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      jsonResponse(
        makeGroupPortrait({
          period_comparison: {
            available: false,
            unavailable_reason: 'Все сообщения имеют одинаковую метку времени.',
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
        }),
      ),
    )

    renderWithQuery(
      <GroupPortraitPanel
        corpusId="corpus-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />,
    )
    expect(await screen.findByText('Все сообщения имеют одинаковую метку времени.')).toBeVisible()

    cleanup()
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(jsonResponse({ detail: 'DB crash' }, 500))
    renderWithQuery(
      <GroupPortraitPanel
        corpusId="corpus-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />,
    )
    expect(await screen.findByRole('alert')).toHaveTextContent(/DB crash/i)
  })

  it('renders P1.2 Bidirectional Participant Portrait with outgoing/incoming columns, separated alignment, and cross-links', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/compare')) {
        return jsonResponse(makeSliceCompare('purpose'))
      }
      return jsonResponse(makeParticipantPortrait())
    })

    const onOpenSourceAnchor = vi.fn()
    const onNavigatePlacement = vi.fn()
    const onPinEvidence = vi.fn()

    renderWithQuery(
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={onOpenSourceAnchor}
        onNavigatePlacement={onNavigatePlacement}
        onPinEvidence={onPinEvidence}
      />,
    )

    expect(await screen.findByRole('heading', { level: 1 })).toBeVisible()
    expect(screen.getByText('Прочитать самому')).toBeVisible()
    expect(screen.getByText(/согласие 2, несогласие 3, уточнение 1/)).toBeVisible()
    expect(screen.getByText(/2\sреплики без автора не приписаны никому/)).toBeVisible()

    // Click partner cross-link -> jumps to Relationships Atlas with canonical pair_key
    fireEvent.click(screen.getByRole('button', { name: /Борис/ }))
    expect(onNavigatePlacement).toHaveBeenCalledWith('pair', 'p-alice:p-boris', '')

    // Click thread cross-link -> jumps to Ideas view with thread_key
    fireEvent.click(screen.getByRole('button', { name: /Критерии доказательности \(4\)/i }))
    expect(onNavigatePlacement).toHaveBeenCalledWith('idea', 'criteria-debate', '')
  })

  it('compares a person with the median person and says how many people that is', async () => {
    const portrait = makeParticipantPortrait()
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      return jsonResponse(url.includes('/compare') ? makeSliceCompare('purpose') : portrait)
    })
    const panel = (
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />
    )
    renderWithQuery(panel)

    expect(await screen.findByText(/медиана: у половины из 5\sдругих участников/)).toBeVisible()
    expect(screen.queryByText(/среднее/)).toBeNull()
    expect(screen.getByText(/Пересланных сообщений 2/)).toBeVisible()
    expect(screen.getByText('5 из 16')).toBeVisible()

    cleanup()
    const out = portrait.outgoing_contributions
    out.group_baseline = {
      available: false,
      people: 0,
      min_own_messages: 10,
      question_rate: null,
      substantive_rate: null,
      median_message_chars: null,
    }
    portrait.incoming_reception.group_baseline_reply_rate_confirmed = null
    portrait.incoming_reception.group_baseline_reply_rate_upper_bound = null
    renderWithQuery(panel)

    expect(await screen.findByText(/Сравнить не с кем: слишком мало других участников/)).toBeVisible()
    expect(screen.getByText('Реплики участника в числах')).toBeVisible()
  })

  it('switches within-person slice comparison across purpose, partner, topic, and period with sparse warnings & empty-slice honesty', async () => {
    const compareUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/compare')) {
        compareUrls.push(url)
        if (url.includes('dimension=partner')) {
          return jsonResponse(makeSliceCompare('partner'))
        }
        if (url.includes('dimension=topic')) {
          return jsonResponse(
            makeSliceCompare('topic', {
              comparison_available: false,
              comparison_unavailable_reason:
                'Один из сравниваемых срезов пуст (0 сообщений): расчёт недоступен.',
              reply_rate_comparison: null,
            }),
          )
        }
        if (url.includes('dimension=period')) {
          return jsonResponse(makeSliceCompare('period'))
        }
        return jsonResponse(makeSliceCompare('purpose'))
      }
      return jsonResponse(makeParticipantPortrait())
    })

    renderWithQuery(
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />,
    )

    // Default purpose comparison loads with sparse warning
    expect(await screen.findByText('Вопросы и просьбы о совете')).toBeVisible()
    expect(screen.getAllByText(/Разреженный срез/i).length).toBeGreaterThanOrEqual(1)
    expect(screen.getAllByText(/−50,0\sп\.п\./).length).toBeGreaterThanOrEqual(1)

    // Switch to partner dimension -> selects Boris automatically and lets user pick Vera as Slice B
    fireEvent.click(screen.getByRole('button', { name: 'По собеседнику' }))
    expect(await screen.findByText('Адресовано собеседнику: Борис')).toBeVisible()
    fireEvent.change(screen.getByLabelText('С кем сравнить'), {
      target: { value: 'p-vera' },
    })
    await waitFor(() => {
      expect(
        compareUrls.some(
          (u) => u.includes('dimension=partner') && u.includes('slice_a=p-boris') && u.includes('slice_b=p-vera'),
        ),
      ).toBe(true)
    })

    // Switch to topic dimension -> surfaces honest empty-slice unavailable banner
    fireEvent.click(screen.getByRole('button', { name: 'По теме' }))
    expect(
      await screen.findByText('Один из сравниваемых срезов пуст (0 сообщений): расчёт недоступен.'),
    ).toBeVisible()

    // Switch to period dimension
    fireEvent.click(screen.getByRole('button', { name: 'Раньше и позже' }))
    expect(await screen.findByText('Ранний период')).toBeVisible()
  })

  it('shows honest empty notice when participant has 0 partners/threads instead of firing invalid /compare', async () => {
    const compareCalls = vi.fn()
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/compare')) {
        compareCalls(url)
        return jsonResponse(makeSliceCompare('purpose'))
      }
      return jsonResponse(
        makeParticipantPortrait({
          coverage: {
            ...makeParticipantPortrait().coverage,
            available_partners: [],
            available_threads: [],
          },
          top_partners: [],
          top_threads: [],
        }),
      )
    })

    renderWithQuery(
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />,
    )

    await screen.findByText('Прочитать самому')
    compareCalls.mockClear()

    fireEvent.click(screen.getByRole('button', { name: 'По собеседнику' }))
    expect(
      await screen.findByText(/Сравнить не с кем/),
    ).toBeVisible()
    expect(compareCalls).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'По теме' }))
    expect(
      await screen.findByText(/Сравнить нечего/),
    ).toBeVisible()
    expect(compareCalls).not.toHaveBeenCalled()
  })

  it('publishes EvidenceSet -> multi-placement InterpretationRevision -> SavedInvestigation from P1.5 Composer', async () => {
    const posted: Array<{ url: string; body: Record<string, unknown> }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      posted.push({ url, body })
      if (url.endsWith('/evidence-sets')) {
        return jsonResponse({ id: 'ev-101' }, 201)
      }
      if (url.endsWith('/interpretations')) {
        return jsonResponse({ revision: { id: 'rev-202', version: 1 } }, 201)
      }
      if (url.endsWith('/saved-investigations')) {
        return jsonResponse({ id: 'inv-303', title: body.title }, 201)
      }
      return jsonResponse({})
    })

    const basket: EvidenceBasketItem[] = [
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        message_id: 'm-1',
        revision_id: 'r-1',
        sender_name: 'Анна',
        sent_at: '2025-01-03T10:00:00+00:00',
        excerpt: 'Поддерживающая реплика',
        role: 'support',
        rationale: 'Основной пример',
      },
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        message_id: 'm-2',
        revision_id: 'r-2',
        sender_name: 'Борис',
        sent_at: '2025-01-04T10:00:00+00:00',
        excerpt: 'Осложняющий контрпример',
        role: 'exception',
        rationale: 'Показывает границу',
      },
    ]

    const onClearBasket = vi.fn()
    const onClose = vi.fn()
    const onCreated = vi.fn()

    renderWithQuery(
      <InvestigationComposerModal
        open
        corpusId="corpus-1"
        activeSnapshotId="snap-1"
        participants={[{ id: 'p-alice', display_name: 'Анна' }]}
        items={basket}
        onUpdateItem={vi.fn()}
        onRemoveItem={vi.fn()}
        onClearBasket={onClearBasket}
        onClose={onClose}
        onCreatedInvestigation={onCreated}
      />,
    )

    fireEvent.change(screen.getByLabelText('Название исследования'), {
      target: { value: 'Контекстность стиля Анны' },
    })
    fireEvent.change(screen.getByLabelText('Исследовательский вопрос'), {
      target: { value: 'Меняется ли стиль Анны по собеседникам?' },
    })
    fireEvent.change(screen.getByLabelText('Раздел размещения'), {
      target: { value: 'participant' },
    })
    fireEvent.change(screen.getByLabelText('Вывод'), {
      target: { value: 'Анна задаёт больше уточняющих вопросов Борису, но есть исключения.' },
    })
    fireEvent.change(screen.getByLabelText('Границы применимости'), {
      target: { value: 'Только снимок января 2025, n=18.' },
    })
    fireEvent.change(screen.getByLabelText('Сильнейшее другое объяснение'), {
      target: { value: 'Различие вызвано темой, а не собеседником.' },
    })

    fireEvent.click(screen.getByRole('button', { name: /Опубликовать исследование/i }))

    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1))
    expect(posted).toHaveLength(3)
    expect(posted[0].url).toBe('/api/corpora/corpus-1/evidence-sets')
    expect(posted[0].body.question).toBeUndefined()
    expect(posted[0].body.selection_provenance).toEqual({
      source: 'investigation_composer',
      question: 'Меняется ли стиль Анны по собеседникам?',
    })
    expect(posted[0].body.items).toEqual([
      {
        message_id: 'm-1',
        revision_id: 'r-1',
        role: 'support',
        note: 'Основной пример',
      },
      {
        message_id: 'm-2',
        revision_id: 'r-2',
        role: 'exception',
        note: 'Показывает границу',
      },
    ])
    expect(posted[1].url).toBe('/api/corpora/corpus-1/interpretations')
    expect(posted[1].body.placements).toEqual([
      { view_type: 'participant', subject_id: 'p-alice', lens: 'intellectual' },
      { view_type: 'group', subject_id: null, lens: 'intellectual' },
    ])
    expect(posted[2].url).toBe('/api/corpora/corpus-1/saved-investigations')
    expect(posted[2].body.pinned_interpretation_revision_ids).toEqual(['rev-202'])
    expect(onClearBasket).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(onCreated).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'inv-303' }),
      'participant',
      'p-alice',
      'intellectual',
    )
  })

  it('blocks publishing when Evidence Basket mixes items from two different snapshots', () => {
    const mixedBasket: EvidenceBasketItem[] = [
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        message_id: 'm-1',
        revision_id: 'r-1',
        sender_name: 'Анна',
        sent_at: null,
        excerpt: 'Из снимка 1',
        role: 'support',
        rationale: '',
      },
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-2',
        message_id: 'm-2',
        revision_id: 'r-2',
        sender_name: 'Борис',
        sent_at: null,
        excerpt: 'Из снимка 2',
        role: 'exception',
        rationale: '',
      },
    ]

    renderWithQuery(
      <InvestigationComposerModal
        open
        corpusId="corpus-1"
        activeSnapshotId="snap-2"
        participants={[]}
        items={mixedBasket}
        onUpdateItem={vi.fn()}
        onRemoveItem={vi.fn()}
        onClearBasket={vi.fn()}
        onClose={vi.fn()}
        onCreatedInvestigation={vi.fn()}
      />,
    )

    expect(screen.getByRole('alert')).toHaveTextContent(/смешаны реплики из разных снимков/i)
    expect(screen.getByRole('button', { name: /Опубликовать исследование/i })).toBeDisabled()
  })

  it('integrates GroupPortraitPanel + Evidence Basket in App and clears basket when switching corpus', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'corpus-1',
            name: 'Корпус 1',
            language: 'ru',
            is_validated_language: true,
            latest_snapshot_id: 'snap-1',
          },
          {
            id: 'corpus-2',
            name: 'Корпус 2',
            language: 'ru',
            is_validated_language: true,
            latest_snapshot_id: 'snap-2',
          },
        ])
      }
      if (url.includes('/workspace')) {
        const isTwo = url.includes('corpus-2')
        return jsonResponse({
          corpus: {
            id: isTwo ? 'corpus-2' : 'corpus-1',
            name: isTwo ? 'Корпус 2' : 'Корпус 1',
            language: 'ru',
            is_validated_language: true,
          },
          overview: {
            snapshot_id: isTwo ? 'snap-2' : 'snap-1',
            snapshot_manifest_hash: 'manifest-hash',
            message_count: 10,
            participant_count: 2,
          },
          messages: [],
          run: null,
        })
      }
      if (url.includes('/group-portrait')) {
        return jsonResponse(
          makeGroupPortrait({
            corpus_id: url.includes('corpus-2') ? 'corpus-2' : 'corpus-1',
            snapshot_id: url.includes('corpus-2') ? 'snap-2' : 'snap-1',
          }),
        )
      }
      if (url.includes('/live-claims')) {
        return jsonResponse({
          corpus_id: 'corpus-1',
          view_type: 'group',
          subject_id: null,
          lens: null,
          available_lenses: [],
          all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
          participants: [],
          items: [],
        })
      }
      if (url.includes('/observatory')) {
        return jsonResponse({ detail: 'not built' }, 404)
      }
      if (url.includes('/preflight')) {
        return jsonResponse({ status: 'ok', estimated_messages: 10 })
      }
      return jsonResponse({})
    })

    renderWithQuery(<App />)

    // Navigate to Group Overview ("Обзор") and pin a welcome turn into Evidence Basket
    const overviewNav = await screen.findByRole('button', { name: 'Обзор' })
    fireEvent.click(overviewNav)
    expect(await loadedPortrait()).toBeVisible()

    openRow('Первые реплики')
    const pinBtn = screen.getAllByRole('button', { name: /В доказательства/i })[0]
    fireEvent.click(pinBtn)
    expect(
      await screen.findByRole('button', { name: /Корзина доказательств \(1\)/i }),
    ).toBeVisible()

    // Switch to Corpus 2 -> basket pill disappears cleanly (no cross-corpus leakage)
    fireEvent.change(screen.getByLabelText('Корпус'), {
      target: { value: 'corpus-2' },
    })
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: /Корзина доказательств/i })).not.toBeInTheDocument()
    })
  })

  it('keeps GroupPortraitPanel split-date recovery and lens switcher accessible on error and zero live claims', async () => {
    const requestedUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      requestedUrls.push(url)
      if (url.includes('split_at=2025-01-99') || url.includes('split_at=2025-01-12')) {
        return jsonResponse({ detail: 'Invalid split_at date' }, 422)
      }
      return jsonResponse(makeGroupPortrait())
    })

    const onLensChange = vi.fn()
    renderWithQuery(
      <GroupPortraitPanel
        corpusId="corpus-1"
        snapshotId="snap-1"
        lens=""
        onLensChange={onLensChange}
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />,
    )

    expect(await loadedPortrait()).toBeVisible()
    // Lens switcher is accessible on Обзор even when live_claims.items is empty!
    fireEvent.click(screen.getByRole('button', { name: 'Культурная' }))
    expect(onLensChange).toHaveBeenCalledWith('cultural')

    // Trigger 422 error via split date -> Авто-середина reset button remains visible and recovers!
    fireEvent.change(screen.getByLabelText('Граница периодов'), {
      target: { value: '2025-01-12' },
    })
    expect(await screen.findByRole('alert')).toHaveTextContent(/Invalid split_at date/i)
    const resetBtn = screen.getByRole('button', { name: 'Авто-середина' })
    fireEvent.click(resetBtn)
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })
  })

  it('resumes partial-failure composer retries without duplicate EvidenceSet or InterpretationRevision and canonicalizes pair keys', async () => {
    let interpAttempts = 0
    let saveAttempts = 0
    const calls: Array<{ url: string; body: Record<string, unknown> }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      calls.push({ url, body })
      if (url.endsWith('/evidence-sets')) {
        return jsonResponse({ id: 'ev-reused' }, 201)
      }
      if (url.endsWith('/interpretations')) {
        interpAttempts += 1
        if (interpAttempts === 1) {
          return jsonResponse({ detail: 'Temporary interpretation error' }, 500)
        }
        return jsonResponse({ revision: { id: 'rev-reused', version: 1 } }, 201)
      }
      if (url.endsWith('/saved-investigations')) {
        saveAttempts += 1
        if (saveAttempts === 1) {
          return jsonResponse({ detail: 'Temporary save error' }, 500)
        }
        return jsonResponse({ id: 'inv-reused', title: body.title }, 201)
      }
      return jsonResponse({})
    })

    const onCreated = vi.fn()
    const onClose = vi.fn()
    const basket: EvidenceBasketItem[] = [
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1',
        message_id: 'm-1',
        revision_id: 'r-1',
        sender_name: 'Анна',
        sent_at: null,
        excerpt: 'Пример пары',
        role: 'support',
        rationale: 'Контекст пары',
      },
    ]

    renderWithQuery(
      <InvestigationComposerModal
        open
        corpusId="corpus-1"
        activeSnapshotId="snap-1"
        participants={[
          { id: 'p-boris', display_name: 'Борис' },
          { id: 'p-alice', display_name: 'Анна' },
        ]}
        items={basket}
        onUpdateItem={vi.fn()}
        onRemoveItem={vi.fn()}
        onClearBasket={vi.fn()}
        onClose={onClose}
        onCreatedInvestigation={onCreated}
      />,
    )

    // Pick pair placement with B < A lexicographically (p-boris as A, p-alice as B) -> must canonicalize to p-alice:p-boris!
    fireEvent.change(screen.getByLabelText('Название исследования'), {
      target: { value: 'Пара Борис и Анна' },
    })
    fireEvent.change(screen.getByLabelText('Исследовательский вопрос'), {
      target: { value: 'Как они ведут спор?' },
    })
    fireEvent.change(screen.getByLabelText('Раздел размещения'), {
      target: { value: 'pair' },
    })
    fireEvent.change(screen.getByLabelText('Вывод'), {
      target: { value: 'Сочетают несогласие с подробными уточнениями.' },
    })
    fireEvent.change(screen.getByLabelText('Границы применимости'), {
      target: { value: 'Снимок 1.' },
    })

    // Attempt 1: Step 1 succeeds, Step 2 fails
    fireEvent.click(screen.getByRole('button', { name: /Опубликовать исследование/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/Temporary interpretation error/i)

    // Attempt 2: Step 1 MUST NOT re-run; Step 2 succeeds with canonical p-alice:p-boris; Step 3 fails
    fireEvent.click(screen.getByRole('button', { name: /Опубликовать исследование/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/Temporary save error/i)

    // Attempt 3: Neither Step 1 nor Step 2 re-runs; Step 3 succeeds
    fireEvent.click(screen.getByRole('button', { name: /Опубликовать исследование/i }))
    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1))

    expect(calls.filter((c) => c.url.endsWith('/evidence-sets'))).toHaveLength(1)
    expect(calls.filter((c) => c.url.endsWith('/interpretations'))).toHaveLength(2)
    expect(calls.filter((c) => c.url.endsWith('/saved-investigations'))).toHaveLength(2)
    const interpCall = calls.find((c) => c.url.endsWith('/interpretations'))!
    expect(interpCall.body.subject_id).toBe('p-alice:p-boris')

    // Escape closes modal
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
  })

  it('distinguishes S1 vs S2 copies of the same unedited message in Evidence Basket and removes only the targeted snapshot copy', () => {
    const onRemoveItem = vi.fn()
    const conflictingCopies: EvidenceBasketItem[] = [
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-1111',
        message_id: 'm-same',
        revision_id: 'r-same',
        sender_name: 'Анна',
        sent_at: null,
        excerpt: 'Одинаковый текст',
        role: 'support',
        rationale: '',
      },
      {
        corpus_id: 'corpus-1',
        snapshot_id: 'snap-2222',
        message_id: 'm-same',
        revision_id: 'r-same',
        sender_name: 'Анна',
        sent_at: null,
        excerpt: 'Одинаковый текст',
        role: 'support',
        rationale: '',
      },
    ]

    renderWithQuery(
      <InvestigationComposerModal
        open
        corpusId="corpus-1"
        activeSnapshotId="snap-2222"
        participants={[]}
        items={conflictingCopies}
        onUpdateItem={vi.fn()}
        onRemoveItem={onRemoveItem}
        onClearBasket={vi.fn()}
        onClose={vi.fn()}
        onCreatedInvestigation={vi.fn()}
      />,
    )

    expect(screen.getByText('снимок snap-111')).toBeVisible()
    expect(screen.getByText('снимок snap-222')).toBeVisible()
    fireEvent.click(screen.getByLabelText('Убрать реплику m-same, снимок snap-111'))
    expect(onRemoveItem).toHaveBeenCalledWith('snap-1111', 'm-same', 'r-same')
  })

  it('loads participants via facetsQuery when opening Composer directly from Overview without prior search, and supports explicit period split date on ParticipantPortraitPanel', async () => {
    const fetchedUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      fetchedUrls.push(url)
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'corpus-1',
            name: 'Корпус 1',
            language: 'ru',
            is_validated_language: true,
            latest_snapshot_id: 'snap-1',
          },
        ])
      }
      if (url.includes('/workspace')) {
        return jsonResponse({
          corpus: { id: 'corpus-1', name: 'Корпус 1', language: 'ru', is_validated_language: true },
          overview: {
            snapshot_id: 'snap-1',
            snapshot_manifest_hash: 'manifest-hash',
            message_count: 10,
            participant_count: 2,
          },
          messages: [],
          run: null,
        })
      }
      if (url.includes('/archive-search/facets')) {
        return jsonResponse({
          corpus_id: 'corpus-1',
          snapshot_id: 'snap-1',
          participants: [{ id: 'p-alice', display_name: 'Анна', message_count: 5 }],
          conversations: [],
          min_sent_at: null,
          max_sent_at: null,
        })
      }
      if (url.includes('/group-portrait')) {
        return jsonResponse(makeGroupPortrait())
      }
      if (url.includes('/live-claims')) {
        return jsonResponse({
          corpus_id: 'corpus-1',
          view_type: 'group',
          subject_id: null,
          lens: null,
          available_lenses: [],
          all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
          participants: [],
          items: [],
        })
      }
      if (url.includes('/observatory')) {
        return jsonResponse({ detail: 'not built' }, 404)
      }
      return jsonResponse({})
    })

    renderWithQuery(<App />)
    fireEvent.click(await screen.findByRole('button', { name: 'Обзор' }))
    await loadedPortrait()
    fireEvent.click(screen.getAllByRole('button', { name: /В доказательства/i })[0])
    fireEvent.click(await screen.findByRole('button', { name: /Корзина доказательств \(1\)/i }))

    // Switch to participant placement -> facetsQuery fetches participants even without running search!
    fireEvent.change(screen.getByLabelText('Раздел размещения'), {
      target: { value: 'participant' },
    })
    expect(await screen.findByRole('option', { name: 'Анна' })).toBeInTheDocument()
    expect(fetchedUrls.some((u) => u.includes('/archive-search/facets'))).toBe(true)

    // Separately verify explicit period split date on ParticipantPortraitPanel
    cleanup()
    const compareUrls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url
      if (url.includes('/compare')) {
        compareUrls.push(url)
        return jsonResponse(makeSliceCompare('period'))
      }
      return jsonResponse(makeParticipantPortrait())
    })

    renderWithQuery(
      <ParticipantPortraitPanel
        corpusId="corpus-1"
        participantId="p-alice"
        snapshotId="snap-1"
        lens=""
        onOpenSourceAnchor={vi.fn()}
        onNavigatePlacement={vi.fn()}
      />,
    )
    await screen.findByText('Прочитать самому')
    fireEvent.click(screen.getByRole('button', { name: 'Раньше и позже' }))
    fireEvent.change(await screen.findByLabelText('Граница периодов'), {
      target: { value: '2025-01-10' },
    })
    await waitFor(() => {
      expect(
        compareUrls.some(
          (u) => u.includes('dimension=period') && u.includes('slice_a=2025-01-10T00%3A00%3A00Z'),
        ),
      ).toBe(true)
    })
  })
})
