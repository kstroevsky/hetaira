import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ParticipantProfileSections } from './ParticipantProfileSections'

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

const SETTINGS = {
  corpus_id: 'corp-1',
  participant_id: 'p-1',
  profile_off: false,
  local_portrait_llm: false,
}

const EMPTY_CONSENTS = {
  corpus_id: 'corp-1',
  participant_id: 'p-1',
  items: [],
  active_consent_id: null,
}

const POLICY = {
  corpus_id: 'corp-1',
  domains_visible: {
    identity: true,
    work: true,
    interest: true,
    health: true,
    substance: true,
    relation: true,
    faith: true,
    politics: true,
    lore: true,
  },
  public_safe_view: false,
  hours_visible: true,
  local_schema_extract: false,
}

function profilePayload(overrides: Record<string, unknown> = {}) {
  return {
    corpus_id: 'corp-1',
    snapshot_id: 'snap-1',
    participant_id: 'p-1',
    run_id: 'run-1',
    profile_off: false,
    measures: [
      {
        participant_id: 'p-1',
        measure: 'activity_days',
        period: 'all',
        value: 12,
        low: 10,
        high: 14,
        cases: 12,
        days: 12,
        reliability: 0.7,
        state: 'shown',
        word: 'бывает в чате',
        group_median: 8,
        group_q1: 6,
        group_q3: 11,
        group_people: 20,
        differs: false,
        evidence: [],
        counter: [],
      },
    ],
    findings: [
      {
        id: 'f-hours',
        participant_id: 'p-1',
        kind: 'f3_t2_hours',
        subject_key: 'hours',
        payload: {
          hour_histogram: [{ hour: 21, label: '21:00', count: 4 }],
          weekday_histogram: [{ weekday: 1, label: 'вторник', count: 3 }],
          hours_visible: true,
        },
        state: 'shown',
        evidence: [],
        counter: [],
      },
      {
        id: 'f-if',
        participant_id: 'p-1',
        kind: 'if_then',
        subject_key: 'вопрос',
        payload: {},
        state: 'shown',
        evidence: [{ message_id: 'm-1', revision_id: 'r-1', span_start: 0, span_end: 4 }],
        counter: [],
      },
      {
        id: 'f-word',
        participant_id: 'p-1',
        kind: 'own_word',
        subject_key: 'ладно',
        payload: { state: 'shown' },
        state: 'shown',
        evidence: [{ message_id: 'm-w', revision_id: 'r-w', span_start: 0, span_end: 5 }],
        counter: [],
      },
      {
        id: 'f-joke',
        participant_id: 'p-1',
        kind: 'p9_jokes',
        subject_key: 'tone_signs',
        payload: { items: [] },
        state: 'little_data',
        evidence: [],
        counter: [],
      },
      {
        id: 'f-topic',
        participant_id: 'p-1',
        kind: 'topic',
        subject_key: 'погода',
        payload: {},
        state: 'shown',
        evidence: [],
        counter: [],
      },
    ],
    facts: 2,
    ...overrides,
  }
}

function factsPayload() {
  return {
    corpus_id: 'corp-1',
    snapshot_id: 'snap-1',
    participant_id: 'p-1',
    track_a: {
      heading: 'Сказано о себе',
      participant_id: 'p-1',
      provenance: 'self_disclosed',
      profile_off: false,
      reason: null,
      items: [
        {
          id: 'c-self',
          provenance: 'self_disclosed',
          speaker_id: 'p-1',
          target_id: 'p-1',
          message_id: 'm-self',
          revision_id: 'r-self',
          span_start: 0,
          span_end: 8,
          domain: 'work',
          slot: 'job',
          thing_norm: 'работаю учителем',
          modality: 'literal_assertion',
          polarity: 'pos',
          speech_act: null,
          state: 'shown',
          rule: 'self',
        },
      ],
    },
    track_b: {
      heading: 'Сказано другими',
      participant_id: 'p-1',
      provenance: 'peer_attributed',
      profile_off: false,
      reason: null,
      items: [
        {
          id: 'c-peer',
          provenance: 'peer_attributed',
          speaker_id: 'p-2',
          target_id: 'p-1',
          message_id: 'm-peer',
          revision_id: 'r-peer',
          span_start: 0,
          span_end: 10,
          domain: 'lore',
          slot: 'epithet',
          thing_norm: 'мастер шуток',
          modality: 'literal_assertion',
          polarity: 'pos',
          speech_act: null,
          state: 'shown',
          rule: 'peer',
          resolution_method: 'alias_exact',
        },
      ],
    },
    reconciliation: {
      heading: 'Сверка',
      participant_id: 'p-1',
      reason: null,
      items: [
        {
          id: 'rec-1',
          domain: 'work',
          slot: 'job',
          thing_norm: 'работа',
          state: 'tension',
          self_claim_ids: ['c-self'],
          peer_claim_ids: ['c-peer'],
          independent_peer_sources: 1,
        },
      ],
    },
  }
}

function mockFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => handler(String(input), init))
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('ParticipantProfileSections', () => {
  it('renders frozen P-17A/B/C headings and dual provenance without a fused truth sentence', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch((url) => {
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json(POLICY)
        if (url.includes('/community-attributes')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            participant_id: 'p-1',
            items: [
              {
                id: 'a1',
                measure: 'burt_constraint',
                period: 'all',
                value: 0.4,
                low: 0.3,
                high: 0.5,
                cases: 8,
                days: 20,
                state: 'shown',
                payload: {},
                evidence: [],
                counter: [],
              },
            ],
          })
        }
        if (url.includes('/facts')) return json(factsPayload())
        if (url.includes('/review-queue')) {
          return json({ corpus_id: 'corp-1', snapshot_id: 'snap-1', items: [] })
        }
        if (url.includes('/stories')) {
          return json({ participant_id: 'p-1', reason: null, stories: [] })
        }
        if (url.includes('/narrative-portrait')) {
          return json({
            participant_id: 'p-1',
            mode: 'templates',
            sentences: [
              {
                text: 'Сказано о себе: работаю учителем.',
                evidence: [{ message_id: 'm-self', revision_id: 'r-self' }],
              },
            ],
          })
        }
        if (url.includes('/recognition-trials')) {
          return json({ corpus_id: 'corp-1', snapshot_id: 'snap-1', trials: [] })
        }
        if (url.includes('/psych/settings')) {
          return json({
            corpus_id: 'corp-1',
            tier2_on: false,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
        if (url.includes('/psych/johari')) {
          return json({
            participant_id: 'p-1',
            caveat:
              'Вычислительное окно Джохари — геометрия показа, не валидированный психометрический инструмент. Четыре квадранта следуют [LUFT55] только со вторичной сверкой; расхождение самомодели опирается на [HIGG87].',
            instrument: false,
            items: [],
          })
        }
        if (url.includes('/psych/')) {
          return json({ participant_id: 'p-1', items: [], loops: [], competing: [], density: [], caps: [], discourse: [], discourse_hits: [], ipc: null })
        }
        if (url.includes('/questionnaires')) {
          return json({ corpus_id: 'corp-1', participant_id: 'p-1', items: [] })
        }
        if (url.includes('/profile')) return json(profilePayload())
        return json({})
      }),
    )

    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )

    await waitFor(() => {
      expect(screen.getByRole('tab', { name: 'Факты о человеке' })).toBeTruthy()
    })
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('ладно')).toBe(true)
    })
    const habitsText = document.body.textContent ?? ''
    expect(habitsText).toContain('ладно')
    expect(habitsText).toContain('мало данных')
    expect(habitsText).toContain('погода')
    fireEvent.click(screen.getByRole('tab', { name: 'Факты о человеке' }))
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Сказано о себе' })).toBeTruthy()
    })
    expect(screen.getByRole('heading', { name: 'Сказано другими' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Сверка' })).toBeTruthy()
    const text = document.body.textContent ?? ''
    expect(text).toContain('работаю учителем')
    expect(text).toContain('сказал p-2')
    expect(text).toContain('alias_exact')
    expect(text).toContain('Третья сводная фраза не строится')
    expect(text.includes('брокер')).toBe(false)
  })

  it('shows honest profile_off and reserved suppression banners', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch((url) => {
        if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
        if (url.includes('/profile-settings')) {
          return json({ ...SETTINGS, profile_off: true })
        }
        if (url.includes('/profile')) {
          return json(profilePayload({ profile_off: true, reason: 'profile_off', measures: [], findings: [] }))
        }
        if (url.includes('/visibility-policy')) return json(POLICY)
        return json({ items: [], trials: [], sentences: [], stories: [] })
      }),
    )
    const first = renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('Профиль скрыт настройкой участника')).toBe(
        true,
      )
    })
    expect((document.body.textContent ?? '').includes('profile_off')).toBe(false)
    first.unmount()

    vi.stubGlobal(
      'fetch',
      mockFetch((url) => {
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/profile')) {
          return json(
            profilePayload({
              profile_off: false,
              reason: 'reserved',
              state: 'reserved',
              measures: [],
              findings: [],
            }),
          )
        }
        if (url.includes('/recognition-trials') && !url.includes('/submit')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            trials: [
              {
                id: 'trial-1',
                corpus_id: 'corp-1',
                snapshot_id: 'snap-1',
                run_id: 'run-1',
                state: 'reserved',
                with_topics: false,
                candidates: {
                  with_topics: false,
                  options: [
                    { candidate_id: 'cand-a', lines: ['короткий вопрос'] },
                    { candidate_id: 'cand-b', lines: ['длинный ответ'] },
                  ],
                },
              },
            ],
          })
        }
        if (url.includes('/visibility-policy')) return json(POLICY)
        return json({ items: [], sentences: [], stories: [] })
      }),
    )
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('W-7')).toBe(true)
    })
    expect((document.body.textContent ?? '').includes('p-1')).toBe(false)
    expect(screen.getByText('Кандидат cand-a')).toBeTruthy()
  })

  it('submits a blinded W-7 candidate without leaking the true participant id', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/recognition-trials/trial-1/submit') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        expect(body).toEqual({ snapshot_id: 'snap-1', chosen_id: 'cand-b' })
        return json({
          id: 'trial-1',
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          run_id: 'run-1',
          state: 'completed',
          with_topics: false,
          candidates: { with_topics: false, options: [] },
        })
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/profile')) {
        return json(profilePayload({ reason: 'reserved', state: 'reserved', measures: [], findings: [] }))
      }
      if (url.includes('/recognition-trials')) {
        return json({
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          trials: [
            {
              id: 'trial-1',
              corpus_id: 'corp-1',
              snapshot_id: 'snap-1',
              run_id: 'run-1',
              state: 'reserved',
              with_topics: false,
              candidates: {
                with_topics: false,
                options: [
                  { candidate_id: 'cand-a', lines: ['линия а'] },
                  { candidate_id: 'cand-b', lines: ['линия б'] },
                ],
              },
            },
          ],
        })
      }
      if (url.includes('/visibility-policy')) return json(POLICY)
      return json({ items: [], sentences: [], stories: [] })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect(screen.getByText('Кандидат cand-b')).toBeTruthy()
    })
    fireEvent.click(screen.getByDisplayValue('cand-b'))
    fireEvent.click(screen.getByRole('button', { name: 'Отправить выбор' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/recognition-trials/trial-1/submit') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
    expect((document.body.textContent ?? '').includes('participant_id')).toBe(false)
  })

  it('keeps Tier 2 opt-in free of 4-letter MBTI codes and shows the Johari HIGG87 caveat', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch((url, init) => {
        if (url.includes('/psych/settings') && init?.method === 'PUT') {
          return json({
            corpus_id: 'corp-1',
            tier2_on: true,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json(POLICY)
        if (url.includes('/profile')) return json(profilePayload())
        if (url.includes('/facts')) return json(factsPayload())
        if (url.includes('/psych/tier2')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            participant_id: 'p-1',
            tier2_on: true,
            state: 'on',
            caveat: 'Экспериментальная проекция. Это не тип личности.',
            lenses: [
              {
                lens: 'discourse_axis',
                payload: { axis: 'information_style' },
                entropy: 0.42,
                badge: 'конструктивная валидность слабая',
              },
            ],
          })
        }
        if (url.includes('/psych/johari')) {
          return json({
            participant_id: 'p-1',
            caveat:
              'Вычислительное окно Джохари — геометрия показа. [LUFT55] только со вторичной сверкой; [HIGG87].',
            instrument: false,
            items: [
              {
                construct_key: 'warmth',
                quadrant: 'open',
                competing: ['тема разговора'],
                stream_a: 'known',
                stream_b: 'known',
                stream_c: 'known',
                evidence: {
                  stream_a: [
                    {
                      message_id: 'm-ja',
                      revision_id: 'r-ja',
                      span_start: 0,
                      span_end: 4,
                    },
                  ],
                  stream_b: [
                    {
                      message_id: 'm-jb',
                      revision_id: 'r-jb',
                      span_start: 1,
                      span_end: 5,
                    },
                  ],
                  stream_c: [
                    {
                      message_id: 'm-jc',
                      revision_id: 'r-jc',
                      span_start: 2,
                      span_end: 6,
                    },
                  ],
                },
                state: 'shown',
              },
            ],
          })
        }
        if (url.includes('/participants/p-1/psych') && !url.includes('/psych/')) {
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            participant_id: 'p-1',
            density: [
              {
                family_id: 'soc_starts',
                mu_mean: 0.2,
                sigma: 0.05,
                low: 0.1,
                high: 0.3,
                state: 'shown',
              },
            ],
            caps: [],
            ipc: { agency: 0.1, communion: 0.2, wedge_octants: ['тёплый'] },
            discourse: [],
            discourse_hits: [],
            ipc_pairs: [
              {
                partner_id: 'p-2',
                agency: 0.2,
                communion: 0.3,
                complementarity: 0.7,
                days: 12,
                state: 'shown',
              },
            ],
            pairs: [
              {
                partner_id: 'p-2',
                measure: 'lsm',
                value: 0.4,
                low: 0.3,
                high: 0.5,
                days: 12,
                state: 'shown',
                caveat: 'слова пары',
              },
            ],
            lexicon_manifests: [],
          })
        }
        if (url.includes('/psych/settings')) {
          return json({
            corpus_id: 'corp-1',
            tier2_on: false,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
        if (url.includes('/psych/narrative')) {
          return json({
            participant_id: 'p-1',
            items: [
              {
                message_id: 'm-n',
                revision_id: 'r-n',
                span_start: 0,
                span_end: 3,
                redemption: true,
                contamination: false,
                agency: true,
                communion: false,
                state: 'shown',
              },
            ],
          })
        }
        if (url.includes('/psych/ipc-turns')) {
          return json({
            participant_id: 'p-1',
            partner_id: 'p-2',
            items: [
              {
                message_id: 'm-t',
                next_message_id: 'm-t2',
                comp: 0.8,
                state: 'shown',
              },
            ],
          })
        }
        return json({
          items: [],
          trials: [],
          sentences: [],
          stories: [],
          loops: [],
          competing: [],
        })
      }),
    )

    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: 'Наблюдаемая психология' })).toBeTruthy()
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Наблюдаемая психология' }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Включить вероятностные оси' })).toBeTruthy()
    })
    fireEvent.click(screen.getByRole('button', { name: 'Включить вероятностные оси' }))
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('энтропия 0.42')).toBe(true)
    })
    const text = document.body.textContent ?? ''
    expect(text).toContain('[HIGG87]')
    expect(text).toContain('Вычислительное окно Джохари')
    expect(/\b(INTJ|INTP|ENTJ|ENTP|INFJ|INFP|ENFJ|ENFP|ISTJ|ISFJ|ESTJ|ESFJ|ISTP|ISFP|ESTP|ESFP)\b/.test(text)).toBe(
      false,
    )
    expect(text.includes('экстраверт')).toBe(false)
    expect(text.includes('начинает разговоры')).toBe(true)
    expect(text).toContain('m-ja / r-ja')
    expect(text).toContain('m-jb / r-jb')
    expect(text).toContain('m-jc / r-jc')
    expect(text).toContain('p-2')
    expect(text).toContain('искупление')
    fireEvent.change(screen.getByLabelText('Собеседник для ходов IPC'), {
      target: { value: 'p-2' },
    })
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('ход m-t → m-t2')).toBe(true)
    })
  })

  it('hides the 24h/7d activity distribution when hours_visible is false', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch((url) => {
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json({ ...POLICY, hours_visible: false })
        if (url.includes('/profile')) return json(profilePayload())
        if (url.includes('/facts')) return json(factsPayload())
        return json({
          items: [],
          trials: [],
          sentences: [],
          stories: [],
          loops: [],
          competing: [],
          density: [],
          caps: [],
          discourse: [],
          discourse_hits: [],
        })
      }),
    )
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('Часы сообщений скрыты политикой видимости.')).toBe(
        true,
      )
    })
    expect((document.body.textContent ?? '').includes('21:00')).toBe(false)
  })

  it('does not fire snapshot queries when snapshotId is empty and parses FastAPI JSON detail', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({ detail: 'snapshot_id_required' }, 422)
    })
    vi.stubGlobal('fetch', fetchMock)
    const empty = renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="" />,
    )
    await waitFor(() => {
      expect(
        (document.body.textContent ?? '').includes('Снимок не выбран: запросы профиля не отправляются.'),
      ).toBe(true)
    })
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('snapshot_id='))).toBe(false)
    empty.unmount()

    vi.stubGlobal(
      'fetch',
      mockFetch((url) => {
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json(POLICY)
        if (url.includes('/psych/settings')) {
          return json({
            corpus_id: 'corp-1',
            tier2_on: false,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/profile')) {
          return json({ detail: [{ loc: ['query', 'snapshot_id'], msg: 'Field required' }] }, 422)
        }
        return json({ items: [], trials: [], sentences: [], stories: [] })
      }),
    )
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect((document.body.textContent ?? '').includes('query.snapshot_id: Field required')).toBe(
        true,
      )
    })
    expect((document.body.textContent ?? '').includes('{"detail"')).toBe(false)
  })

  it('posts complete BFI-2 Likert answers and keeps submit disabled until every item is filled', async () => {
    let activeConsentId: string | null = null
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/psych/consents')) {
        return json({
          corpus_id: 'corp-1',
          participant_id: 'p-1',
          items: activeConsentId
            ? [
                {
                  id: activeConsentId,
                  instrument: 'bfi2_ru',
                  granted_at: '2026-01-01T00:00:00Z',
                  withdrawn_at: null,
                  active: true,
                },
              ]
            : [],
          active_consent_id: activeConsentId,
        })
      }
      if (url.includes('/consents') && init?.method === 'POST') {
        activeConsentId = 'cns-1'
        return json({
          id: 'cns-1',
          corpus_id: 'corp-1',
          participant_id: 'p-1',
          purpose: 'questionnaire',
          text_version: 'v1',
          given_via: 'local_html',
          withdrawn_at: null,
        })
      }
      if (url.includes('/questionnaires') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as {
          consent_id: string
          instrument: string
          answers: number[]
        }
        expect(body.consent_id).toBe('cns-1')
        expect(body.instrument).toBe('bfi2_ru')
        expect(body.answers).toHaveLength(60)
        expect(body.answers.every((value) => value >= 1 && value <= 5)).toBe(true)
        return json({
          id: 'q-1',
          instrument: 'bfi2_ru',
          scores: { sociability: 12 },
          bands: {},
        })
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload())
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
        pairs: [],
        ipc_pairs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Дать согласие' }))
    const submit = await screen.findByRole('button', { name: 'Сохранить опросник' })
    expect(submit).toHaveProperty('disabled', true)
    for (let item = 1; item <= 60; item += 1) {
      fireEvent.change(screen.getByLabelText(`Пункт ${item}`), { target: { value: '3' } })
    }
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Сохранить опросник' })).toHaveProperty(
        'disabled',
        false,
      )
    })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить опросник' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/questionnaires') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
  }, 15_000)

  it('shows public-domain IPIP-50 prompts, local JSON import, and scored bands', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/psych/consents')) {
        return json({
          corpus_id: 'corp-1',
          participant_id: 'p-1',
          items: [
            {
              id: 'cns-1',
              instrument: 'ipip50_ru',
              granted_at: '2026-01-01T00:00:00Z',
              withdrawn_at: null,
              active: true,
            },
          ],
          active_consent_id: 'cns-1',
        })
      }
      if (url.includes('/questionnaires') && (!init?.method || init.method === 'GET')) {
        return json({
          corpus_id: 'corp-1',
          participant_id: 'p-1',
          items: [
            {
              id: 'q-saved',
              instrument: 'ipip50_ru',
              scores: { extraversion: 3.4, agreeableness: 4.1 },
              bands: {
                extraversion: { score: 3.4, low: 3.1, high: 3.7, sem: 0.18 },
                agreeableness: { score: 4.1, low: 3.8, high: 4.4, sem: 0.18 },
              },
              alpha_used: 0.79,
            },
          ],
        })
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload())
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
        pairs: [],
        ipc_pairs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    expect(await screen.findByText(/диапазоны баллов, не тип/)).toBeTruthy()
    expect(screen.getByText(/опубликованная α 0.79/)).toBeTruthy()
    expect(screen.getByText(/экстраверсия: 3.40/)).toBeTruthy()
    expect(screen.getByText(/диапазон \[3.10; 3.70\]/)).toBeTruthy()
    expect(screen.getByText(/IPIP-50, маркеры Большой пятёрки: диапазоны баллов, не тип/)).toBeTruthy()
    expect(screen.getAllByText(/± стандартная ошибка 0.18/).length).toBeGreaterThan(0)
    fireEvent.change(screen.getByLabelText('Инструмент'), { target: { value: 'ipip50_ru' } })
    expect(await screen.findByText(/Вы - душа любой вечеринки/)).toBeTruthy()
    expect(screen.getByText(/общественном достоянии/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Инструмент'), { target: { value: 'bfi2_ru' } })
    expect(await screen.findByText(/защищены авторским правом/)).toBeTruthy()
    const oversized = new File(['{}'], 'too-big.json', { type: 'application/json' })
    Object.defineProperty(oversized, 'size', { value: 1_048_577 })
    fireEvent.change(screen.getByLabelText('Локальный JSON с формулировками пунктов'), {
      target: { files: [oversized] },
    })
    expect((await screen.findByRole('alert')).textContent ?? '').toContain('Файл больше 1 МиБ')
    fireEvent.change(screen.getByLabelText('Инструмент'), { target: { value: 'hexaco_ru' } })
    expect(screen.queryByText(/Файл больше 1 МиБ/)).toBeNull()
    fireEvent.change(screen.getByLabelText('Инструмент'), { target: { value: 'bfi2_ru' } })
    const file = new File(
      [
        JSON.stringify({
          items: Array.from({ length: 60 }, (_, index) => `Локальный пункт ${index + 1}`),
        }),
      ],
      'local-prompts.json',
      { type: 'application/json' },
    )
    fireEvent.change(screen.getByLabelText('Локальный JSON с формулировками пунктов'), {
      target: { files: [file] },
    })
    await waitFor(() => {
      expect(document.body.textContent ?? '').toContain('Локальный пункт 1')
      expect(document.body.textContent ?? '').toContain('Локальный пункт 60')
    })
    expect(screen.getByLabelText('Пункт 1')).toBeTruthy()
  })

  it('shows a Russian run-starter when the profile or psych run is missing', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/profile-runs') && init?.method === 'POST') {
        return json({
          id: 'run-new',
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          status: 'completed',
        })
      }
      if (url.includes('/psych-runs') && init?.method === 'POST') {
        return json({
          id: 'psych-new',
          corpus_id: 'corp-1',
          snapshot_id: 'snap-1',
          status: 'completed',
        })
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
      if (url.includes('/participants/p-1/profile') && !url.includes('profile-settings')) {
        return json({ detail: 'profile_run_not_found' }, 404)
      }
      if (url.includes('/participants/p-1/psych') && !url.includes('/psych/')) {
        return json({ detail: 'psych_run_not_found' }, 404)
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        latest: null,
        runs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    await waitFor(() => {
      expect(screen.getByText('Профиль ещё не рассчитан')).toBeTruthy()
    })
    expect(screen.getByRole('button', { name: 'Рассчитать профиль' })).toBeTruthy()
    expect((document.body.textContent ?? '').includes('profile_run_not_found')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Рассчитать профиль' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(
          (call) =>
            String(call[0]).includes('/profile-runs') &&
            (call[1] as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true)
    })
    fireEvent.click(screen.getByRole('tab', { name: 'Наблюдаемая психология' }))
    await waitFor(() => {
      expect(screen.getByText('Наблюдаемый психопрофиль ещё не рассчитан')).toBeTruthy()
    })
    expect(screen.getByRole('button', { name: 'Рассчитать наблюдаемую психологию' })).toBeTruthy()
    expect((document.body.textContent ?? '').includes('psych_run_not_found')).toBe(false)
  })

  it('shows participant_not_found from consents instead of treating the list as empty', async () => {
    const fetchMock = mockFetch((url) => {
      if (url.includes('/psych/consents')) {
        return json({ detail: 'participant_not_found' }, 404)
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload())
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
        pairs: [],
        ipc_pairs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    await waitFor(() => {
      expect(screen.getByRole('alert').textContent ?? '').toContain('Участник не найден')
    })
    expect((document.body.textContent ?? '').includes('participant_not_found')).toBe(false)
    expect(screen.queryByRole('button', { name: 'Сохранить опросник' })).toBeNull()
  })

  it('restores questionnaire consent from listPsychConsents and renders grant errors in Russian', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/psych/consents')) {
        return json({
          corpus_id: 'corp-1',
          participant_id: 'p-1',
          items: [
            {
              id: 'cns-restored',
              instrument: 'bfi2_ru',
              granted_at: '2026-01-01T00:00:00Z',
              withdrawn_at: null,
              active: true,
            },
          ],
          active_consent_id: 'cns-restored',
        })
      }
      if (url.includes('/consents') && init?.method === 'POST') {
        return json({ detail: 'consent_required' }, 409)
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload())
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
        pairs: [],
        ipc_pairs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    const first = renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    expect(await screen.findByRole('button', { name: 'Сохранить опросник' })).toBeTruthy()
    first.unmount()

    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    expect(await screen.findByRole('button', { name: 'Сохранить опросник' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Дать согласие' }))
    await waitFor(() => {
      expect(screen.getByRole('alert').textContent ?? '').toContain('Нужно согласие участника')
    })
    expect((document.body.textContent ?? '').includes('consent_required')).toBe(false)
  })

  it('writes hours_visible and local_schema_extract through the visibility policy', async () => {
    const fetchMock = mockFetch((url, init) => {
      if (url.includes('/visibility-policy') && init?.method === 'PUT') {
        return json({ ...POLICY, ...(JSON.parse(String(init.body)) as Record<string, unknown>) })
      }
      if (url.includes('/profile-settings') && init?.method === 'PUT') {
        expect(url).toContain('/api/corpora/corp-1/participants/p-1/profile-settings')
        return json(SETTINGS)
      }
      if (url.includes('/profile-settings')) return json(SETTINGS)
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload())
      if (url.includes('/facts')) return json(factsPayload())
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Факты о человеке' }))
    const hours = await screen.findByLabelText('Показывать распределение по часам')
    const schema = screen.getByLabelText('Локальное извлечение схемы')
    fireEvent.click(hours)
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some((call) => {
          if (!String(call[0]).includes('/visibility-policy')) return false
          if ((call[1] as RequestInit | undefined)?.method !== 'PUT') return false
          const body = JSON.parse(String((call[1] as RequestInit).body)) as {
            hours_visible?: boolean
          }
          return body.hours_visible === false
        }),
      ).toBe(true)
    })
    fireEvent.click(schema)
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some((call) => {
          if (!String(call[0]).includes('/visibility-policy')) return false
          if ((call[1] as RequestInit | undefined)?.method !== 'PUT') return false
          const body = JSON.parse(String((call[1] as RequestInit).body)) as {
            local_schema_extract?: boolean
          }
          return body.local_schema_extract === true
        }),
      ).toBe(true)
    })
  })

  it('does not attach an in-flight grant to the participant switched to before it resolves', async () => {
    let releaseGrant: (() => void) | undefined
    let grantStarted = false
    const fetchMock = mockFetch(async (url, init) => {
      const participantId = url.includes('/participants/p-2/') ? 'p-2' : 'p-1'
      if (url.includes('/psych/consents')) {
        return json({
          corpus_id: 'corp-1',
          participant_id: participantId,
          items: [],
          active_consent_id: null,
        })
      }
      if (url.includes('/consents') && init?.method === 'POST') {
        grantStarted = true
        expect(url).toContain('/participants/p-1/consents')
        await new Promise<void>((resolve) => {
          releaseGrant = resolve
        })
        return json({
          id: 'cns-p1',
          corpus_id: 'corp-1',
          participant_id: 'p-1',
          purpose: 'questionnaire',
          text_version: 'v1',
          given_via: 'local_html',
          withdrawn_at: null,
        })
      }
      if (url.includes('/profile-settings')) {
        return json({ ...SETTINGS, participant_id: participantId })
      }
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload({ participant_id: participantId }))
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
        pairs: [],
        ipc_pairs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    const view = render(
      <QueryClientProvider client={client}>
        <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Дать согласие' }))
    await waitFor(() => {
      expect(grantStarted).toBe(true)
    })
    view.rerender(
      <QueryClientProvider client={client}>
        <ParticipantProfileSections corpusId="corp-1" participantId="p-2" snapshotId="snap-1" />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    releaseGrant?.()
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Дать согласие' })).toBeTruthy()
    })
    expect(screen.queryByRole('button', { name: 'Сохранить опросник' })).toBeNull()
    expect(client.getQueryData(['psych-consents', 'corp-1', 'p-2'])).toEqual({
      corpus_id: 'corp-1',
      participant_id: 'p-2',
      items: [],
      active_consent_id: null,
    })
  })

  it('does not wipe the next participant consent cache when an in-flight withdraw resolves', async () => {
    let releaseWithdraw: (() => void) | undefined
    let withdrawStarted = false
    const fetchMock = mockFetch(async (url, init) => {
      const participantId = url.includes('/participants/p-2/') ? 'p-2' : 'p-1'
      if (url.includes('/psych/consents')) {
        const consentId = participantId === 'p-2' ? 'cns-p2' : 'cns-p1'
        return json({
          corpus_id: 'corp-1',
          participant_id: participantId,
          items: [
            {
              id: consentId,
              instrument: 'bfi2_ru',
              granted_at: '2026-01-01T00:00:00Z',
              withdrawn_at: null,
              active: true,
            },
          ],
          active_consent_id: consentId,
        })
      }
      if (url.includes('/consents/') && url.includes('/withdraw') && init?.method === 'POST') {
        withdrawStarted = true
        expect(url).toContain('/consents/cns-p1/withdraw')
        await new Promise<void>((resolve) => {
          releaseWithdraw = resolve
        })
        return json({ id: 'cns-p1', withdrawn_at: '2026-01-02T00:00:00Z', suppressed: true })
      }
      if (url.includes('/profile-settings')) {
        return json({ ...SETTINGS, participant_id: participantId })
      }
      if (url.includes('/visibility-policy')) return json(POLICY)
      if (url.includes('/profile')) return json(profilePayload({ participant_id: participantId }))
      if (url.includes('/psych/settings')) {
        return json({
          corpus_id: 'corp-1',
          tier2_on: false,
          llm_act_coding_on: false,
          moral_discourse_others_on: false,
        })
      }
      return json({
        items: [],
        trials: [],
        sentences: [],
        stories: [],
        loops: [],
        competing: [],
        density: [],
        caps: [],
        discourse: [],
        discourse_hits: [],
        pairs: [],
        ipc_pairs: [],
      })
    })
    vi.stubGlobal('fetch', fetchMock)
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    })
    const view = render(
      <QueryClientProvider client={client}>
        <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Отозвать согласие' }))
    await waitFor(() => {
      expect(withdrawStarted).toBe(true)
    })
    view.rerender(
      <QueryClientProvider client={client}>
        <ParticipantProfileSections corpusId="corp-1" participantId="p-2" snapshotId="snap-1" />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('tab', { name: 'Наблюдаемая психология' }))
    expect(await screen.findByRole('button', { name: 'Сохранить опросник' })).toBeTruthy()
    releaseWithdraw?.()
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Сохранить опросник' })).toBeTruthy()
    })
    expect(client.getQueryData(['psych-consents', 'corp-1', 'p-2'])).toMatchObject({
      participant_id: 'p-2',
      active_consent_id: 'cns-p2',
    })
  })

  it('keeps W-7 recognition accuracy visible after rounds finish and shows the V-BAR-1 notice', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch((url) => {
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json(POLICY)
        if (url.includes('/profile')) return json(profilePayload())
        if (url.includes('/recognition?') || url.endsWith('/recognition')) {
          expect(url).toContain('snapshot_id=snap-1')
          expect(url).toContain('run_id=run-1')
          return json({
            corpus_id: 'corp-1',
            snapshot_id: 'snap-1',
            run_id: 'run-1',
            trials: [],
            recognition_accuracy: {
              n_correct: 7,
              n_total: 8,
              accuracy: 0.875,
              point_estimate: 0.875,
              meets_threshold: true,
              rounds_finished: true,
              wilson_95: { low: 0.53, high: 0.98 },
              clopper_pearson_95: { low: 0.47, high: 0.99 },
            },
          })
        }
        if (url.includes('/narrative-portrait')) {
          return json({
            participant_id: 'p-1',
            mode: 'templates',
            suppressed_barnum_count: 3,
            sentences: [{ text: 'Сказано о себе: работаю учителем.', evidence: [] }],
          })
        }
        if (url.includes('/psych/settings')) {
          return json({
            corpus_id: 'corp-1',
            tier2_on: false,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
        return json({ items: [], trials: [], sentences: [], stories: [] })
      }),
    )
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    expect(await screen.findByRole('heading', { name: 'Точность узнавания' })).toBeTruthy()
    const accuracyText = document.body.textContent ?? ''
    expect(accuracyText).toContain('Верно 7 из 8')
    expect(accuracyText).toContain('Точечная оценка: 0.875')
    expect(accuracyText).toContain('Интервал Уилсона 95%')
    expect(accuracyText).toContain('Интервал Клоппера–Пирсона 95%')
    expect(accuracyText).toContain('Порог проверки: достигнут')
    fireEvent.click(screen.getByRole('tab', { name: 'Словесный портрет' }))
    expect(await screen.findByText(/Скрыто шаблонов низкой специфичности/)).toBeTruthy()
    expect((document.body.textContent ?? '').includes('3')).toBe(true)
  })

  it('maps sign start/end spans into SourceDeepLink anchors and pins shown findings', async () => {
    const posted: Array<{ url: string; body: Record<string, unknown> }> = []
    const onOpenSourceAnchor = vi.fn()
    vi.stubGlobal(
      'fetch',
      mockFetch((url, init) => {
        if (url.includes('/investigations/pin-finding') && init?.method === 'POST') {
          const body = JSON.parse(String(init.body)) as Record<string, unknown>
          posted.push({ url, body })
          return json({ source_kind: 'profile_finding', source_id: body.source_id }, 201)
        }
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json(POLICY)
        if (url.includes('/profile')) {
          return json(
            profilePayload({
              findings: [
                {
                  id: 'f-joke',
                  participant_id: 'p-1',
                  kind: 'p9_jokes',
                  subject_key: 'tone_signs',
                  payload: {
                    items: [
                      {
                        sign_key: 'laugh',
                        evidence: [{ message_id: 'm-sign', start: 1, end: 3 }],
                      },
                    ],
                    reactions: [
                      {
                        reaction_key: 'thanks',
                        evidence: [{ message_id: 'm-react', start: 0, end: 2 }],
                      },
                    ],
                  },
                  state: 'shown',
                  evidence: [],
                  counter: [],
                },
                {
                  id: 'f-word',
                  participant_id: 'p-1',
                  kind: 'own_word',
                  subject_key: 'ладно',
                  payload: { state: 'shown' },
                  state: 'shown',
                  evidence: [{ message_id: 'm-w', revision_id: 'r-w', span_start: 0, span_end: 5 }],
                  counter: [],
                },
              ],
            }),
          )
        }
        if (url.includes('/psych/settings')) {
          return json({
            corpus_id: 'corp-1',
            tier2_on: false,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
        return json({ items: [], trials: [], sentences: [], stories: [] })
      }),
    )
    renderWithQuery(
      <ParticipantProfileSections
        corpusId="corp-1"
        participantId="p-1"
        snapshotId="snap-1"
        onOpenSourceAnchor={onOpenSourceAnchor}
      />,
    )
    const signButton = await screen.findByRole('button', { name: 'm-sign' })
    fireEvent.click(signButton)
    expect(onOpenSourceAnchor).toHaveBeenCalledWith({
      corpusId: 'corp-1',
      snapshotId: 'snap-1',
      messageId: 'm-sign',
      revisionId: undefined,
      startCodepoint: 1,
      endCodepoint: 3,
    })
    fireEvent.click(screen.getByRole('button', { name: 'm-react' }))
    expect(onOpenSourceAnchor).toHaveBeenLastCalledWith({
      corpusId: 'corp-1',
      snapshotId: 'snap-1',
      messageId: 'm-react',
      revisionId: undefined,
      startCodepoint: 0,
      endCodepoint: 2,
    })
    const pinButtons = screen.getAllByRole('button', { name: 'Закрепить в исследовании' })
    const jokePin = pinButtons.find((button) => (button as HTMLButtonElement).disabled)
    expect(jokePin).toBeTruthy()
    expect(jokePin?.getAttribute('title')).toBe(
      'Нет закреплённых ссылок на первоисточник в записи вывода',
    )
    fireEvent.click(jokePin as HTMLButtonElement)
    expect(posted).toHaveLength(0)
    const wordPin = pinButtons.find((button) => !(button as HTMLButtonElement).disabled)
    fireEvent.click(wordPin as HTMLButtonElement)
    await waitFor(() => {
      expect(posted).toHaveLength(1)
    })
    expect(posted[0].url).toContain('/api/corpora/corp-1/investigations/pin-finding')
    expect(posted[0].body).toMatchObject({
      snapshot_id: 'snap-1',
      source_kind: 'profile_finding',
      source_id: 'f-word',
      title: 'Своё слово: ладно',
    })
    expect(await screen.findByText('Вывод закреплён в исследовании.')).toBeTruthy()
  })

  it('maps a 422 pin error with no snapshot-pinned spans into Russian without English leak', async () => {
    vi.stubGlobal(
      'fetch',
      mockFetch((url, init) => {
        if (url.includes('/investigations/pin-finding') && init?.method === 'POST') {
          return json({ detail: 'Finding has no snapshot-pinned evidence spans.' }, 422)
        }
        if (url.includes('/profile-settings')) return json(SETTINGS)
        if (url.includes('/visibility-policy')) return json(POLICY)
        if (url.includes('/profile')) {
          return json(
            profilePayload({
              findings: [
                {
                  id: 'f-if',
                  participant_id: 'p-1',
                  kind: 'if_then',
                  subject_key: 'вопрос',
                  payload: {},
                  state: 'shown',
                  evidence: [{ message_id: 'm-1', revision_id: 'r-1', span_start: 0, span_end: 4 }],
                  counter: [],
                },
              ],
            }),
          )
        }
        if (url.includes('/psych/settings')) {
          return json({
            corpus_id: 'corp-1',
            tier2_on: false,
            llm_act_coding_on: false,
            moral_discourse_others_on: false,
          })
        }
        if (url.includes('/psych/consents')) return json(EMPTY_CONSENTS)
        return json({ items: [], trials: [], sentences: [], stories: [] })
      }),
    )
    renderWithQuery(
      <ParticipantProfileSections corpusId="corp-1" participantId="p-1" snapshotId="snap-1" />,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Закрепить в исследовании' }))
    expect(
      await screen.findByText('У этого вывода нет привязанных к снимку фрагментов первоисточника.'),
    ).toBeTruthy()
    expect((document.body.textContent ?? '').includes('Finding has no snapshot-pinned evidence spans')).toBe(
      false,
    )
  })
})
