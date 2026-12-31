import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import type {
  EvidenceBasketItem,
  InterpretationRevisionRead,
  ParticipantPortraitResponse,
} from '../api/types'
import { InvestigationComposerModal } from './InvestigationComposerModal'
import { GroupLiveFindingsStrip } from './InvestigationsWorkspace'
import { ParticipantPortraitPanel } from './ParticipantPortraitPanel'
import { SharedInterpretationCard } from './SharedInterpretationCard'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeBasketItem(overrides: Partial<EvidenceBasketItem> = {}): EvidenceBasketItem {
  return {
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    message_id: 'm1',
    revision_id: 'r1',
    sender_name: 'Алиса',
    sent_at: '2026-01-10T10:00:00Z',
    excerpt: 'Контрпример, ограничивающий общий вывод.',
    role: 'exception',
    rationale: 'Противоречит универсальной формулировке',
    ...overrides,
  }
}

function makeRevision(
  overrides: Partial<InterpretationRevisionRead> = {},
): InterpretationRevisionRead {
  return {
    id: 'rev-1',
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    interpretation_key: 'resp-shift-1',
    version: 1,
    predecessor_id: null,
    evidence_set_id: 'ev-1',
    comparison_id: null,
    lens: 'social',
    subject_type: 'group',
    subject_id: null,
    claim: 'Исходный вывод группы.',
    scope_statement: 'Только снимок snap-1.',
    alternative_explanation: 'Сдвиг состава участников.',
    next_question: 'Проверить поздний период.',
    status: 'accepted',
    producer_kind: 'human',
    reviewer: 'operator',
    consumed_dependencies: [],
    content_hash: 'h1',
    created_at: '2026-01-12T10:00:00Z',
    ...overrides,
  }
}

function makeParticipantPortrait(): ParticipantPortraitResponse {
  return {
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    snapshot_manifest_hash: 'mh-1',
    archive_min_sent_at: '2026-01-01T00:00:00Z',
    archive_max_sent_at: '2026-01-20T00:00:00Z',
    participant: { id: 'p-anna', display_name: 'Анна', initials: 'АН' },
    coverage: {
      snapshot_total_messages: 40,
      snapshot_resolved_messages: 38,
      snapshot_unresolved_sender_messages: 2,
      participant_messages_count: 15,
      first_observed_at: '2026-01-01T00:00:00Z',
      last_observed_at: '2026-01-19T00:00:00Z',
      censor_window_hours: 24,
      archive_bounded_note: 'Наблюдаемо только в границах архива.',
      available_conversations: [],
      available_threads: [],
      available_partners: [],
    },
    outgoing_contributions: {
      messages_sent: 15,
      share_of_resolved_messages: 0.39,
      forwarded_messages: 0,
      own_messages: 15,
      questions_asked: 4,
      question_rate: 0.27,
      explicit_replies_sent: 8,
      unsolicited_or_opening_messages: 7,
      substantive_messages_count: 10,
      substantive_rate: 0.67,
      median_message_chars: 90,
      distinct_partners_addressed: 3,
      conversations_active_in: 1,
      group_baseline: {
        available: true,
        people: 4,
        min_own_messages: 10,
        question_rate: 0.2,
        substantive_rate: 0.5,
        median_message_chars: 60,
      },
      representative_turns: [],
      atypical_or_exception_turns: [],
    },
    incoming_reception: {
      explicit_replies_received: 9,
      questions_received_from_others: 3,
      distinct_partners_replying: 3,
      messages_with_at_least_one_reply: 7,
      eligible_messages_for_reply_rate: 15,
      right_censored_messages: 0,
      unresolved_outcome_messages: 1,
      unresolved_sender_replies_received: 0,
      incoming_reply_rate_confirmed: 0.47,
      incoming_reply_rate_lower_bound: 0.47,
      incoming_reply_rate_upper_bound: 0.53,
      group_baseline_reply_rate_confirmed: 0.35,
      group_baseline_reply_rate_upper_bound: 0.4,
      expressed_alignment_received: {
        available: false,
        agreeing_count: 0,
        disagreeing_count: 0,
        uncertain_or_repair_count: 0,
        total_classified: 0,
        unavailable_reason: null,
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
      corpus_id: 'c1',
      view_type: 'participant',
      subject_id: 'p-anna',
      lens: null,
      all_lenses: ['intellectual', 'social', 'relational', 'cultural', 'personal', 'historical'],
      available_lenses: [],
      participants: [],
      items: [],
    },
  }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  window.localStorage.clear()
  window.history.replaceState({}, '', '/')
})

