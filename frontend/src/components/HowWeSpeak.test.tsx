import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { fetchToneStance, mapToneErrorRu, readToneErrorMessage } from '../api/toneClient'
import { HowWeSpeak } from './HowWeSpeak'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const CORPUS = 'corpus-1'
const SNAPSHOT = 'snapshot-1'

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function envelope(payload: Record<string, unknown>) {
  return {
    corpus_id: CORPUS,
    snapshot_id: SNAPSHOT,
    message_badges: [],
    form01: { badge: null, allowed: false, form: 'FORM-01' },
    ...payload,
  }
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId={SNAPSHOT} annotationSetId="set-1" />
    </QueryClientProvider>,
  )
}

function stubToneFetch() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      expect(url.includes('snapshot_id=snapshot-1') || url.includes('/tone/facts/build') || url.includes('/tone/change') || url.includes('/tone/dictionary')).toBeTruthy()
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          facts_ready: true,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/overview')) {
        return json(
          envelope({
            census: {
              primary_median: 0.22,
              primary_p05: 0.1,
              primary_p95: 0.34,
              manski_lower: 0.18,
              manski_upper: 0.41,
              unresolved_material: true,
              published: true,
              state: 'ready',
            },
            cue_counts: {
              days: [{ activity_day: 12, messages: 8, cue_counts: { laugh: 3, ellipsis: 2 } }],
              unit: 'cue_count',
              tone_share: null,
              form: 'DEF-10',
            },
            coverage: { named: 7, total: 11 },
            reading_count: 420,
          }),
        )
      }
      if (url.includes('/tone/signs')) {
        return json(envelope({ items: [{ sign_key: '))', sign_kind: 'smile', uses: 4 }] }))
      }
      if (url.includes('/tone/dictionary')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          items: [
            {
              id: 'dict-claim-1',
              sign_key: '))',
              gloss: 'улыбка в этом чате',
              participant_id: null,
              supersedes_id: null,
              status: 'active',
            },
          ],
        })
      }
      if (url.includes('/tone/phrases')) {
        return json(
          envelope({
            catchphrases: [],
            rituals: [],
            stories: [],
            lexical_lifecycle: [],
          }),
        )
      }
      if (url.includes('/tone/reactions') && !url.includes('/tone/reaction-glosses')) {
        return json(
          envelope({
            level: 1,
            named: 7,
            total: 11,
            coverage: 'Telegram назвал 7 из 11 реакций',
            kind_missing: 0,
            cards: [
              {
                reaction_key: '👍',
                level: 1,
                posterior: { support: 0.4, unclear: 0.2 },
                named_counts: { support: 3, unclear: 1 },
                named: 4,
                total: 6,
                unnamed: 2,
                coverage: 'Telegram назвал 4 из 6 реакций',
              },
            ],
          }),
        )
      }
      if (url.includes('/tone/arcs')) {
        return json(
          envelope({
            arcs: [],
            before_after_transitions: [],
            message_count: 8,
            talk_count: 2,
            tone_share_per_day: null,
            form: 'FORM-09',
          }),
        )
      }
      if (url.includes('/tone/follow-ups')) {
        return json(
          envelope({
            form: 'FORM-10',
            wording: 'следом',
            causal: false,
            act_count: 5,
            estimand_1_descriptive: {
              after_class_counts: { никто_не_ответил: 2 },
              answered_within_60: 3,
              никто_не_ответил: 2,
              unanswered_or_late: 2,
              reply_rate: 0.6,
              matched_controls: 4,
              control_answered_within_60: 2,
              note: 'описательный исход формы, не доля тона',
            },
            estimand_2_uptake: {
              warmth_or_laughter_marked: 1,
              unmarked: 2,
              unresolved: 2,
              manski: {
                manski_lower: 0.2,
                manski_upper: 0.6,
                unresolved: 2,
                unresolved_share: 0.4,
                imputed_as_zero: false,
                silence_is_consensus: false,
              },
              talk_again: {},
              silence_is_consensus: false,
              imputed_missing_as_zero: false,
            },
            items: [],
          }),
        )
      }
      if (url.includes('/tone/change')) {
        return json(
          envelope({
            status: 'available',
            form: 'FORM-12',
            within_stratum: 0.04,
            compositional: -0.01,
            unresolved_for_cues: 0,
            manski_bounds: {
              form: 'FORM-12b',
              diff_lower: -0.08,
              diff_upper: 0.11,
              contains_zero: true,
              screen: 'не видно с учётом пропусков',
            },
          }),
        )
      }
      if (url.includes('/tone/lsm')) {
        return json(
          envelope({
            status: 'hidden',
            shown: false,
            form: 'FORM-20',
            person_ranking: null,
          }),
        )
      }
      if (url.includes('/tone/voices')) {
        return json(envelope({ counts: { quote: 3 }, shares: { quote: 1 }, form: 'FORM-22' }))
      }
      if (url.includes('/tone/irony-pairs')) {
        return json(
          envelope({
            items: [],
            candidate_count: 2,
            owner_confirmed_count: 1,
            owner_confirmed_rate: 0.5,
            form: 'FORM-23',
          }),
        )
      }
      if (url.includes('/tone/frames')) {
        return json(envelope({ topics: { спор: { ирония: 2 } }, form: 'FORM-24' }))
      }
      if (url.includes('/tone/chills')) {
        return json(envelope({ items: [], candidate_count: 0, form: 'FORM-29' }))
      }
      if (url.includes('/tone/shapes')) {
        return json(envelope({ items: [{ talk_id: 't1', archetype: 'обмен', n_messages: 4 }], form: 'FORM-26' }))
      }
      if (url.includes('/tone/shifts')) {
        return json(envelope({ items: [{ lemma: 'ладно', period_a: 'a', period_b: 'b' }], form: 'FORM-25' }))
      }
      if (url.includes('/tone/stickers')) {
        return json(
          envelope({
            items: [{ reaction_key: 'sticker:1', uses: 2, gloss: null, caption: null, polarity: null }],
            other: 0,
            state: 'ok',
            form: 'FORM-31',
          }),
        )
      }
      if (url.includes('/tone/cascades')) {
        return json(envelope({ counts: { messages: 3, cascades: 1 }, form: 'FORM-32' }))
      }
      if (url.includes('/tone/stance')) {
        if (!url.includes('src=') || !url.includes('dst=')) {
          return json(envelope({ state: 'unavailable', reason: 'pair_required' }))
        }
        return json(
          envelope({
            state: 'ok',
            hard_pos: 2,
            hard_neg: 1,
            weak_pos: 3,
            weak_neg: 0,
            unresolved: 1,
          }),
        )
      }
      if (url.includes('/epistemic/challenge-packets/')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          packet_id: 'packet-1',
          claim_id: 'dict-claim-1',
          support: [],
          contradict: { status: 'none_found', search_coverage: 4, spans: [] },
          competing: [{ text: 'Тема эпизода могла дать тот же рисунок.' }],
          barnum_specificity: { score: 0.5, is_barnum_generic: false },
          split_half: { stable: true },
          base_rate: { rate: 0.2 },
          state: 'ready',
        })
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
}

