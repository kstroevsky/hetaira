import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { ChallengePacketPanel } from './ChallengePacketPanel'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const CORPUS = 'corpus-1'
const SNAPSHOT = 'snapshot-1'
const CLAIM = 'claim-1'
const PACKET = 'packet-1'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel corpusId={CORPUS} snapshotId={SNAPSHOT} claimId={CLAIM} />
    </QueryClientProvider>,
  )
}

it('keeps accept disabled until both checkboxes and rationale are filled, then posts the review', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes(`/epistemic/challenge-packets/${CLAIM}`) && (!init?.method || init.method === 'GET')) {
      expect(url).toContain(`snapshot_id=${SNAPSHOT}`)
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        packet_id: PACKET,
        claim_id: CLAIM,
        support: [
          {
            message_id: 'm1',
            revision_id: 'r1',
            span_start: 0,
            span_end: 4,
          },
        ],
        contradict: {
          status: 'found',
          search_coverage: 9,
          spans: [{ message_id: 'm2', revision_id: 'r2', span_start: 1, span_end: 3 }],
        },
        competing: [{ key: 'irony_play', text: 'Ирония могла породить совпадение.' }],
        barnum_specificity: { score: 0.2, is_barnum_generic: true },
        split_half: { stable: false, score: 0.4 },
        base_rate: { rate: 0.7, is_barnum_generic: true },
        state: 'barnum_warning',
        forcing_required: true,
      })
    }
    if (url.includes(`/epistemic/challenge-packets/${PACKET}/reviews`) && init?.method === 'POST') {
      return json({
        id: 'rev-1',
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        packet_id: PACKET,
        action: 'accept',
        actor: null,
      })
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)

  const { container, getByRole, getByLabelText } = renderPanel()
  await waitFor(() => {
    expect(container.textContent).toContain('Оспорить этот вывод')
  })
  expect(container.textContent).toContain('Так выглядит почти весь чат')
  expect(container.textContent).toContain('Ирония могла породить совпадение.')
  expect(container.textContent).toContain('Специфичность Барнума')
  expect(container.textContent).toContain('половины расходятся')
  expect(container.textContent).toContain('оценка 0.4')

  const accept = getByRole('button', { name: 'Принять утверждение' }) as HTMLButtonElement
  expect(accept.disabled).toBeTruthy()

  fireEvent.click(getByLabelText('Я просмотрел(а) контрпримеры'))
  expect(accept.disabled).toBeTruthy()
  fireEvent.click(getByLabelText('Я учёл(а) альтернативные объяснения'))
  expect(accept.disabled).toBeTruthy()

  fireEvent.change(getByLabelText('Обоснование'), {
    target: { value: 'Просмотрел контрпример и альтернативу.' },
  })
  await waitFor(() => {
    expect(accept.disabled).toBeFalsy()
  })

  fireEvent.click(accept)
  await waitFor(() => {
    const post = fetchMock.mock.calls.find(
      (call) => String(call[0]).includes(`/reviews`) && call[1]?.method === 'POST',
    )
    expect(post).toBeTruthy()
    expect(String(post?.[0])).toContain(
      `/api/corpora/${CORPUS}/epistemic/challenge-packets/${PACKET}/reviews`,
    )
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      snapshot_id: SNAPSHOT,
      action: 'accept',
      contradictions_viewed: true,
      competing_considered: true,
      rationale: 'Просмотрел контрпример и альтернативу.',
    })
  })
})

it('shows explicit no-counterexample copy with coverage count', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          packet_id: PACKET,
          claim_id: CLAIM,
          support: [],
          contradict: { status: 'none_found', search_coverage: 12, spans: [] },
          competing: ['Выборка дней могла сделать редкое наблюдение похожим на правило.'],
          barnum_specificity: { score: 0.8, is_barnum_generic: false },
          split_half: { stable: true },
          base_rate: { rate: 0.1, is_barnum_generic: false },
          state: 'ready',
        })
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container } = renderPanel()
  await waitFor(() => {
    expect(container.textContent).toContain('Контрпримеров не найдено')
  })
  expect(container.textContent).toContain('просмотрено единиц: 12')
})

