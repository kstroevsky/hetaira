import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Corpus, OwnerGoalRead, OwnerReportRead, OwnerStepRead } from '../api/types'
import { OwnerPlanPanel } from './OwnerPlanPanel'

beforeEach(() => {
  vi.setSystemTime(new Date('2026-01-21T12:00:00Z'))
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const corpora: Corpus[] = [
  {
    id: 'c-new',
    name: 'Новый архив',
    language: 'ru',
    source_type: 'mixed',
    privacy_policy: 'LOCAL_ONLY',
    is_validated_language: true,
    created_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 'c-old',
    name: 'Старый архив',
    language: 'ru',
    source_type: 'mixed',
    privacy_policy: 'LOCAL_ONLY',
    is_validated_language: true,
    created_at: '2025-01-01T00:00:00Z',
  },
]

const people = {
  corpus_id: 'c-new',
  snapshot_id: 's1',
  participants: [
    {
      id: 'p-me',
      display_name: 'Анна',
      initials: 'АН',
      snapshot_message_count: 12,
      linked_accounts_count: 0,
      live_claim_count: 0,
    },
    {
      id: 'p-bot',
      display_name: 'HelperBot',
      initials: 'HE',
      snapshot_message_count: 3,
      linked_accounts_count: 0,
      live_claim_count: 0,
    },
    {
      id: 'p-other',
      display_name: 'Борис',
      initials: 'БО',
      snapshot_message_count: 8,
      linked_accounts_count: 0,
      live_claim_count: 0,
    },
  ],
}

const profile = {
  id: 'prof-1',
  corpus_id: 'c-new',
  participant_id: 'p-me',
  display_name: 'Анна',
  include_linked_accounts: true,
  ignored_participant_ids: ['p-bot'],
  ignored_participants: [{ participant_id: 'p-bot', display_name: 'HelperBot' }],
  timezone: 'UTC',
  suggested_ignored: [{ participant_id: 'p-bot', display_name: 'HelperBot' }],
  created_at: '2026-01-02T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
}

function report(overrides?: Partial<OwnerReportRead>): OwnerReportRead {
  return {
    archive_last_message_at: '2026-01-20T10:00:00+00:00',
    archive_age_days: 3,
    corpus_id: 'c-new',
    snapshot_id: 's1',
    window_days: 28,
    warnings: [],
    replay_available: false,
    position: {
      measures: [
        {
          key: 'messages',
          label: 'Сообщения',
          mine: { value: 12, count: 12, cases: 12 },
          earlier: { value: 9, count: 9, cases: 9 },
          group: { median: 8, q1: 5, q3: 11, people: 12 },
          group_note: null,
        },
        {
          key: 'reply_share',
          label: 'Доля сообщений с ответом в течение суток',
          mine: { value: null, count: 2, cases: 4 },
          earlier: { value: null, count: 1, cases: 3 },
          group: null,
          group_note: 'слишком мало людей для сравнения',
        },
      ],
      group_size: 4,
      group_note: 'слишком мало людей для сравнения',
    },
    pattern: {
      note: 'Так бывает в этом чате в среднем. Это внимание, а не уважение, и это не доказывает причину.',
      people: 4,
      messages: 40,
      kinds: [],
    },
    community: {
      current: {
        start: '2025-12-23T10:00:00+00:00',
        end: '2026-01-20T10:00:00+00:00',
        people_who_wrote: 4,
        top_ten_share: { value: null, count: 20, cases: 40 },
        newcomers: 1,
        newcomers_answered: { value: null, count: 0, cases: 1 },
        newcomers_unknown: 0,
        new_in_core: 0,
        core_history_complete: false,
      },
      earlier: null,
      newcomer_note: null,
      goal: 'Цель для сообщества: новые люди в активном ядре.',
    },
    trend: {
      weeks: [
        {
          start: '2026-01-13T00:00:00+00:00',
          end: '2026-01-20T00:00:00+00:00',
          people_who_replied_to_me: 2,
          people_i_replied_to: 3,
          questions_answered_first: 1,
        },
      ],
      note: 'Такие числа часто заметно меняются и сами по себе. По ним нельзя сказать, что шаг сработал.',
    },
    notes: ['Проверка на прошлых данных для этого архива ещё не запускалась'],
    ...overrides,
  }
}

const goal: OwnerGoalRead = {
  id: 'g1',
  corpus_id: 'c-new',
  kind: 'helpful',
  text: null,
  status: 'active',
  closed_at: null,
  created_at: '2026-01-02T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
}

function step(overrides?: Partial<OwnerStepRead>): OwnerStepRead {
  return {
    id: 'st1',
    corpus_id: 'c-new',
    goal_id: 'g1',
    week_start: '2026-01-19',
    kind: 'reply_someone_new',
    snapshot_id: 's1',
    if_text: 'Если увижу сообщение от человека, которому давно не отвечал(а)',
    then_text: 'то отвечу кнопкой «Ответить».',
    shared_work_text: null,
    reasons: [
      {
        text: 'Люди, которые отвечали большему числу разных собеседников, в следующем месяце получали ответы от большего числа людей',
        kind: 'study',
        numbers: {},
      },
      {
        text: 'Связь слабая и держится около месяца. Пишите, только если правда есть что сказать.',
        kind: 'caution',
        numbers: {},
      },
    ],
    candidates: [{ participant_id: 'p-other', display_name: 'Борис' }],
    chosen_participant_id: null,
    state: 'proposed',
    note: null,
    decided_at: null,
    finished_at: null,
    created_at: '2026-01-19T00:00:00Z',
    updated_at: '2026-01-19T00:00:00Z',
    ...overrides,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function renderPanel(corpusId = 'c-new') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <OwnerPlanPanel corpusId={corpusId} snapshotId="s1" corpora={corpora} onClose={() => {}} />
    </QueryClientProvider>,
  )
}

describe('OwnerPlanPanel', () => {
  it('shows loading, then the missing-profile form with copy and a person pick', async () => {
    let release: (() => void) | undefined
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/assistant/profile') && (!init?.method || init.method === 'GET')) {
          await held
          return json(
            {
              detail: {
                code: 'assistant_profile_missing',
                message: 'Профиль ещё не создан.',
                suggested_ignored: [{ participant_id: 'p-bot', display_name: 'HelperBot' }],
              },
            },
            404,
          )
        }
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/profile') && init?.method === 'PUT') {
          return json(profile)
        }
        return json({ detail: 'unexpected' }, 500)
      }),
    )

    renderPanel()
    expect(screen.getAllByText('Загружаем план…').length).toBeGreaterThan(0)
    release?.()
    expect(await screen.findByText('Сначала отметьте, кто вы в этом чате')).toBeVisible()
    expect(screen.getByText('Перенести план из другого корпуса')).toBeVisible()
    fireEvent.click(screen.getByRole('option', { name: 'Анна' }))
    expect(screen.getByRole('option', { name: 'Анна' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить, кто я' }))
    await waitFor(() => {
      expect(vi.mocked(fetch)).toHaveBeenCalledWith(
        '/api/corpora/c-new/assistant/profile',
        expect.objectContaining({ method: 'PUT' }),
      )
    })
  })

  it('shows an error with retry', async () => {
    let fail = true
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) {
          if (fail) return json({ detail: { code: 'boom', message: 'Сервер недоступен' } }, 500)
          return json(profile)
        }
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals')) return json([])
        if (url.includes('/assistant/steps')) return json([])
        return json({})
      }),
    )
    renderPanel()
    expect(await screen.findByRole('alert')).toHaveTextContent('Сервер недоступен')
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Повторить' }))
    expect(await screen.findByText('Цели пока нет. Можно выбрать одну.')).toBeVisible()
  })

  it('shows no goal, no steps, old archive and too little data', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) {
          return json(
            report({
              archive_age_days: 20,
              warnings: [
                {
                  code: 'stale',
                  text: 'Архиву больше двух недель, цифры могли измениться',
                },
              ],
            }),
          )
        }
        if (url.includes('/assistant/goals')) return json([])
        if (url.includes('/assistant/steps')) return json([])
        return json({})
      }),
    )
    renderPanel()
    expect(await screen.findByText('Архиву больше двух недель, цифры могли измениться')).toBeVisible()
    expect(screen.getByText('Последнее сообщение: 20 января 2026 г.')).toBeVisible()
    expect(screen.queryByText('Последнее сообщение: 20 января 2026 г..')).toBeNull()
    expect(screen.getByText('Цели пока нет. Можно выбрать одну.')).toBeVisible()
    expect(screen.getByText('Сначала выберите одну цель. Без неё шаги не составляются.')).toBeVisible()
    expect(screen.getAllByText('слишком мало людей для сравнения').length).toBeGreaterThan(0)
    expect(screen.getByText('2 из 4')).toBeVisible()
  })

  it('plans steps, picks a person and applies every allowed step change', async () => {
    let current = step()
    const work = step({
      id: 'st2',
      kind: 'shared_work',
      if_text: 'Если до конца недели никто не возьмётся',
      then_text: 'то я сделаю полезное дело.',
      candidates: [],
      reasons: [
        { text: 'Одно дело на неделю.', kind: 'chat', numbers: {} },
        { text: 'Берите только то, что правда закончите.', kind: 'caution', numbers: {} },
      ],
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report({ position: { ...report().position, group_note: null, group_size: 12 } }))
        if (url.includes('/assistant/goals') && (!init?.method || init.method === 'GET')) {
          return json([goal])
        }
        if (url.endsWith('/assistant/steps?limit=100')) return json(current.id ? [current, work] : [])
        if (url.includes('/assistant/steps/plan')) return json([current, work])
        if (url.includes('/assistant/steps/st1') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body)) as Partial<OwnerStepRead>
          current = { ...current, ...body, chosen_participant_id: body.chosen_participant_id ?? current.chosen_participant_id }
          return json(current)
        }
        if (url.includes('/assistant/steps/st2') && init?.method === 'PATCH') {
          const body = JSON.parse(String(init.body)) as Partial<OwnerStepRead>
          Object.assign(work, body)
          return json(work)
        }
        if (url.includes('/assistant/goals') && init?.method === 'POST') return json(goal, 201)
        return json({ detail: `unexpected ${url}` }, 500)
      }),
    )

    const errors: string[] = []
    vi.spyOn(console, 'error').mockImplementation((...args) => {
      errors.push(args.map(String).join(' '))
    })

    renderPanel()
    expect(await screen.findByText('Связь слабая и держится около месяца. Пишите, только если правда есть что сказать.')).toBeVisible()
    expect(screen.queryByText(/Люди, которые отвечали большему числу/)).toBeNull()
    fireEvent.click(screen.getAllByRole('button', { name: 'Почему этот шаг' })[0])
    expect(screen.getByText(/Люди, которые отвечали большему числу/)).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Борис' }))
    await waitFor(() => expect(current.chosen_participant_id).toBe('p-other'))

    fireEvent.click(screen.getAllByRole('button', { name: 'Принять' })[0])
    await waitFor(() => expect(current.state).toBe('accepted'))
    fireEvent.click(screen.getByRole('button', { name: 'Сделано' }))
    await waitFor(() => expect(current.state).toBe('done'))

    const workField = screen.getByLabelText('Одно полезное дело')
    fireEvent.change(workField, { target: { value: 'Сводка недели' } })
    fireEvent.blur(workField)
    await waitFor(() => expect(work.shared_work_text).toBe('Сводка недели'))
    fireEvent.click(screen.getByRole('button', { name: 'Принять' }))
    await waitFor(() => expect(work.state).toBe('accepted'))
    fireEvent.click(screen.getByRole('button', { name: 'Пропустить' }))
    await waitFor(() => expect(work.state).toBe('skipped'))

    expect(errors.filter((line) => /duplicate key/i.test(line))).toEqual([])
  })

  it('shows the shared-work question without gluing the unfinished if-clause', async () => {
    const question = 'Какое одно полезное дело для чата вы закончите на этой неделе?'
    const work = step({
      id: 'st2',
      kind: 'shared_work',
      if_text: 'Если до конца недели никто не возьмётся,',
      then_text: question,
      shared_work_text: null,
      candidates: [],
      reasons: [{ text: 'Берите только то, что успеете закончить за неделю.', kind: 'caution', numbers: {} }],
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals')) return json([goal])
        if (url.includes('/assistant/steps')) return json([work])
        return json({})
      }),
    )
    renderPanel()
    expect((await screen.findAllByText(question)).length).toBeGreaterThan(0)
    expect(screen.queryByText(`Если до конца недели никто не возьмётся, ${question}`)).toBeNull()
  })

  it('skips a proposed step', async () => {
    let current = step()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals')) return json([goal])
        if (url.includes('/assistant/steps/st1') && init?.method === 'PATCH') {
          current = { ...current, state: 'skipped' }
          return json(current)
        }
        if (url.includes('/assistant/steps')) return json([current])
        return json({})
      }),
    )
    renderPanel()
    fireEvent.click(await screen.findByRole('button', { name: 'Пропустить' }))
    await waitFor(() => expect(current.state).toBe('skipped'))
    expect(await screen.findByText('Пропущен')).toBeVisible()
  })

  it('creates a goal and shows no steps yet', async () => {
    let goals: OwnerGoalRead[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals') && (!init?.method || init.method === 'GET')) {
          return json(goals)
        }
        if (url.includes('/assistant/goals') && init?.method === 'POST') {
          goals = [goal]
          return json(goal, 201)
        }
        if (url.includes('/assistant/steps')) return json([])
        return json({})
      }),
    )
    renderPanel()
    expect(await screen.findByText('Цели пока нет. Можно выбрать одну.')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Поставить цель' }))
    expect(await screen.findByText('Шагов на этой неделе ещё нет.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Составить шаги' })).toBeVisible()
  })

  it('offers to plan this week when only earlier steps exist', async () => {
    const previous = step({
      id: 'st-old',
      week_start: '2026-01-12',
      state: 'done',
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals')) return json([goal])
        if (url.includes('/assistant/steps')) return json([previous])
        return json({})
      }),
    )
    renderPanel()
    expect(await screen.findByText('Шагов на этой неделе ещё нет.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Составить шаги' })).toBeVisible()
    expect(screen.getByText(/Прежние шаги|Прежних шагов/)).toBeVisible()
    expect(screen.getByText(/Если увижу сообщение от человека/)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Принять' })).toBeNull()
  })

  it('shows pattern effects, ranges and the owner counts', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) {
          return json(
            report({
              pattern: {
                note: 'Так бывает в этом чате в среднем. Это внимание, а не уважение, и это не доказывает причину.',
                people: 8,
                messages: 320,
                kinds: [
                  {
                    kind: 'long',
                    label: '30 или больше слов',
                    messages: 160,
                    effects: {
                      reaction: {
                        effect: 0.17,
                        low: 0.12,
                        high: 0.22,
                        mine: { count: 12, cases: 40 },
                      },
                    },
                  },
                ],
              },
            }),
          )
        }
        if (url.includes('/assistant/goals')) return json([goal])
        if (url.includes('/assistant/steps')) return json([])
        return json({})
      }),
    )
    renderPanel()
    expect(
      await screen.findByText('Так бывает в этом чате в среднем. Это внимание, а не уважение, и это не доказывает причину.'),
    ).toBeVisible()
    expect(screen.getByText('30 или больше слов')).toBeVisible()
    expect(
      screen.getByText('реакция: +17,0 п.п. (от +12,0 до +22,0 п.п.); у вас: 12 из 40'),
    ).toBeVisible()
    expect(screen.queryByText(/works for you|работает для вас/i)).toBeNull()
  })

  it('ignores a late response after the corpus changes', async () => {
    let release: (() => void) | undefined
    const held = new Promise<void>((resolve) => {
      release = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url.includes('/corpora/c-new/assistant/profile')) {
          await held
          return json(profile)
        }
        if (url.includes('/corpora/c-old/assistant/profile')) {
          return json(
            {
              detail: {
                code: 'assistant_profile_missing',
                message: 'Профиль ещё не создан.',
                suggested_ignored: [],
              },
            },
            404,
          )
        }
        if (url.includes('/participants')) {
          return json({ ...people, corpus_id: url.includes('c-old') ? 'c-old' : 'c-new' })
        }
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals')) return json([goal])
        if (url.includes('/assistant/steps')) return json([step()])
        return json({})
      }),
    )

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = render(
      <QueryClientProvider client={client}>
        <OwnerPlanPanel corpusId="c-new" snapshotId="s1" corpora={corpora} onClose={() => {}} />
      </QueryClientProvider>,
    )
    view.rerender(
      <QueryClientProvider client={client}>
        <OwnerPlanPanel corpusId="c-old" snapshotId="s1" corpora={corpora} onClose={() => {}} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Сначала отметьте, кто вы в этом чате')).toBeVisible()
    release?.()
    await waitFor(() => {
      expect(screen.queryByText('Вы отмечены как Анна. Часовой пояс: UTC.')).toBeNull()
    })
    expect(screen.getByText('Сначала отметьте, кто вы в этом чате')).toBeVisible()
  })

  it('offers new steps after closing a goal and choosing another in the same week', async () => {
    const firstGoal = { ...goal }
    const secondGoal: OwnerGoalRead = {
      ...goal,
      id: 'g2',
      kind: 'welcome_people',
      created_at: '2026-01-21T12:00:00Z',
      updated_at: '2026-01-21T12:00:00Z',
    }
    let goals: OwnerGoalRead[] = [firstGoal]
    let steps: OwnerStepRead[] = [step()]
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        if (url.includes('/assistant/profile')) return json(profile)
        if (url.includes('/participants')) return json(people)
        if (url.includes('/assistant/report')) return json(report())
        if (url.includes('/assistant/goals') && (!init?.method || init.method === 'GET')) {
          return json(goals)
        }
        if (url.includes('/assistant/goals/g1') && init?.method === 'PATCH') {
          goals = [{ ...firstGoal, status: 'closed', closed_at: '2026-01-21T12:00:00Z' }]
          steps = steps.map((item) =>
            item.goal_id === 'g1' && item.state === 'proposed' ? { ...item, state: 'skipped' } : item,
          )
          return json(goals[0])
        }
        if (url.includes('/assistant/goals') && init?.method === 'POST') {
          goals = [
            { ...firstGoal, status: 'closed', closed_at: '2026-01-21T12:00:00Z' },
            secondGoal,
          ]
          return json(secondGoal, 201)
        }
        if (url.includes('/assistant/steps')) return json(steps)
        return json({ detail: `unexpected ${url}` }, 500)
      }),
    )
    renderPanel()
    expect(await screen.findByText(/Если увижу сообщение от человека/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Закрыть цель' }))
    expect(await screen.findByText('Цели пока нет. Можно выбрать одну.')).toBeVisible()
    fireEvent.change(screen.getByRole('combobox', { name: 'Цель' }), {
      target: { value: 'welcome_people' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Поставить цель' }))
    expect(await screen.findByText('Сейчас: Встречать новых людей')).toBeVisible()
    expect(screen.getByText('Шагов на этой неделе ещё нет.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Составить шаги' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Принять' })).toBeNull()
    expect(screen.queryByText(/Если увижу сообщение от человека/)).toBeNull()
  })
})