it('renders Russian overview, DEF-01/DEF-09 marks, Manski callout, and cue counts only', async () => {
  stubToneFetch()
  const { container } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Как мы говорим')
  })
  await waitFor(() => {
    expect(container.textContent).toContain('Неразрешённые чтения существенны')
  })
  expect(container.textContent).toContain('так прочёл владелец')
  expect(container.textContent).toContain('посчитанный признак')
  expect(container.textContent).toContain('прочтение владельца')
  expect(container.textContent).toContain('оценка доли с диапазоном')
  expect(container.textContent).toContain('пометка владельца')
  expect(container.textContent).toContain('Неразрешённые чтения существенны')
  expect(container.textContent).toContain('Основная медиана')
  expect(container.textContent).toContain('Верхняя граница Мански')
  expect(container.textContent).toContain('только число признаков')
  expect(container.textContent).toContain('laugh: 3')
  expect(container.textContent).not.toContain('census-share')
  expect(container.querySelectorAll('button').length).toBeGreaterThan(0)
  expect(
    [...container.querySelectorAll('button')].some((button) => button.textContent === 'Оспорить этот вывод'),
  ).toBeFalsy()
  expect(container.textContent?.includes('дневная доля тона') || container.textContent?.includes('без дневной доли тона')).toBeTruthy()
  expect(container.querySelector('[data-tone-badge]')).toBeFalsy()
  expect(container.textContent).not.toContain('значок тона')
  expect(container.querySelector('[data-message-tone]')).toBeFalsy()
})