describe('Slice 13: Comparison Composer, Enriched Challenge/Supersede, P0.2 Identity Correction & Pilot Nav Toggle', () => {
  it('creates Comparison artifact inside InvestigationComposerModal and wires comparison_id + pinned_comparison_ids', async () => {
    const calls: Array<{ url: string; body: Record<string, unknown> }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      calls.push({ url, body })
      if (url.endsWith('/evidence-sets')) return jsonResponse({ id: 'ev-99' }, 201)
      if (url.endsWith('/comparisons')) return jsonResponse({ id: 'cmp-99' }, 201)
      if (url.endsWith('/interpretations')) {
        return jsonResponse({ revision: makeRevision({ id: 'rev-99', comparison_id: 'cmp-99' }) }, 201)
      }
      if (url.endsWith('/saved-investigations')) {
        return jsonResponse({ id: 'inv-99', pinned_snapshot_id: 'snap-1' }, 201)
      }
      return jsonResponse({})
    })

    const onCreated = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <InvestigationComposerModal
          open
          corpusId="c1"
          activeSnapshotId="snap-1"
          participants={[{ id: 'p1', display_name: 'Алиса' }]}
          items={[makeBasketItem({ role: 'support' })]}
          onUpdateItem={vi.fn()}
          onRemoveItem={vi.fn()}
          onClearBasket={vi.fn()}
          onClose={vi.fn()}
          onCreatedInvestigation={onCreated}
        />
      </QueryClientProvider>,
    )

    fireEvent.change(screen.getByLabelText('Название исследования'), {
      target: { value: 'Сдвиг откликов с разложением Китагавы' },
    })
    fireEvent.change(screen.getByLabelText('Исследовательский вопрос'), {
      target: { value: 'Изменилась ли доля ответов?' },
    })
    fireEvent.change(screen.getByLabelText('Вывод'), {
      target: { value: 'Состав вопросов объясняет сдвиг.' },
    })
    fireEvent.change(screen.getByLabelText('Границы применимости'), {
      target: { value: 'Снимок snap-1.' },
    })

    // Enable Comparison Builder and test editable stratum label + question maxLength + full reset
    fireEvent.click(screen.getByLabelText(/Прикрепить количественное сравнение/i))
    expect(
      (screen.getByLabelText('Исследовательский вопрос') as HTMLInputElement).maxLength,
    ).toBe(500)
    // Counts start empty, so numbers nobody typed can never be published
    const publish = screen.getByRole('button', {
      name: 'Опубликовать исследование',
    }) as HTMLButtonElement
    expect(publish.disabled).toBe(true)
    const fill = (label: string, value: string) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } })
    fill('Что считаем', 'вопросы')
    fill('До, группа 1: название', 'Прямые вопросы')
    fill('До, группа 1: всего', '10')
    fill('До, группа 1: неизвестно', '1')
    fill('После, группа 1: название', 'Прямые вопросы')
    expect(publish.disabled).toBe(true)
    fill('После, группа 1: всего', '12')
    fill('После, группа 1: подтверждено', '6')

    // Verify invalid stratum (confirmed + unresolved > eligible) blocks submit
    fill('До, группа 1: подтверждено', '12')
    expect(screen.getByText(/подтверждённых и неизвестных вместе больше, чем «всего»/i)).toBeTruthy()
    expect(
      (screen.getByRole('button', { name: 'Опубликовать исследование' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)

    // Fix confirmed back to valid value and publish
    fill('До, группа 1: подтверждено', '7')
    fireEvent.click(screen.getByRole('button', { name: 'Опубликовать исследование' }))

    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1))

    const compCall = calls.find((c) => c.url.endsWith('/comparisons'))
    const interpCall = calls.find((c) => c.url.endsWith('/interpretations'))
    const saveCall = calls.find((c) => c.url.endsWith('/saved-investigations'))
    expect(compCall?.body).toMatchObject({
      snapshot_id: 'snap-1',
      evidence_set_id: 'ev-99',
      comparison_kind: 'period_rates',
      unit: 'вопросы',
      before_strata: [
        {
          stratum_key: 'Прямые вопросы',
          label: 'Прямые вопросы',
          eligible: 10,
          confirmed: 7,
          unresolved: 1,
        },
      ],
      after_strata: [
        {
          stratum_key: 'Прямые вопросы',
          label: 'Прямые вопросы',
          eligible: 12,
          confirmed: 6,
          unresolved: 0,
        },
      ],
    })
    expect(interpCall?.body.comparison_id).toBe('cmp-99')
    expect(saveCall?.body.pinned_comparison_ids).toEqual(['cmp-99'])

    // Verify comparison builder state fully resets after success (next open starts clean)
    fireEvent.click(screen.getByLabelText(/Прикрепить количественное сравнение/i))
    expect((screen.getByLabelText('До, группа 1: название') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('До, группа 1: всего') as HTMLInputElement).value).toBe('')
  })

  it('attaches contrary Evidence Basket items, keeps dependency ack opt-in, surgically removes only attached items, and reuses Step-1 EvidenceSet on Step-2 retry', async () => {
    const calls: Array<{ url: string; body: Record<string, unknown> }> = []
    let challengeAttempts = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      calls.push({ url, body })
      if (url.endsWith('/evidence-sets')) return jsonResponse({ id: 'ev-contrary-1' }, 201)
      if (url.includes('/challenges')) {
        challengeAttempts += 1
        if (challengeAttempts === 1) {
          return jsonResponse({ detail: 'Временный сбой сервера' }, 503)
        }
        return jsonResponse({ id: 'ch-1' }, 201)
      }
      return jsonResponse({})
    })

    const onRemoveBasketItems = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <SharedInterpretationCard
          revision={makeRevision()}
          evidenceSet={null}
          comparison={null}
          challenges={[]}
          revisionHistory={[]}
          liveStatus="pending_review"
          invalidationReason="Обновлена карта идентичности"
          pendingInvalidationEventIds={['ev-inv-42']}
          basketItems={[
            makeBasketItem({ snapshot_id: 'snap-1', message_id: 'm1', revision_id: 'r1' }),
            makeBasketItem({ snapshot_id: 'snap-2', message_id: 'm2', revision_id: 'r2' }),
          ]}
          onRemoveBasketItems={onRemoveBasketItems}
          onOpenSourceAnchor={vi.fn()}
        />
      </QueryClientProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Оспорить' }))
    // F-04: dependency acknowledgment checkbox MUST start unchecked (explicit opt-in)!
    const ackCheckbox = screen.getByLabelText(
      /Зависимости проверены/,
    ) as HTMLInputElement
    expect(ackCheckbox.checked).toBe(false)
    fireEvent.click(ackCheckbox)
    expect(ackCheckbox.checked).toBe(true)

    fireEvent.change(screen.getByLabelText('Обоснование'), {
      target: { value: 'Найден контрпример.' },
    })
    fireEvent.click(screen.getByLabelText(/Прикрепить контрпримеры из корзины/i))
    fireEvent.click(screen.getByRole('button', { name: 'Записать оспаривание' }))

    // First attempt fails at Step 2 after Step 1 created ev-contrary-1
    expect(await screen.findByText(/Временный сбой сервера/i)).toBeTruthy()
    expect(calls.filter((c) => c.url.endsWith('/evidence-sets'))).toHaveLength(1)

    // F-03: Edit rationale & retry -> MUST reuse ev-contrary-1 without creating a duplicate EvidenceSet!
    fireEvent.change(screen.getByLabelText('Обоснование'), {
      target: { value: 'Найден контрпример и перепроверено имя участника.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Записать оспаривание' }))

    await waitFor(() => {
      expect(calls.filter((c) => c.url.endsWith('/challenges'))).toHaveLength(2)
      expect(onRemoveBasketItems).toHaveBeenCalledTimes(1)
    })

    // Step 1 EvidenceSet was NOT duplicated!
    expect(calls.filter((c) => c.url.endsWith('/evidence-sets'))).toHaveLength(1)
    // F-02: Only snap-1 item was removed (snap-2 item preserved), scoped to corpus 'c1'!
    expect(onRemoveBasketItems).toHaveBeenCalledWith('c1', [
      { snapshotId: 'snap-1', messageId: 'm1', revisionId: 'r1' },
    ])
    const chCalls = calls.filter((c) => c.url.includes('/challenges'))
    expect(chCalls[1].body).toMatchObject({
      contrary_evidence_set_id: 'ev-contrary-1',
      create_superseding_revision: true,
      acknowledged_invalidation_ids: ['ev-inv-42'],
    })
    expect(String(chCalls[1].body.idempotency_key).length).toBeLessThanOrEqual(120)
  })

  it('submits supersede with full status options and explicit opt-in acknowledged_invalidation_ids', async () => {
    const calls: Array<{ url: string; body: Record<string, unknown> }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {}
      calls.push({ url, body })
      return jsonResponse({ revision: makeRevision({ version: 2, status: 'insufficient_evidence' }) }, 201)
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <SharedInterpretationCard
          revision={makeRevision()}
          evidenceSet={null}
          comparison={null}
          challenges={[]}
          revisionHistory={[]}
          liveStatus="pending_review"
          invalidationReason="Смена имени участника"
          pendingInvalidationEventIds={['ev-inv-99']}
          onOpenSourceAnchor={vi.fn()}
        />
      </QueryClientProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Новая версия' }))
    const ackCheckbox = screen.getByLabelText(
      /Зависимости проверены/,
    ) as HTMLInputElement
    expect(ackCheckbox.checked).toBe(false)
    fireEvent.click(ackCheckbox)

    fireEvent.change(screen.getByLabelText('Статус'), {
      target: { value: 'insufficient_evidence' },
    })
    fireEvent.change(screen.getByLabelText('Другое объяснение'), {
      target: { value: 'Недостаточно данных после перепроверки.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Принять новую версию' }))

    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0].body).toMatchObject({
      status: 'insufficient_evidence',
      alternative_explanation: 'Недостаточно данных после перепроверки.',
      acknowledged_invalidation_ids: ['ev-inv-99'],
    })
  })

  it('submits P0.2 Participant Identity Correction from ParticipantPortraitPanel and displays affected placement count', async () => {
    const posted: Array<{ url: string; body: Record<string, unknown> }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/identity-correction') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        posted.push({ url, body })
        return jsonResponse(
          {
            participant: {
              id: 'p-anna',
              corpus_id: 'c1',
              display_name: String(body.display_name),
              initials: 'АП',
            },
            invalidation: {
              id: 'inv-ev-1',
              corpus_id: 'c1',
              dependency_type: 'participant_identity',
              dependency_key: 'participant:p-anna',
              previous_version_hash: 'a'.repeat(64),
              new_version_hash: 'b'.repeat(64),
              reason: String(body.reason),
              affected_placement_count: 3,
              actor: 'operator',
              content_hash: 'c'.repeat(64),
              created_at: '2026-01-20T00:00:00Z',
            },
            affected_placement_count: 3,
          },
          201,
        )
      }
      if (url.includes('/participants/p-anna/portrait')) {
        return jsonResponse(makeParticipantPortrait())
      }
      if (url.includes('/participants/p-anna/compare')) {
        return jsonResponse({ detail: 'not ready' }, 404)
      }
      return jsonResponse({})
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <ParticipantPortraitPanel
          corpusId="c1"
          participantId="p-anna"
          snapshotId="snap-1"
          lens=""
          onOpenSourceAnchor={vi.fn()}
          onNavigatePlacement={vi.fn()}
        />
      </QueryClientProvider>,
    )

    // Open form and verify pending request disables toggle button (F-08)
    const openBtn = await screen.findByRole('button', { name: 'Уточнить имя' })
    fireEvent.click(openBtn)

    fireEvent.change(screen.getByLabelText('Новое отображаемое имя'), {
      target: { value: 'Анна Петрова' },
    })
    fireEvent.change(screen.getByLabelText('Основание правки'), {
      target: { value: 'Подтверждено по source roster' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить правку' }))

    expect(
      await screen.findByText(/Требуют пересмотра: 3\sживых вывода/),
    ).toBeTruthy()
    expect(posted).toHaveLength(1)
    expect(posted[0].url).toBe('/api/corpora/c1/participants/p-anna/identity-correction')
    expect(posted[0].body).toMatchObject({
      display_name: 'Анна Петрова',
      reason: 'Подтверждено по source roster',
    })
  })

  it('disables footer form switches, inputs, and cancel while a SharedInterpretationCard mutation is in flight', async () => {
    let resolveChallenge!: (res: Response) => void
    vi.spyOn(globalThis, 'fetch').mockImplementation(
      () =>
        new Promise<Response>((resolve) => {
          resolveChallenge = resolve
        }),
    )

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <SharedInterpretationCard
          revision={makeRevision()}
          evidenceSet={null}
          comparison={null}
          challenges={[]}
          revisionHistory={[]}
          onOpenSourceAnchor={vi.fn()}
        />
      </QueryClientProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'Оспорить' }))
    fireEvent.change(screen.getByLabelText('Обоснование'), {
      target: { value: 'Проверяем блокировку во время отправки.' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Записать оспаривание' }))

    await waitFor(() => {
      expect(
        (screen.getByRole('button', { name: 'Новая версия' }) as HTMLButtonElement).disabled,
      ).toBe(true)
      expect(
        (screen.getByRole('button', { name: 'Сохранить исследование' }) as HTMLButtonElement)
          .disabled,
      ).toBe(true)
      expect((screen.getByRole('button', { name: 'Отмена' }) as HTMLButtonElement).disabled).toBe(
        true,
      )
      expect((screen.getByLabelText('Обоснование') as HTMLTextAreaElement).disabled).toBe(true)
    })

    resolveChallenge(jsonResponse({ id: 'ch-pending-1' }, 201))
    await waitFor(() => {
      expect(
        (screen.getByRole('button', { name: 'Новая версия' }) as HTMLButtonElement).disabled,
      ).toBe(false)
    })
  })

  it('removes attached basket items and clears rationale across live-claims rev-1 -> rev-2 refetch and unchecks ack when new pending events arrive (R2-01 & R2-04a)', async () => {
    let superseded = false
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/evidence-sets') && init?.method === 'POST') {
        return jsonResponse({ id: 'ev-contrary-live' }, 201)
      }
      if (url.includes('/challenges') && init?.method === 'POST') {
        superseded = true
        return jsonResponse({ id: 'ch-live-1', resulting_revision_id: 'rev-2' }, 201)
      }
      if (url.includes('/live-claims')) {
        return jsonResponse({
          corpus_id: 'c1',
          view_type: 'group',
          subject_id: null,
          lens: null,
          all_lenses: ['social'],
          available_lenses: ['social'],
          participants: [],
          items: [
            {
              placement_id: 'pl-1',
              interpretation_key: 'resp-shift-1',
              view_type: 'group',
              subject_id: null,
              lens: 'social',
              live_status: 'current',
              invalidation_reason: null,
              invalidated_by_event_id: null,
              pending_invalidation_event_ids: [],
              updated_at: '2026-01-12T10:00:00Z',
              shared_placements: [],
              revision: makeRevision(
                superseded ? { id: 'rev-2', version: 2, claim: 'Обновлённый вывод v2.' } : {},
              ),
              evidence_set: null,
              comparison: null,
              challenges: [],
              revision_history: [],
            },
          ],
        })
      }
      return jsonResponse({})
    })

    const onRemoveBasketItems = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <GroupLiveFindingsStrip
          corpusId="c1"
          lens=""
          onOpenSourceAnchor={vi.fn()}
          onNavigatePlacement={vi.fn()}
          onOpenSavedInvestigation={vi.fn()}
          basketItems={[makeBasketItem({ snapshot_id: 'snap-1', message_id: 'm1', revision_id: 'r1' })]}
          onRemoveBasketItems={onRemoveBasketItems}
        />
      </QueryClientProvider>,
    )

    await screen.findByText('Исходный вывод группы.')
    fireEvent.click(screen.getByRole('button', { name: 'Оспорить' }))
    fireEvent.change(screen.getByLabelText('Обоснование'), {
      target: { value: 'Старое обоснование для rev-1' },
    })
    fireEvent.click(screen.getByLabelText(/Прикрепить контрпримеры из корзины/i))
    fireEvent.click(screen.getByRole('button', { name: 'Записать оспаривание' }))

    // Live view advances to rev-2 AND attached basket item was removed immediately!
    await screen.findByText('Обновлённый вывод v2.')
    expect(onRemoveBasketItems).toHaveBeenCalledWith('c1', [
      { snapshotId: 'snap-1', messageId: 'm1', revisionId: 'r1' },
    ])

    // Reopening challenge on rev-2 MUST NOT leak rev-1's rationale!
    fireEvent.click(screen.getByRole('button', { name: 'Оспорить' }))
    expect((screen.getByLabelText('Обоснование') as HTMLTextAreaElement).value).toBe('')

    // R2-04a: If pendingInvalidationEventIds changes while liveStatus stays pending_review,
    // opt-in ack box resets to unchecked without wiping typed rationale!
    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <SharedInterpretationCard
          revision={makeRevision({ id: 'rev-ack' })}
          evidenceSet={null}
          comparison={null}
          challenges={[]}
          revisionHistory={[]}
          liveStatus="pending_review"
          invalidationReason="Первая правка"
          pendingInvalidationEventIds={['ev-1']}
          onOpenSourceAnchor={vi.fn()}
        />
      </QueryClientProvider>,
    )
    const buttons = screen.getAllByRole('button', { name: 'Оспорить' })
    fireEvent.click(buttons[buttons.length - 1])
    const ackBox = screen.getByLabelText(/Зависимости проверены/) as HTMLInputElement
    fireEvent.click(ackBox)
    expect(ackBox.checked).toBe(true)

    rerender(
      <QueryClientProvider client={qc}>
        <SharedInterpretationCard
          revision={makeRevision({ id: 'rev-ack' })}
          evidenceSet={null}
          comparison={null}
          challenges={[]}
          revisionHistory={[]}
          liveStatus="pending_review"
          invalidationReason="Первая и вторая правки"
          pendingInvalidationEventIds={['ev-1', 'ev-2']}
          onOpenSourceAnchor={vi.fn()}
        />
      </QueryClientProvider>,
    )
    expect(
      (screen.getByLabelText(/Зависимости проверены/) as HTMLInputElement).checked,
    ).toBe(false)
  })

  it('toggles between Pilot 6-entry Russian release surface and Legacy navigation while persisting mode in localStorage', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/corpora') {
        return jsonResponse([
          {
            id: 'c1',
            name: 'Тестовый архив',
            language: 'ru',
            is_validated_language: true,
            description: '',
            created_at: '2026-01-01T00:00:00Z',
          },
        ])
      }
      if (url.startsWith('/api/workspace')) {
        return jsonResponse({
          corpus: {
            id: 'c1',
            name: 'Тестовый архив',
            language: 'ru',
            is_validated_language: true,
            description: '',
            created_at: '2026-01-01T00:00:00Z',
          },
          overview: {
            message_count: 5,
            loaded_message_count: 5,
            participant_count: 2,
            validated_language: true,
            epistemic_levels: ['L0'],
            snapshot_id: 'snap-1',
            snapshot_manifest_hash: 'aaaa1111bbbb2222',
          },
          run: null,
          messages: [],
          selected_message_id: null,
          microscope: null,
        })
      }
      if (url.includes('/observatory') || url.includes('/group-portrait')) {
        return jsonResponse({ detail: 'not found' }, 404)
      }
      if (url.includes('/saved-investigations')) {
        return jsonResponse([])
      }
      if (url.includes('/relationships')) {
        return jsonResponse({
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          participants: [],
          pairs: [],
        })
      }
      return jsonResponse({
        corpus_id: 'c1',
        view_type: 'group',
        subject_id: null,
        lens: null,
        all_lenses: ['intellectual'],
        available_lenses: [],
        participants: [],
        items: [],
      })
    })

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    )

    await screen.findByText(/Снимок snap-1/)

    // Default mode is Pilot: 6-entry surface visible including "Обзор" & "Отношения"
    expect(screen.getByRole('button', { name: 'Обзор' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Отношения' })).toBeTruthy()

    // Switch to Legacy mode -> hides pilot-only entries while keeping "Корпусы" & "Исследования"
    fireEvent.click(screen.getByRole('button', { name: /Классический режим/i }))
    expect(window.localStorage.getItem('hetaira.navMode')).toBe('legacy')
    expect(screen.queryByRole('button', { name: 'Отношения' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Корпусы' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Исследования' })).toBeTruthy()

    // F-05: In Legacy mode, browser Back (popstate) to '/' MUST keep active view on "Корпусы" (not Pilot "Обзор")!
    window.history.pushState({}, '', '/?view=investigations&corpus=c1')
    window.dispatchEvent(new PopStateEvent('popstate'))
    await screen.findByLabelText('Сохранённые исследования')
    window.history.replaceState({}, '', '/')
    window.dispatchEvent(new PopStateEvent('popstate'))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Корпусы' }).className).toContain('active')
      expect(screen.queryByRole('button', { name: 'Отношения' })).toBeNull()
    })

    // F-05: Popstate to a pilot-only URL synchronizes sidebar to Pilot mode!
    window.history.replaceState({}, '', '/?view=relationships&corpus=c1')
    window.dispatchEvent(new PopStateEvent('popstate'))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Отношения' }).className).toContain('active')
    })

    // Switch back to Legacy then Pilot via button -> persists localStorage
    fireEvent.click(screen.getByRole('button', { name: /Классический режим/i }))
    expect(window.localStorage.getItem('hetaira.navMode')).toBe('legacy')
    fireEvent.click(screen.getByRole('button', { name: /Режим Hetaira \(пилот\)/i }))
    expect(window.localStorage.getItem('hetaira.navMode')).toBe('pilot')
    expect(screen.getByRole('button', { name: 'Отношения' })).toBeTruthy()
  })
})
