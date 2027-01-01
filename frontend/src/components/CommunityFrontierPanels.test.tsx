import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { CommunityFrontierPanels } from './CommunityFrontierPanels'

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('CommunityFrontierPanels', () => {
  it('posts a CPIE disambiguation confirm action and shows the auto-bind disabled badge', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/cpie/disambiguation-queue/q-1/resolve') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        expect(body).toMatchObject({
          snapshot_id: 'snap-1',
          kind: 'member',
          target_id: 'p-9',
        })
        return json({ id: 'q-1', status: 'decided', decided_kind: 'member' })
      }
      if (url.includes('/cpie/disambiguation-queue')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'q-1',
              surface_nfc: 'Саша',
              speaker_id: 'p-2',
              mention_count: 4,
              entropy: 0.61,
              leverage: 2.4,
              status: 'open',
              decided_kind: null,
              decided_target_id: null,
            },
          ],
        })
      }
      if (url.includes('/cpie/alias-discoveries')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'al-1',
              surface_nfc: 'Саня',
              proposed_participant_id: 'p-9',
              miner: 'vocative',
              day_count: 3,
              status: 'pending',
            },
          ],
        })
      }
      if (url.includes('/cpie/merge-candidates')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'mg-1',
              participant_a_id: 'p-1',
              participant_b_id: 'p-3',
              score: 0.7,
              status: 'pending',
            },
          ],
        })
      }
      if (url.includes('/cpie/nil-clusters')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [{ id: 'nil-1', nil_kind: 'external', label_nfc: 'мама Саша', speaker_id: 'p-2' }],
        })
      }
      return json({ items: [] })
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    await waitFor(() => {
      expect(screen.getByText('Саша')).toBeTruthy()
    })
    expect((document.body.textContent ?? '').includes('автосвязывание отключено')).toBe(true)
    fireEvent.change(
      screen.getByLabelText('Идентификатор участника для подтверждения: Саша (q-1)'),
      {
        target: { value: 'p-9' },
      },
    )
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/cpie/disambiguation-queue/q-1/resolve') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
  })

  it('confirms a CPIE target from the corpus roster when participants are listed', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/participants') && url.includes('snapshot_id=snap-1')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          participants: [
            {
              id: 'p-9',
              display_name: 'Саша К.',
              initials: 'С',
              snapshot_message_count: 5,
              linked_accounts_count: 1,
              live_claim_count: 0,
            },
          ],
        })
      }
      if (url.includes('/cpie/disambiguation-queue/q-1/resolve') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        expect(body).toMatchObject({
          snapshot_id: 'snap-1',
          kind: 'member',
          target_id: 'p-9',
        })
        return json({ id: 'q-1', status: 'decided', decided_kind: 'member' })
      }
      if (url.includes('/cpie/disambiguation-queue')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'q-1',
              surface_nfc: 'Саша',
              speaker_id: 'p-2',
              mention_count: 4,
              entropy: 0.61,
              leverage: 2.4,
              status: 'open',
              decided_kind: null,
              decided_target_id: null,
            },
          ],
        })
      }
      return json({ items: [] })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    const picker = await waitFor(() => {
      const control = screen.getByLabelText(
        'Идентификатор участника для подтверждения: Саша (q-1)',
      )
      expect(control.tagName).toBe('SELECT')
      return control
    })
    fireEvent.change(picker, { target: { value: 'p-9' } })
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/cpie/disambiguation-queue/q-1/resolve') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
  })

  it('shows multiplex L3/L5 unavailable honesty and never prints брокер', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/multiplex/edges')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            items: [
              {
                id: 'e1',
                src_id: 'p-1',
                dst_id: 'p-2',
                layer: 'reply',
                weight: 4,
                n_events: 4,
                n_days: 3,
                unresolved_mass: 0,
                sign: null,
                sign_basis: null,
                state: 'shown',
              },
            ],
          })
        }
        if (url.includes('/multiplex/role-signatures')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            items: [
              {
                id: 's1',
                participant_id: 'p-1',
                signature_key: 'multiplex_degree',
                value: 3,
                low: 3,
                high: 3,
                days: 12,
                state: 'shown',
                evidence: { dated: true },
                counter: {},
              },
            ],
          })
        }
        return json({ items: [] })
      }),
    )

    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: 'Многослойный граф' })).toBeTruthy()
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Многослойный граф' }))
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /L3 семантика реакций/ })).toBeTruthy()
    })
    const text = document.body.textContent ?? ''
    expect(text).toContain('недоступно')
    expect(text.includes('unavailable')).toBe(false)
    expect(text).toContain('L5 жёстко калиброванная позиция')
    expect(text.includes('брокер')).toBe(false)
    expect(text.includes('лидер')).toBe(false)
  })

  it('renders culture ITS cards with descriptive wording and no causal claim', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/culture/lineages')) {
          return json({
            corpus_id: 'corp-1',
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
        if (url.includes('/culture/lore')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            items: [
              {
                id: 'lore-1',
                message_id: 'm-8',
                revision_id: 'r-8',
                talk_id: 't-1',
                lore_score: 8,
                backref_count: 3,
                state: 'shown',
                evidence: {},
              },
            ],
          })
        }
        if (url.includes('/culture/norm-its')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            items: [
              {
                id: 'ev-1',
                talk_id: 't-2',
                t0_day: 20,
                pattern_hits: 4,
                speaker_count: 3,
                behaviour_key: 'norm_talk',
                state: 'shown',
                visible_speakers: ['p-1'],
                causal_claim: false,
                wording: 'после этого разговора доля таких реплик изменилась рядом по времени',
                competing_explanations: ['holiday', 'newcomer_wave'],
                its: {
                  beta_pre_slope: 0.01,
                  beta_level: 0.12,
                  beta_slope: -0.02,
                  se_pre_slope: 0.01,
                  se_level: 0.04,
                  se_slope: 0.02,
                  low: 0.04,
                  high: 0.2,
                  low_slope: -0.06,
                  high_slope: 0.01,
                  placebo_p: 0.31,
                  kitagawa_within: 0.1,
                  kitagawa_mix: 0.02,
                  manski_low: -0.1,
                  manski_high: 0.3,
                  matched_cohort_delta: 0.05,
                  missingness: {},
                  state: 'shown',
                },
              },
            ],
          })
        }
        return json({ items: [] })
      }),
    )

    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    fireEvent.click(screen.getByRole('tab', { name: 'Культура и нормы' }))
    await waitFor(() => {
      expect(
        (document.body.textContent ?? '').includes(
          'после этого разговора доля таких реплик изменилась рядом по времени',
        ),
      ).toBe(true)
    })
    const text = document.body.textContent ?? ''
    expect(text).toContain('β1')
    expect(text).toContain('β2')
    expect(text).toContain('β3')
    expect(text).toContain('плацебо p=')
    expect(text).toContain('описательная динамика, без причинных выводов')
    expect(text).toContain('пропуски {}')
    expect(text.includes('causal_claim=false')).toBe(false)
    expect(text).toContain('Kitagawa внутри страт 0.1')
    expect(text).toContain('смесь 0.02')
    expect(text).toContain('Manski -0.1–0.3')
    expect(text.includes('чат принял правило')).toBe(false)
    expect(text).toContain('ну такое')
    expect(text).toContain('m-8 / r-8')
  })

  it('opens culture citations with a full SourceDeepLink and disables them without a handler', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/culture/lineages')) {
          return json({
            corpus_id: 'corp-1',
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
        if (url.includes('/culture/lore')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            items: [
              {
                id: 'lore-1',
                message_id: 'm-8',
                revision_id: 'r-8',
                talk_id: 't-1',
                lore_score: 8,
                backref_count: 3,
                state: 'shown',
                evidence: {},
              },
            ],
          })
        }
        return json({ items: [] })
      }),
    )

    const onOpenSourceAnchor = vi.fn()
    const withHandler = renderWithQuery(
      <CommunityFrontierPanels
        corpusId="corp-1"
        snapshotId="snap-1"
        onOpenSourceAnchor={onOpenSourceAnchor}
      />,
    )
    fireEvent.click(screen.getByRole('tab', { name: 'Культура и нормы' }))
    const lineageButton = await screen.findByRole('button', { name: 'm-9 / r-9' })
    fireEvent.click(lineageButton)
    expect(onOpenSourceAnchor).toHaveBeenCalledWith({
      corpusId: 'corp-1',
      snapshotId: 'snap-1',
      messageId: 'm-9',
      revisionId: 'r-9',
      startCodepoint: 0,
      endCodepoint: 7,
    })
    fireEvent.click(screen.getByRole('button', { name: 'm-8 / r-8' }))
    expect(onOpenSourceAnchor).toHaveBeenLastCalledWith({
      corpusId: 'corp-1',
      snapshotId: 'snap-1',
      messageId: 'm-8',
      revisionId: 'r-8',
    })
    withHandler.unmount()

    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    fireEvent.click(screen.getByRole('tab', { name: 'Культура и нормы' }))
    const disabled = await screen.findByRole('button', { name: /m-9 \/ r-9/ })
    expect(disabled).toHaveProperty('disabled', true)
    expect(disabled.getAttribute('title') ?? '').toContain('переход к источнику')
  })

  it('does not fire snapshot queries when snapshotId is empty', async () => {
    const fetchMock = vi.fn(async () => json({ items: [] }))
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="" />)
    await waitFor(() => {
      expect(
        (document.body.textContent ?? '').includes(
          'Снимок не выбран: запросы методов сообщества не отправляются.',
        ),
      ).toBe(true)
    })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('starts CPIE, multiplex, and culture runs from Russian buttons', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/cpie/runs') && init?.method === 'POST') {
        return json({ id: 'cpie-1', status: 'completed' })
      }
      if (url.includes('/multiplex/runs') && init?.method === 'POST') {
        return json({ id: 'mx-1', status: 'completed' })
      }
      if (url.includes('/culture/runs') && init?.method === 'POST') {
        return json({ id: 'cu-1', status: 'completed' })
      }
      return json({ items: [] })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Рассчитать CPIE' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/cpie/runs') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Многослойный граф' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Рассчитать мультиплекс' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/multiplex/runs') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Культура и нормы' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Рассчитать культуру и нормы' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/culture/runs') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
  })

  function stubCpieReviewLists(options?: {
    aliasStatus?: string
    mergeStatus?: string
    aliasResolve?: (action: string) => Response | Promise<Response>
    mergeResolve?: (action: string) => Response | Promise<Response>
  }) {
    return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/cpie/aliases/al-1/resolve') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { action: string }
        if (options?.aliasResolve) return options.aliasResolve(body.action)
        return json({
          corpus_id: 'corp-1',
          id: 'al-1',
          status: body.action === 'confirm' ? 'confirmed' : 'rejected',
          surface_nfc: 'Саня',
          kind: 'alias',
        })
      }
      if (url.includes('/cpie/merges/mg-1/resolve') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as { action: string }
        if (options?.mergeResolve) return options.mergeResolve(body.action)
        return json({
          corpus_id: 'corp-1',
          id: 'mg-1',
          status: body.action === 'confirm' ? 'confirmed' : 'rejected',
          kind: 'merge',
        })
      }
      if (url.includes('/cpie/alias-discoveries')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'al-1',
              surface_nfc: 'Саня',
              proposed_participant_id: 'p-9',
              miner: 'vocative',
              day_count: 3,
              status: options?.aliasStatus ?? 'pending',
            },
          ],
        })
      }
      if (url.includes('/cpie/merge-candidates')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          items: [
            {
              id: 'mg-1',
              participant_a_id: 'p-1',
              participant_b_id: 'p-3',
              score: 0.7,
              status: options?.mergeStatus ?? 'proposed',
            },
          ],
        })
      }
      if (url.includes('/cpie/disambiguation-queue') || url.includes('/cpie/nil-clusters')) {
        return json({ corpus_id: 'corp-1', snapshot_id: 'snap-1', items: [] })
      }
      return json({ items: [] })
    })
  }

  it('confirms and rejects pending alias discoveries with Russian status badges', async () => {
    const fetchMock = stubCpieReviewLists()
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    expect(await screen.findByText(/Саня/)).toBeTruthy()
    expect((document.body.textContent ?? '').includes('ожидает решения')).toBe(true)
    expect((document.body.textContent ?? '').includes('pending')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить имя Саня' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some((call) => {
          const url = String(call[0])
          const init = call[1] as RequestInit | undefined
          return (
            url.includes('/cpie/aliases/al-1/resolve') &&
            init?.method === 'POST' &&
            JSON.parse(String(init.body)).action === 'confirm'
          )
        }),
      ).toBe(true)
    })

    cleanup()
    const rejectMock = stubCpieReviewLists()
    vi.stubGlobal('fetch', rejectMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Отклонить имя Саня' }))
    await waitFor(() => {
      expect(
        rejectMock.mock.calls.some((call) => {
          const url = String(call[0])
          const init = call[1] as RequestInit | undefined
          return (
            url.includes('/cpie/aliases/al-1/resolve') &&
            init?.method === 'POST' &&
            JSON.parse(String(init.body)).action === 'reject'
          )
        }),
      ).toBe(true)
    })
  })

  it('confirms and rejects merge proposals and disables buttons while pending', async () => {
    let releaseResolve: (() => void) | undefined
    const fetchMock = stubCpieReviewLists({
      mergeResolve: async (action) => {
        await new Promise<void>((resolve) => {
          releaseResolve = resolve
        })
        return json({
          corpus_id: 'corp-1',
          id: 'mg-1',
          status: action === 'confirm' ? 'confirmed' : 'rejected',
          kind: 'merge',
        })
      },
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    expect(await screen.findByText(/p-1/)).toBeTruthy()
    expect((document.body.textContent ?? '').includes('предложено')).toBe(true)
    const confirm = await screen.findByRole('button', {
      name: 'Подтвердить объединение p-1 и p-3',
    })
    const reject = screen.getByRole('button', { name: 'Отклонить объединение p-1 и p-3' })
    fireEvent.click(confirm)
    await waitFor(() => {
      expect(confirm).toHaveProperty('disabled', true)
      expect(reject).toHaveProperty('disabled', true)
    })
    releaseResolve?.()
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some((call) => {
          const url = String(call[0])
          const init = call[1] as RequestInit | undefined
          return (
            url.includes('/cpie/merges/mg-1/resolve') &&
            init?.method === 'POST' &&
            JSON.parse(String(init.body)).action === 'confirm'
          )
        }),
      ).toBe(true)
    })

    cleanup()
    const rejectMock = stubCpieReviewLists()
    vi.stubGlobal('fetch', rejectMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Отклонить объединение p-1 и p-3' }))
    await waitFor(() => {
      expect(
        rejectMock.mock.calls.some((call) => {
          const url = String(call[0])
          const init = call[1] as RequestInit | undefined
          return (
            url.includes('/cpie/merges/mg-1/resolve') &&
            init?.method === 'POST' &&
            JSON.parse(String(init.body)).action === 'reject'
          )
        }),
      ).toBe(true)
    })
  })

  it('renders alias and merge mutation errors in Russian', async () => {
    const fetchMock = stubCpieReviewLists({
      aliasResolve: () => json({ detail: 'invalid_request' }, 422),
      mergeResolve: () => json({ detail: 'invalid_request' }, 422),
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(<CommunityFrontierPanels corpusId="corp-1" snapshotId="snap-1" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Подтвердить имя Саня' }))
    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toContain('Не удалось обработать найденное имя')
    })
    expect(screen.getByRole('alert').textContent).toContain('Запрос составлен неверно')
    expect(screen.getByRole('alert').textContent).not.toContain('invalid_request')

    fireEvent.click(screen.getByRole('button', { name: 'Подтвердить объединение p-1 и p-3' }))
    await waitFor(() => {
      expect(
        screen
          .getAllByRole('alert')
          .some((node) => (node.textContent ?? '').includes('Не удалось обработать кандидата на объединение')),
      ).toBe(true)
    })
    expect(
      screen
        .getAllByRole('alert')
        .some((node) => (node.textContent ?? '').includes('Запрос составлен неверно')),
    ).toBe(true)
  })
})