it('shows reaction named/total coverage and never ranks who reacts most', async () => {
  stubToneFetch()
  const { container, getByRole } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Обзор и перепись')
  })
  fireEvent.click(getByRole('tab', { name: 'Реакции' }))
  await waitFor(() => {
    expect(container.textContent).toContain('7 / 11')
  })
  expect(container.textContent).toContain('Названо 4 из 6')
  expect(container.textContent).toContain('нет заранее заданной тональности')
  expect(container.textContent).not.toContain('кто реагирует чаще всех')
  expect(container.textContent).not.toContain('чаще всех')
  expect(
    [...container.querySelectorAll('button')].some((button) => button.textContent === 'Оспорить этот вывод'),
  ).toBeFalsy()
})

it('switches Wave 6 frontier tabs and keeps follow-up form separate from Manski bounds', async () => {
  stubToneFetch()
  const { container, getByRole } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Динамика и сдвиги')
  })
  fireEvent.click(getByRole('tab', { name: 'Динамика и сдвиги' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Никто не ответил')
  })
  expect(container.textContent).toContain('Границы Мански для принятия')
  expect(container.textContent).toContain('Форма следом')

  fireEvent.click(getByRole('tab', { name: 'Расширенные слои' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Голоса и ирония')
  })
  fireEvent.click(getByRole('tab', { name: 'Рамки' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Рамки тем')
  })
  fireEvent.click(getByRole('tab', { name: 'Стикеры' }))
  await waitFor(() => {
    expect(container.textContent).toContain('sticker:1')
  })
})

it('shows unread Manski upper bound and census reading-count states without treating missing primary as zero', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          facts_ready: true,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/overview')) {
        return json(
          envelope({
            census: {
              primary_median: null,
              primary_p05: null,
              primary_p95: null,
              manski_lower: 0,
              manski_upper: 1,
              unresolved_material: true,
              published: false,
              state: 'unread',
            },
            cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
            coverage: { named: 0, total: 0 },
            reading_count: 0,
          }),
        )
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Перепись ещё не прочитана')
  })
  expect(container.textContent).toContain('Верхняя граница Мански')
  expect(container.textContent).toContain('100 из 100')
  expect(container.textContent).toContain('Неразрешённые чтения существенны')
  expect(container.textContent).not.toContain('Основная медиана 0 из 100')
})

it('shows too-few and не больше N census states from reading_count', async () => {
  const renderWithCount = async (readingCount: number) => {
    cleanup()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/tone/compute/status')) {
          return json({
            corpus_id: CORPUS,
            snapshot_id: SNAPSHOT,
            facts_ready: true,
            watermark: null,
            llm_queue: { total: 0, by_status: {} },
            model_lane: { enabled: false },
          })
        }
        if (url.includes('/tone/overview')) {
          return json(
            envelope({
              census: {
                primary_median: 0.2,
                primary_p05: 0.1,
                primary_p95: 0.3,
                manski_lower: 0.1,
                manski_upper: 0.44,
                unresolved_material: false,
                published: readingCount >= 400,
                state: 'ready',
              },
              cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
              coverage: { named: 0, total: 0 },
              reading_count: readingCount,
            }),
          )
        }
        return json({ detail: `unmocked ${url}` }, 404)
      }),
    )
    return renderPage()
  }

  const few = await renderWithCount(40)
  await waitFor(() => {
    expect(few.container.textContent).toContain('меньше 100')
  })

  const mid = await renderWithCount(180)
  await waitFor(() => {
    expect(mid.container.textContent).toContain('Не больше 44 из 100')
  })
  expect(mid.container.textContent).toContain('от 100 до 399')
})

it('opens challenge packets only from real dictionary claim ids', async () => {
  stubToneFetch()
  const fetchMock = globalThis.fetch as ReturnType<typeof vi.fn>
  const { container, getByRole } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Знаки и словарь')
  })
  fireEvent.click(getByRole('tab', { name: 'Знаки и словарь' }))
  await waitFor(() => {
    expect(container.textContent).toContain('улыбка в этом чате')
  })
  fireEvent.click(getByRole('button', { name: 'Оспорить этот вывод' }))
  await waitFor(() => {
    expect(
      fetchMock.mock.calls.some((call) => String(call[0]).includes('/challenge-packets/dict-claim-1')),
    ).toBeTruthy()
  })
  expect(
    fetchMock.mock.calls.some((call) => String(call[0]).includes('/challenge-packets/census-share')),
  ).toBeFalsy()
  expect(
    fetchMock.mock.calls.some((call) => String(call[0]).includes('/challenge-packets/set-1')),
  ).toBeFalsy()
})