it('hides redacted suppressed metrics, shows the Russian reason, and keeps accept disabled', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          packet_id: PACKET,
          claim_id: CLAIM,
          support: [],
          contradict: { status: 'none_found', search_coverage: 0, spans: [], reason: 'profile_off' },
          competing: [],
          barnum_specificity: { score: null, is_barnum_generic: false, redacted: true },
          split_half: { stable: false, score: null, redacted: true },
          base_rate: { rate: null, redacted: true, suppress_reason: 'profile_off' },
          state: 'suppressed',
        })
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container, getByRole } = renderPanel()
  await waitFor(() => {
    expect(container.textContent).toContain('Профиль участника выключен')
  })
  expect(container.textContent).not.toContain('половины расходятся')
  expect(container.textContent).not.toContain('Специфичность Барнума')
  expect(container.textContent).not.toContain('Базовая частота')
  const accept = getByRole('button', { name: 'Принять утверждение' }) as HTMLButtonElement
  expect(accept.disabled).toBeTruthy()
})

it('shows a little-data notice for weak evidence packets', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          packet_id: PACKET,
          claim_id: CLAIM,
          support: [],
          contradict: { status: 'none_found', search_coverage: 3, spans: [] },
          competing: ['Мало наблюдений.'],
          barnum_specificity: { score: 0.6, is_barnum_generic: false },
          split_half: { stable: false, score: 0.2, n_early: 1, n_late: 1 },
          base_rate: { rate: 0.1, n_fit: 1, n_active: 8 },
          state: 'little_data',
        })
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container } = renderPanel()
  await waitFor(() => {
    expect(container.textContent).toContain('Мало данных для устойчивого вывода')
  })
  expect(container.textContent).toContain('половины расходятся')
  expect(container.textContent).toContain('оценка 0.2')
})

it('resets forcing checkboxes and rationale when claimId changes, and closes on Escape', async () => {
  const packetFor = (claimId: string) => ({
    corpus_id: CORPUS,
    snapshot_id: SNAPSHOT,
    packet_id: `packet-${claimId}`,
    claim_id: claimId,
    support: [],
    contradict: {
      status: 'found',
      search_coverage: 4,
      spans: [{ message_id: 'm2', revision_id: 'r2', span_start: 1, span_end: 3 }],
    },
    competing: [{ text: 'Другое объяснение.' }],
    barnum_specificity: { score: 0.2, is_barnum_generic: true },
    split_half: { stable: false },
    base_rate: { rate: 0.4 },
    state: 'barnum_warning',
    forcing_required: true,
  })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/epistemic/challenge-packets/claim-a')) return json(packetFor('claim-a'))
      if (url.includes('/epistemic/challenge-packets/claim-b')) return json(packetFor('claim-b'))
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const onClose = vi.fn()
  const view = render(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel
        corpusId={CORPUS}
        snapshotId={SNAPSHOT}
        claimId="claim-a"
        onClose={onClose}
      />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Оспорить этот вывод')
  })
  fireEvent.click(view.getByLabelText('Я просмотрел(а) контрпримеры'))
  fireEvent.click(view.getByLabelText('Я учёл(а) альтернативные объяснения'))
  fireEvent.change(view.getByLabelText('Обоснование'), { target: { value: 'черновик A' } })
  expect((view.getByLabelText('Я просмотрел(а) контрпримеры') as HTMLInputElement).checked).toBe(
    true,
  )

  view.rerender(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel
        corpusId={CORPUS}
        snapshotId={SNAPSHOT}
        claimId="claim-b"
        onClose={onClose}
      />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Оспорить этот вывод')
  })
  expect((view.getByLabelText('Я просмотрел(а) контрпримеры') as HTMLInputElement).checked).toBe(
    false,
  )
  expect((view.getByLabelText('Я учёл(а) альтернативные объяснения') as HTMLInputElement).checked).toBe(
    false,
  )
  expect((view.getByLabelText('Обоснование') as HTMLTextAreaElement).value).toBe('')

  fireEvent.keyDown(window, { key: 'Escape' })
  expect(onClose).toHaveBeenCalledTimes(1)
})