it('hides Level 0 Dirichlet shares and shows the community-data note', async () => {
  stubToneFetch()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          facts_ready: true,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/overview')) {
        return json(
          envelope({
            census: {
              primary_median: 0.22,
              primary_p05: 0.1,
              primary_p95: 0.34,
              manski_lower: 0.18,
              manski_upper: 0.41,
              unresolved_material: false,
              published: true,
              state: 'ready',
            },
            cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
            coverage: { named: 7, total: 11 },
            reading_count: 420,
          }),
        )
      }
      if (url.includes('/tone/reactions')) {
        return json(
          envelope({
            level: 0,
            named: 7,
            total: 11,
            coverage: 'Telegram назвал 7 из 11 реакций',
            kind_missing: 0,
            cards: [
              {
                reaction_key: '👍',
                level: 0,
                posterior: { support: 0.4, unclear: 0.2 },
                named_counts: { support: 1, unclear: 1 },
                named: 2,
                total: 3,
                unnamed: 1,
                note: 'мало данных сообщества',
                coverage: 'Telegram назвал 2 из 3 реакций',
              },
            ],
          }),
        )
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container, getByRole } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Реакции')
  })
  fireEvent.click(getByRole('tab', { name: 'Реакции' }))
  await waitFor(() => {
    expect(container.textContent).toContain('мало данных сообщества')
  })
  expect(container.textContent).not.toContain('поддержка: 40 из 100')
})

it('formats Kitagawa deltas and shows FORM-12b when the missingness interval covers zero', async () => {
  stubToneFetch()
  const { container, getByRole } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Динамика и сдвиги')
  })
  fireEvent.click(getByRole('tab', { name: 'Динамика и сдвиги' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Сравнить периоды')
  })
  fireEvent.click(getByRole('button', { name: 'Сравнить периоды' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Внутри слоёв: +4 из 100')
  })
  expect(container.textContent).toContain('Смена состава: -1 из 100')
  expect(container.textContent).toContain('не видно с учётом пропусков')
  expect(container.textContent).not.toContain('JSON')
  expect(container.textContent).not.toContain('diff_lower')
})

it('reads /tone/stance unavailable pair_required and parses FastAPI JSON detail errors', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tone/stance')) {
        expect(url).toContain('snapshot_id=snapshot-1')
        return json(
          envelope({
            state: 'unavailable',
            reason: 'pair_required',
          }),
        )
      }
      return json({ detail: 'stance requires both src and dst' }, 422)
    }),
  )
  const stance = await fetchToneStance(CORPUS, SNAPSHOT)
  expect(stance.state).toBe('unavailable')
  expect(stance.reason).toBe('pair_required')

  const message = await readToneErrorMessage(
    json({ detail: [{ loc: ['query', 'src'], msg: 'field required' }] }, 422),
  )
  expect(message).toContain('query.src: field required')
  const plain = await readToneErrorMessage(json({ detail: 'packet_suppressed' }, 422))
  expect(plain).toBe('packet_suppressed')
})

it('parses live /tone/change fraction strings and shows FORM-12b without NaN', async () => {
  stubToneFetch()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          facts_ready: true,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/overview')) {
        return json(
          envelope({
            census: {
              primary_median: 0.22,
              primary_p05: 0.1,
              primary_p95: 0.34,
              manski_lower: 0.18,
              manski_upper: 0.41,
              unresolved_material: false,
              published: true,
              state: 'ready',
            },
            cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
            coverage: { named: 7, total: 11 },
            reading_count: 420,
          }),
        )
      }
      if (url.includes('/tone/arcs')) {
        return json(
          envelope({
            arcs: [],
            before_after_transitions: [],
            message_count: 8,
            talk_count: 2,
            tone_share_per_day: null,
            form: 'FORM-09',
          }),
        )
      }
      if (url.includes('/tone/follow-ups')) {
        return json(
          envelope({
            form: 'FORM-10',
            wording: 'следом',
            causal: false,
            act_count: 5,
            estimand_1_descriptive: {
              after_class_counts: { никто_не_ответил: 2 },
              answered_within_60: 3,
              никто_не_ответил: 2,
              unanswered_or_late: 2,
              reply_rate: 0.6,
              matched_controls: 4,
              control_answered_within_60: 2,
              note: 'описательный исход формы, не доля тона',
            },
            estimand_2_uptake: {
              warmth_or_laughter_marked: 1,
              unmarked: 2,
              unresolved: 2,
              manski: {
                manski_lower: 0.2,
                manski_upper: 0.6,
                unresolved: 2,
                unresolved_share: 0.4,
                imputed_as_zero: false,
                silence_is_consensus: false,
              },
              talk_again: {},
              silence_is_consensus: false,
              imputed_missing_as_zero: false,
            },
            items: [],
          }),
        )
      }
      if (url.includes('/tone/lsm')) {
        return json(envelope({ status: 'hidden', shown: false, form: 'FORM-20', person_ranking: null }))
      }
      if (url.includes('/tone/change')) {
        return json(
          envelope({
            status: 'available',
            form: 'FORM-12',
            within_stratum: '0/1',
            compositional: '0/1',
            unresolved_for_cues: 0,
            manski_bounds: {
              diff_lower: '-1/10',
              diff_upper: '1/10',
              crosses_zero: true,
            },
          }),
        )
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container, getByRole } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Динамика и сдвиги')
  })
  fireEvent.click(getByRole('tab', { name: 'Динамика и сдвиги' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Сравнить периоды')
  })
  fireEvent.click(getByRole('button', { name: 'Сравнить периоды' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Внутри слоёв: 0 из 100')
  })
  expect(container.textContent).toContain('Смена состава: 0 из 100')
  expect(container.textContent).toContain('не видно с учётом пропусков')
  expect(container.textContent).not.toContain('NaN')
  expect(container.textContent).not.toContain('Границы Мански: нет оценки')
})

it('picks stance partners from the corpus roster when participants are listed', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/participants') && url.includes('snapshot_id=snapshot-1')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          participants: [
            {
              id: 'person-a',
              display_name: 'Анна',
              initials: 'А',
              snapshot_message_count: 3,
              linked_accounts_count: 1,
              live_claim_count: 0,
            },
            {
              id: 'person-b',
              display_name: 'Борис',
              initials: 'Б',
              snapshot_message_count: 2,
              linked_accounts_count: 1,
              live_claim_count: 0,
            },
          ],
        })
      }
      if (url.includes('/tone/compute/status')) {
        return json({
          corpus_id: CORPUS,
          snapshot_id: SNAPSHOT,
          facts_ready: true,
          watermark: null,
          llm_queue: { total: 0, by_status: {} },
          model_lane: { enabled: false },
        })
      }
      if (url.includes('/tone/stance')) {
        if (!url.includes('src=') || !url.includes('dst=')) {
          return json(envelope({ state: 'unavailable', reason: 'pair_required' }))
        }
        return json(
          envelope({
            state: 'ok',
            hard_pos: 2,
            hard_neg: 1,
            weak_pos: 3,
            weak_neg: 0,
            unresolved: 1,
          }),
        )
      }
      return json({ detail: `unmocked ${url}` }, 404)
    }),
  )
  const { container, getByRole, getByLabelText } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Расширенные слои')
  })
  fireEvent.click(getByRole('tab', { name: 'Расширенные слои' }))
  fireEvent.click(getByRole('tab', { name: 'Позиция пары' }))
  const first = await waitFor(() => {
    const control = getByLabelText('Первый участник')
    expect(control.tagName).toBe('SELECT')
    return control
  })
  fireEvent.change(first, { target: { value: 'person-a' } })
  fireEvent.change(getByLabelText('Второй участник'), { target: { value: 'person-b' } })
  await waitFor(() => {
    expect(container.textContent).toContain('Жёсткое согласие: 2')
  })
})