it('highlights hydrated excerpts with UTF-16-safe codepoint slices and opens source anchors', async () => {
  const full = 'спасибо 😀 всё'
  expect(Array.from(full)).toHaveLength(13)
  const onOpenSourceAnchor = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          packet_id: PACKET,
          claim_id: CLAIM,
          support: [
            {
              message_id: 'm-emoji',
              revision_id: 'r-emoji',
              span_start: 8,
              span_end: 9,
              text: full,
            },
          ],
          contradict: {
            status: 'found',
            search_coverage: 2,
            spans: [
              {
                message_id: 'm-slice',
                revision_id: 'r-slice',
                start: 0,
                end: 7,
                text: 'спасибо',
              },
            ],
          },
          competing: [{ text: 'Другое объяснение.' }],
          barnum_specificity: { score: 0.7, is_barnum_generic: false },
          split_half: { stable: true },
          base_rate: { rate: 0.2 },
          state: 'ready',
        })
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const { container, getAllByRole } = render(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel
        corpusId={CORPUS}
        snapshotId={SNAPSHOT}
        claimId={CLAIM}
        onOpenSourceAnchor={onOpenSourceAnchor}
      />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(container.textContent).toContain('спасибо')
  })
  expect(container.querySelector('mark')?.textContent).toBe('😀')
  expect(container.textContent).toContain('спасибо 😀 всё')
  expect(full.slice(8, 9)).not.toBe('😀')

  const openButtons = getAllByRole('button', { name: 'Открыть в контексте' })
  expect(openButtons.length).toBe(2)
  fireEvent.click(openButtons[0]!)
  expect(onOpenSourceAnchor).toHaveBeenCalledWith({
    corpusId: CORPUS,
    snapshotId: SNAPSHOT,
    messageId: 'm-emoji',
    revisionId: 'r-emoji',
    startCodepoint: 8,
    endCodepoint: 9,
  })
})

function pinnedPacket(overrides: Record<string, unknown> = {}) {
  return {
    corpus_id: CORPUS,
    snapshot_id: SNAPSHOT,
    packet_id: PACKET,
    claim_id: CLAIM,
    support: [{ message_id: 'm1', revision_id: 'r1', span_start: 0, span_end: 4 }],
    contradict: { status: 'none_found', search_coverage: 1, spans: [] },
    competing: [],
    barnum_specificity: { score: 0.8, is_barnum_generic: false },
    split_half: { stable: true },
    base_rate: { rate: 0.1 },
    state: 'ready',
    ...overrides,
  }
}

it('pins a challenge packet, maps Russian errors, and invalidates saved investigations', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
      return json(pinnedPacket())
    }
    if (url.includes('/investigations/pin-finding') && init?.method === 'POST') {
      const body = JSON.parse(String(init.body)) as {
        source_kind: string
        source_id: string
        snapshot_id: string
      }
      expect(body.source_kind).toBe('challenge_packet')
      expect(body.source_id).toBe(PACKET)
      expect(body.snapshot_id).toBe(SNAPSHOT)
      return json({ detail: "Tone claim 'packet-1' has no snapshot-pinned evidence." }, 422)
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
  const { getByRole, container } = render(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel corpusId={CORPUS} snapshotId={SNAPSHOT} claimId={CLAIM} />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(container.textContent).toContain('Закрепить в исследовании')
  })
  fireEvent.click(getByRole('button', { name: 'Закрепить в исследовании' }))
  await waitFor(() => {
    expect(container.textContent).toContain('У вывода нет фрагментов, закреплённых за этим снимком.')
  })
  expect(container.textContent).not.toContain('has no snapshot-pinned evidence')

  fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
      return json(pinnedPacket())
    }
    if (url.includes('/investigations/pin-finding') && init?.method === 'POST') {
      return json({ investigation_id: 'inv-1' }, 201)
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  fireEvent.click(getByRole('button', { name: 'Закрепить в исследовании' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Вывод закреплён в исследовании.')
  })
  expect(
    invalidateSpy.mock.calls.some((call) =>
      JSON.stringify(call[0]?.queryKey ?? call[0]).includes('saved-investigations'),
    ),
  ).toBe(true)
})