it('shows honest stance pair_required copy and pair counts after both ids are entered', async () => {
  stubToneFetch()
  const { container, getByRole, getByLabelText } = renderPage()
  await waitFor(() => {
    expect(container.textContent).toContain('Расширенные слои')
  })
  fireEvent.click(getByRole('tab', { name: 'Расширенные слои' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Позиция пары')
  })
  fireEvent.click(getByRole('tab', { name: 'Позиция пары' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Пара не выбрана или слой недоступен')
  })
  fireEvent.change(getByLabelText('Первый участник'), { target: { value: 'person-a' } })
  fireEvent.change(getByLabelText('Второй участник'), { target: { value: 'person-b' } })
  await waitFor(() => {
    expect(container.textContent).toContain('Жёсткое согласие: 2')
  })
  expect(container.textContent).toContain('Неразрешённых: 1')
})

it('creates a census set from the overview card and reads shares when readings exist', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/tone/compute/status')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        facts_ready: true,
        watermark: null,
        llm_queue: { total: 0, by_status: {} },
        model_lane: { enabled: false },
      })
    }
    if (url.includes('/tone/census/sets') && init?.method === 'POST') {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        annotation_set_id: 'set-created',
        name: 'Перепись тона',
        target_size: 400,
        status: 'open',
      })
    }
    if (url.includes('/tone/census/sets')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        items: [],
        latest_set_id: null,
      })
    }
    if (url.includes('/tone/overview')) {
      return json(
        envelope({
          census: {
            primary_median: 0.22,
            primary_p05: 0.1,
            primary_p95: 0.34,
            manski_lower: 0.18,
            manski_upper: 0.41,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
          cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
          coverage: { named: 7, total: 11 },
          reading_count: 420,
        }),
      )
    }
    if (url.includes('/tone/census/shares')) {
      expect(url).toContain('annotation_set_id=set-created')
      return json(
        envelope({
          annotation_set_id: 'set-created',
          cells: {},
          share: {
            primary_median: 0.31,
            primary_p05: 0.2,
            primary_p95: 0.4,
            manski_lower: 0.2,
            manski_upper: 0.45,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
        }),
      )
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const { container, getByRole } = render(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId={SNAPSHOT} />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(container.textContent).toContain('Создать набор переписи')
  })
  fireEvent.click(getByRole('button', { name: 'Создать набор переписи' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Активный набор переписи: set-created')
  })
  await waitFor(() => {
    expect(container.textContent).toContain('Основная медиана 31 из 100')
  })
})

it('drops a created census set id when snapshotId changes so snapshot B is never queried with snapshot A set', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const snapshotId = url.includes('snapshot_id=snapshot-2') ? 'snapshot-2' : SNAPSHOT
    if (url.includes('/tone/compute/status')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: snapshotId,
        facts_ready: true,
        watermark: null,
        llm_queue: { total: 0, by_status: {} },
        model_lane: { enabled: false },
      })
    }
    if (url.includes('/tone/census/sets') && init?.method === 'POST') {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        annotation_set_id: 'set-created',
        name: 'Перепись тона',
        target_size: 400,
        status: 'open',
      })
    }
    if (url.includes('/tone/census/sets')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: snapshotId,
        items: [],
        latest_set_id: null,
      })
    }
    if (url.includes('/tone/overview')) {
      return json({
        ...envelope({
          census: {
            primary_median: 0.22,
            primary_p05: 0.1,
            primary_p95: 0.34,
            manski_lower: 0.18,
            manski_upper: 0.41,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
          cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
          coverage: { named: 7, total: 11 },
          reading_count: 420,
        }),
        snapshot_id: snapshotId,
      })
    }
    if (url.includes('/tone/census/shares')) {
      expect(url).not.toContain('snapshot_id=snapshot-2')
      expect(url).toContain('annotation_set_id=set-created')
      return json(
        envelope({
          annotation_set_id: 'set-created',
          cells: {},
          share: {
            primary_median: 0.31,
            primary_p05: 0.2,
            primary_p95: 0.4,
            manski_lower: 0.2,
            manski_upper: 0.45,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
        }),
      )
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const view = render(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId={SNAPSHOT} />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Создать набор переписи')
  })
  fireEvent.click(view.getByRole('button', { name: 'Создать набор переписи' }))
  await waitFor(() => {
    expect(view.container.textContent).toContain('Активный набор переписи: set-created')
  })

  view.rerender(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId="snapshot-2" />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Набор переписи ещё не выбран')
  })
  expect(view.container.textContent).not.toContain('set-created')
  expect(
    fetchMock.mock.calls.some((call) => {
      const url = String(call[0])
      return url.includes('snapshot_id=snapshot-2') && url.includes('annotation_set_id=set-created')
    }),
  ).toBe(false)
})

it('keeps an in-flight census create bound to the snapshot that started it', async () => {
  let releaseCreate: (() => void) | undefined
  let createStarted = false
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const snapshotId = url.includes('snapshot_id=snapshot-2') ? 'snapshot-2' : SNAPSHOT
    if (url.includes('/tone/compute/status')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: snapshotId,
        facts_ready: true,
        watermark: null,
        llm_queue: { total: 0, by_status: {} },
        model_lane: { enabled: false },
      })
    }
    if (url.includes('/tone/census/sets') && init?.method === 'POST') {
      createStarted = true
      const body = JSON.parse(String(init.body)) as { snapshot_id: string }
      expect(body.snapshot_id).toBe(SNAPSHOT)
      await new Promise<void>((resolve) => {
        releaseCreate = resolve
      })
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        annotation_set_id: 'set-created',
        name: 'Перепись тона',
        target_size: 400,
        status: 'open',
      })
    }
    if (url.includes('/tone/census/sets')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: snapshotId,
        items: [],
        latest_set_id: null,
      })
    }
    if (url.includes('/tone/overview')) {
      return json({
        ...envelope({
          census: {
            primary_median: 0.22,
            primary_p05: 0.1,
            primary_p95: 0.34,
            manski_lower: 0.18,
            manski_upper: 0.41,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
          cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
          coverage: { named: 7, total: 11 },
          reading_count: 420,
        }),
        snapshot_id: snapshotId,
      })
    }
    if (url.includes('/tone/census/shares')) {
      expect(url).not.toContain('snapshot_id=snapshot-2')
      return json(
        envelope({
          annotation_set_id: 'set-created',
          cells: {},
          share: {
            primary_median: 0.31,
            primary_p05: 0.2,
            primary_p95: 0.4,
            manski_lower: 0.2,
            manski_upper: 0.45,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
        }),
      )
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const view = render(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId={SNAPSHOT} />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Создать набор переписи')
  })
  fireEvent.click(view.getByRole('button', { name: 'Создать набор переписи' }))
  await waitFor(() => {
    expect(createStarted).toBe(true)
  })

  view.rerender(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId="snapshot-2" />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(view.container.textContent).toContain('Набор переписи ещё не выбран')
  })
  releaseCreate?.()
  await waitFor(() => {
    expect(view.container.textContent).toContain('Набор переписи ещё не выбран')
  })
  expect(view.container.textContent).not.toContain('set-created')
  expect(
    fetchMock.mock.calls.some((call) => {
      const url = String(call[0])
      return url.includes('snapshot_id=snapshot-2') && url.includes('annotation_set_id=set-created')
    }),
  ).toBe(false)
})

it('loads latest_set_id on remount without annotationSetId and passes it to overview and shares', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.includes('/tone/compute/status')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        facts_ready: true,
        watermark: null,
        llm_queue: { total: 0, by_status: {} },
        model_lane: { enabled: false },
      })
    }
    if (url.includes('/tone/census/sets')) {
      expect(url).toContain('snapshot_id=snapshot-1')
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        items: [
          {
            id: 'set-persisted',
            snapshot_id: SNAPSHOT,
            status: 'open',
            reading_count: 420,
            created_at: '2026-01-01T00:00:00Z',
          },
        ],
        latest_set_id: 'set-persisted',
      })
    }
    if (url.includes('/tone/overview')) {
      return json(
        envelope({
          census: {
            primary_median: 0.22,
            primary_p05: 0.1,
            primary_p95: 0.34,
            manski_lower: 0.18,
            manski_upper: 0.41,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
          cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
          coverage: { named: 7, total: 11 },
          reading_count: 420,
        }),
      )
    }
    if (url.includes('/tone/census/shares')) {
      return json(
        envelope({
          annotation_set_id: 'set-persisted',
          cells: {},
          share: {
            primary_median: 0.31,
            primary_p05: 0.2,
            primary_p95: 0.4,
            manski_lower: 0.2,
            manski_upper: 0.45,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
        }),
      )
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const { container } = render(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId={SNAPSHOT} />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(container.textContent).toContain('Активный набор переписи: set-persisted')
  })
  await waitFor(() => {
    expect(
      fetchMock.mock.calls.some((call) => {
        const url = String(call[0])
        return url.includes('/tone/overview') && url.includes('annotation_set_id=set-persisted')
      }),
    ).toBe(true)
    expect(
      fetchMock.mock.calls.some((call) => {
        const url = String(call[0])
        return url.includes('/tone/census/shares') && url.includes('annotation_set_id=set-persisted')
      }),
    ).toBe(true)
  })
  expect(
    fetchMock.mock.calls.some((call) => String(call[0]).includes('/tone/census/sets')),
  ).toBe(true)
})

it('maps spaced tone backend errors and raw English or HTTP strings to Russian', () => {
  expect(mapToneErrorRu(new Error('snapshot not found'))).toBe('Снимок не найден.')
  expect(mapToneErrorRu(new Error('annotation set not found'))).toBe('Набор разметки не найден.')
  expect(mapToneErrorRu(new Error('resource not found'))).toBe('Ресурс не найден.')
  expect(mapToneErrorRu(new Error('tone facts required'))).toBe(
    'Сначала нужны признаки тона для этого снимка.',
  )
  expect(mapToneErrorRu(new Error('invalid tone request'))).toBe('Запрос тона составлен неверно.')
  expect(mapToneErrorRu(new Error('corpus not found'))).toBe('Корпус не найден.')
  expect(mapToneErrorRu(new Error('participant not found'))).toBe('Участник не найден.')
  expect(mapToneErrorRu(new Error('not found'))).toBe('Не найдено.')
  expect(mapToneErrorRu(new Error('HTTP 404'))).toBe('Не удалось выполнить запрос.')
  expect(mapToneErrorRu(new Error('http 503'))).toBe('Не удалось выполнить запрос.')
  expect(mapToneErrorRu(new Error('unmocked /tone/overview'))).toBe('Не удалось выполнить запрос.')
  expect(mapToneErrorRu(new Error('Снимок недоступен'))).toBe('Снимок недоступен')
})