it('keeps challenge-packet pin disabled when no support or counterexample has pinned span ids', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
        return json(
          pinnedPacket({
            support: [{ span_start: 0, span_end: 4, text: 'спасибо' }],
            contradict: { status: 'none_found', search_coverage: 1, spans: [] },
          }),
        )
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { getByRole, container } = renderPanel()
  await waitFor(() => {
    expect(container.textContent).toContain('Закрепить в исследовании')
  })
  const pin = getByRole('button', { name: 'Закрепить в исследовании' }) as HTMLButtonElement
  expect(pin.disabled).toBe(true)
  expect(pin.title).toBe('Нет закреплённых фрагментов первоисточника')
})

it('renders strict span bounds, emoji highlights, and live already-sliced excerpts', async () => {
  const full = 'спасибо 😀 всё'
  expect(Array.from(full)).toHaveLength(13)
  const cases: Array<{
    text: string
    start: number
    end: number
    mark: string | null
    notice: boolean
  }> = [
    { text: full, start: 9, end: 8, mark: null, notice: true },
    { text: full, start: -1, end: 3, mark: null, notice: true },
    { text: full, start: 0, end: 99, mark: null, notice: true },
    { text: full, start: 8, end: 9, mark: '😀', notice: false },
    { text: '😀', start: 8, end: 9, mark: '😀', notice: false },
  ]

  for (const sample of cases) {
    cleanup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes(`/epistemic/challenge-packets/${CLAIM}`)) {
          return json(
            pinnedPacket({
              support: [
                {
                  message_id: 'm-bounds',
                  revision_id: 'r-bounds',
                  span_start: sample.start,
                  span_end: sample.end,
                  text: sample.text,
                },
              ],
            }),
          )
        }
        return json({ detail: `unmocked ${url}` }, 404)
      }),
    )
    const { container } = renderPanel()
    await waitFor(() => {
      expect(container.textContent).toContain(sample.text)
    })
    const mark = container.querySelector('mark')
    if (sample.mark == null) {
      expect(mark).toBeNull()
    } else {
      expect(mark?.textContent).toBe(sample.mark)
    }
    if (sample.notice) {
      expect(container.textContent).toContain('границы фрагмента вне текста')
    } else {
      expect(container.textContent).not.toContain('границы фрагмента вне текста')
    }
  }
})

it('does not leak a late pin notice onto the next claim after claimId changes', async () => {
  let releasePin: (() => void) | undefined
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/epistemic/challenge-packets/claim-a')) {
        return json(pinnedPacket({ packet_id: 'packet-a', claim_id: 'claim-a' }))
      }
      if (url.includes('/epistemic/challenge-packets/claim-b')) {
        return json(pinnedPacket({ packet_id: 'packet-b', claim_id: 'claim-b' }))
      }
      if (url.includes('/investigations/pin-finding') && init?.method === 'POST') {
        await new Promise<void>((resolve) => {
          releasePin = resolve
        })
        return json({ investigation_id: 'inv-late' }, 201)
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const view = render(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel corpusId={CORPUS} snapshotId={SNAPSHOT} claimId="claim-a" />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Закрепить в исследовании')
  })
  fireEvent.click(view.getByRole('button', { name: 'Закрепить в исследовании' }))
  await waitFor(() => {
    expect((view.getByRole('button', { name: 'Закрепить в исследовании' }) as HTMLButtonElement).disabled).toBe(
      true,
    )
  })
  view.rerender(
    <QueryClientProvider client={client}>
      <ChallengePacketPanel corpusId={CORPUS} snapshotId={SNAPSHOT} claimId="claim-b" />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Закрепить в исследовании')
  })
  expect((view.getByRole('button', { name: 'Закрепить в исследовании' }) as HTMLButtonElement).disabled).toBe(
    false,
  )
  releasePin?.()
  await waitFor(() => {
    expect(view.container.textContent).not.toContain('Вывод закреплён в исследовании.')
  })
})