it('invalidates sibling tone queries after rebuild, shows rebuild errors, and tab errors instead of perpetual loading', async () => {
  let overviewCalls = 0
  let signsCalls = 0
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/tone/compute/status')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        facts_ready: true,
        watermark: null,
        llm_queue: { total: 0, by_status: {} },
        model_lane: { enabled: false },
      })
    }
    if (url.includes('/tone/facts/build') && init?.method === 'POST') {
      return json({ detail: 'invalid_request' }, 422)
    }
    if (url.includes('/tone/overview')) {
      overviewCalls += 1
      return json(
        envelope({
          census: {
            primary_median: 0.22,
            primary_p05: 0.1,
            primary_p95: 0.34,
            manski_lower: 0.18,
            manski_upper: 0.41,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
          cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
          coverage: { named: 0, total: 0 },
          reading_count: 0,
        }),
      )
    }
    if (url.includes('/tone/signs') || url.includes('/tone/dictionary') || url.includes('/tone/phrases')) {
      signsCalls += 1
      return json({ detail: 'run_not_found' }, 404)
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const invalidateSpy = vi.spyOn(client, 'invalidateQueries')
  const { container, getByRole } = render(
    <QueryClientProvider client={client}>
      <HowWeSpeak corpusId={CORPUS} snapshotId={SNAPSHOT} annotationSetId="set-1" />
    </QueryClientProvider>,
  )
  await waitFor(() => {
    expect(container.textContent).toContain('Перепись ещё не прочитана')
  })
  fireEvent.click(getByRole('button', { name: 'Пересчитать признаки тона' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Не удалось пересчитать признаки тона')
  })
  expect(container.querySelector('[role="alert"]')).toBeTruthy()
  expect(container.textContent).toContain('Запрос составлен неверно')
  expect(overviewCalls).toBeGreaterThan(0)

  fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/tone/compute/status')) {
      return json({
        corpus_id: CORPUS,
        snapshot_id: SNAPSHOT,
        facts_ready: true,
        watermark: null,
        llm_queue: { total: 0, by_status: {} },
        model_lane: { enabled: false },
      })
    }
    if (url.includes('/tone/facts/build') && init?.method === 'POST') {
      return json(
        envelope({
          status: 'completed',
          written: 1,
        }),
      )
    }
    if (url.includes('/tone/overview')) {
      overviewCalls += 1
      return json(
        envelope({
          census: {
            primary_median: 0.22,
            primary_p05: 0.1,
            primary_p95: 0.34,
            manski_lower: 0.18,
            manski_upper: 0.41,
            unresolved_material: false,
            published: true,
            state: 'ready',
          },
          cue_counts: { days: [], unit: 'cue_count', tone_share: null, form: 'DEF-10' },
          coverage: { named: 0, total: 0 },
          reading_count: 0,
        }),
      )
    }
    if (url.includes('/tone/signs') || url.includes('/tone/dictionary') || url.includes('/tone/phrases')) {
      signsCalls += 1
      return json({ detail: 'run_not_found' }, 404)
    }
    return json({ detail: `unmocked ${url}` }, 404)
  })
  fireEvent.click(getByRole('button', { name: 'Пересчитать признаки тона' }))
  await waitFor(() => {
    const keys = invalidateSpy.mock.calls.map((call) => JSON.stringify(call[0]?.queryKey ?? call[0]))
    expect(keys.some((key) => key.includes('tone-signs'))).toBe(true)
    expect(keys.some((key) => key.includes('tone-arcs'))).toBe(true)
    expect(keys.some((key) => key.includes('tone-voices'))).toBe(true)
  })

  fireEvent.click(getByRole('tab', { name: 'Знаки и словарь' }))
  await waitFor(() => {
    expect(container.textContent).toContain('Знаки недоступны для этого снимка')
  })
  expect(container.textContent).not.toContain('Загружаем знаки…')
  expect(container.querySelector('[role="alert"]')).toBeTruthy()
  expect(signsCalls).toBeGreaterThan(0)
})
