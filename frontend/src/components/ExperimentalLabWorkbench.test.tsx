import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { getLabSettings, mapLabErrorRu } from '../api/labClient'
import { ExperimentalLabWorkbench } from './ExperimentalLabWorkbench'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

type LabSettingsMock = {
  lab_enabled: boolean
  clinical_signals: boolean
  cognitive_complexity: boolean
  sensitivity_triggers: boolean
  comparative_rankings: boolean
  csd_patterns: boolean
  bradley_terry: boolean
  cutler_breiman: boolean
  signed_balance: boolean
  consent_text_version: string | null
  consented_at: string | null
}

const OFF_SETTINGS: LabSettingsMock = {
  lab_enabled: false,
  clinical_signals: false,
  cognitive_complexity: false,
  sensitivity_triggers: false,
  comparative_rankings: false,
  csd_patterns: false,
  bradley_terry: false,
  cutler_breiman: false,
  signed_balance: false,
  consent_text_version: null,
  consented_at: null,
}

const ON_SETTINGS: LabSettingsMock = {
  ...OFF_SETTINGS,
  lab_enabled: true,
  clinical_signals: true,
  cognitive_complexity: true,
  sensitivity_triggers: true,
  comparative_rankings: true,
  csd_patterns: true,
  bradley_terry: true,
  cutler_breiman: true,
  signed_balance: true,
  consent_text_version: 'lab-consent-ru@0.1.0',
  consented_at: '2024-03-01T00:00:00+00:00',
}

const SNAPSHOTS = [
  {
    id: 'snap-1',
    corpus_id: 'c1',
    parent_snapshot_id: null,
    manifest_hash: 'abc',
    message_count: 12,
    label: 'latest',
    is_latest: true,
    created_at: '2024-03-01T00:00:00Z',
  },
]

const ROSTER = {
  corpus_id: 'c1',
  snapshot_id: 'snap-1',
  participants: [
    {
      id: 'p1',
      display_name: 'Анна',
      initials: 'А',
      snapshot_message_count: 40,
      linked_accounts_count: 1,
      live_claim_count: 0,
    },
    {
      id: 'p2',
      display_name: 'Борис',
      initials: 'Б',
      snapshot_message_count: 36,
      linked_accounts_count: 1,
      live_claim_count: 0,
    },
  ],
}

function json(data: unknown, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function labPath(url: string): boolean {
  return url.includes('/experimental-lab/')
}

function analyticalLabPath(url: string): boolean {
  return (
    url.includes('/e1-clinical') ||
    url.includes('/e2-cognitive') ||
    url.includes('/e3-sensitivity') ||
    url.includes('/e4-rankings') ||
    url.includes('/frontier/')
  )
}

function renderLab(corpusId = 'c1', snapshotId = 'snap-1') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ExperimentalLabWorkbench corpusId={corpusId} snapshotId={snapshotId} />
    </QueryClientProvider>,
  )
}

async function revealNumbers() {
  fireEvent.click(await screen.findByRole('button', { name: 'Показать число' }))
}

function bannedSurface(text: string) {
  expect(text).not.toMatch(/депресси/i)
  expect(text).not.toMatch(/суицид/i)
  expect(text).not.toMatch(/suicide/i)
  expect(text).not.toMatch(/IQ\s*[:=]?\s*\d/i)
  expect(text).not.toMatch(/айкью\s*\d/i)
  expect(text).not.toMatch(/риск\w*\s+суицид/i)
}

it('keeps the default-OFF consent screen from calling E1–E4 or frontier routes', async () => {
  const urls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      urls.push(url)
      if (url.includes('/experimental-lab/settings')) return json(OFF_SETTINGS)
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  expect(await screen.findByText('Включить лабораторию')).toBeTruthy()
  expect(screen.getByText(/не диагнозы, не IQ/)).toBeTruthy()
  expect(screen.queryByText('E1 Языковые сигналы')).toBeNull()
  expect(screen.queryByText('Запустить Wave 4 (E1–E4)')).toBeNull()
  expect(urls.some(analyticalLabPath)).toBe(false)
  expect(urls.some((url) => url.includes('/experimental-lab/settings'))).toBe(true)
  bannedSurface(document.body.textContent ?? '')
})

it('keeps enable disabled at 3/4 boxes and PUTs settings only after all four', async () => {
  const puts: Array<{ url: string; body: Record<string, unknown> }> = []
  let settings: LabSettingsMock = { ...OFF_SETTINGS }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url.includes('/experimental-lab/settings') && (init?.method ?? 'GET') === 'GET') {
        return json(settings)
      }
      if (url.includes('/experimental-lab/settings') && init?.method === 'PUT') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        puts.push({ url, body })
        settings = { ...ON_SETTINGS, clinical_signals: false, cognitive_complexity: false, sensitivity_triggers: false, comparative_rankings: false, csd_patterns: false, bradley_terry: false, cutler_breiman: false, signed_balance: false }
        return json(settings)
      }
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants')) return json(ROSTER)
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  const enable = await screen.findByRole('button', { name: 'Включить лабораторию' })
  expect(enable).toHaveProperty('disabled', true)
  const boxes = screen.getAllByRole('checkbox')
  expect(boxes).toHaveLength(4)
  fireEvent.click(boxes[0])
  fireEvent.click(boxes[1])
  fireEvent.click(boxes[2])
  expect(enable).toHaveProperty('disabled', true)
  expect(puts).toHaveLength(0)
  fireEvent.click(boxes[3])
  expect(enable).toHaveProperty('disabled', false)
  fireEvent.click(enable)
  await waitFor(() => expect(puts).toHaveLength(1))
  expect(puts[0].url).toContain('/api/corpora/c1/experimental-lab/settings')
  expect(puts[0].body.lab_enabled).toBe(true)
  expect(puts[0].body.consent_box_signals_not_diagnoses).toBe(true)
  expect(puts[0].body.consent_box_competing_explanations).toBe(true)
  expect(puts[0].body.consent_box_default_off_and_erasable).toBe(true)
  expect(puts[0].body.consent_box_isolated_from_portraits).toBe(true)
  expect(await screen.findByText('Выключить лабораторию')).toBeTruthy()
})

it('renders enabled E1 caveats, E4 CI overlap, CSD Helmich, signed-balance census note, and disable/wipe', async () => {
  const calls: Array<{ url: string; method: string }> = []
  let settings: LabSettingsMock = { ...ON_SETTINGS }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      calls.push({ url, method })
      if (url.includes('/experimental-lab/settings') && method === 'GET') return json(settings)
      if (url.includes('/experimental-lab/settings') && method === 'PUT') {
        const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
        settings = { ...settings, ...body, lab_enabled: body.lab_enabled === false ? false : settings.lab_enabled }
        if (body.lab_enabled === false) settings = { ...OFF_SETTINGS }
        return json(settings)
      }
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      if (url.includes('/e1-clinical')) {
        return json({
          run_id: 'run-1',
          items: [
            {
              id: 'e1-1',
              participant_id: 'p1',
              signal_key: 'absolutist_rate',
              window_start_day: 20,
              window_end_day: 33,
              baseline_median: 0.04,
              window_median: 0.09,
              mad: 0.01,
              effect: 5,
              boot_low: 0.02,
              boot_high: 0.08,
              days_baseline: 20,
              days_window: 12,
              state: 'shown',
              competing: {
                ppv_caveat:
                  'положительная прогностическая ценность неизвестна; базовую частоту в этом чате мы не знаем',
                explanations: ['рабочая нагрузка или экзамен / дедлайн', 'событие всего чата'],
              },
              evidence: null,
            },
          ],
        })
      }
      if (url.includes('/e4-rankings')) {
        return json({
          run_id: 'run-1',
          archetype_key: 'bridge_broker',
          items: [
            {
              id: 'r1',
              participant_id: 'p1',
              archetype_key: 'bridge_broker',
              n_days: 24,
              raw_rate: 0.2,
              shrunk_theta: 0.18,
              shrink_weight: 0.7,
              sucra: 0.62,
              rank_ci_low: 1,
              rank_ci_high: 3,
              tier: 'overlap',
              p_top3: 0.8,
              rankogram: null,
              state: 'shown',
              evidence: { caveat: 'Это роль в этом архиве, не оценка человека.' },
            },
            {
              id: 'r2',
              participant_id: 'p2',
              archetype_key: 'bridge_broker',
              n_days: 22,
              raw_rate: 0.19,
              shrunk_theta: 0.17,
              shrink_weight: 0.68,
              sucra: 0.58,
              rank_ci_low: 2,
              rank_ci_high: 4,
              tier: 'overlap',
              p_top3: 0.7,
              rankogram: null,
              state: 'shown',
              evidence: { caveat: 'Это роль в этом архиве, не оценка человека.' },
            },
          ],
        })
      }
      if (url.includes('/frontier/csd')) {
        return json({
          run_id: 'run-2',
          items: [
            {
              id: 'csd-1',
              participant_id: 'p1',
              signal_key: 'activity',
              window_start_day: 40,
              window_end_day: 53,
              var_base: 1.2,
              var_window: 2.4,
              acf_base: 0.1,
              acf_window: 0.4,
              boot_low: 0.2,
              boot_high: 1.1,
              state: 'shown',
              competing: {
                helmich_caveat:
                  'ранние предупреждающие сигналы в психопатологии не готовы к клиническому использованию (Helmich 2024); это экспериментальный паттерн ряда, не оценка состояния',
                explanations: [
                  'рабочая перегрузка или дедлайн',
                  'ссора или конфликтная нить',
                  'событие всего чата',
                ],
              },
              evidence: { chat_wide_joint_rise: true },
            },
          ],
        })
      }
      if (url.includes('/frontier/signed-balance')) {
        return json({
          run_id: 'run-2',
          id: 'bal-1',
          state: 'shown',
          t_ppp: 4,
          t_ppm: 2,
          t_pmm: 1,
          t_mmm: 0,
          balance_rate: 0.57,
          low: 0.4,
          high: 0.7,
          null_p: 0.2,
          directed_status_share: 0.1,
          manski_low: 0.3,
          manski_high: 0.8,
          frustration_index: 0.2,
          caveat:
            'Баланс считается только по проверенным жёстким знакам переписи. Слабые речевые намёки в треугольники не входят.',
        })
      }
      if (url.includes('/e2-cognitive') || url.includes('/e3-sensitivity')) {
        return json({ run_id: 'run-1', items: [] })
      }
      if (url.includes('/frontier/bradley-terry')) {
        return json({ run_id: 'run-2', board_key: 'uptake', items: [] })
      }
      if (url.includes('/frontier/archetypes')) {
        return json({ run_id: 'run-2', corners: [], people: [], caveat: null })
      }
      if (url.includes('/experimental-lab/derived') && method === 'DELETE') {
        return json({ corpus_id: 'c1', snapshot_id: 'snap-1', deleted: 3 })
      }
      if (labPath(url)) return json({ detail: { message: 'run_not_found' } }, 404)
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  expect(await screen.findByText(/положительная прогностическая ценность неизвестна/)).toBeTruthy()
  expect(screen.getByText(/Конкурирующие неклинические объяснения/)).toBeTruthy()
  expect(screen.getByText('Выключить лабораторию')).toBeTruthy()
  expect(screen.getByText('Удалить производные данные лаборатории')).toBeTruthy()
  expect(screen.queryByText('0,04')).toBeNull()
  await revealNumbers()
  expect(await screen.findByText('0,04')).toBeTruthy()
  expect(screen.getByText(/0,02–0,08/)).toBeTruthy()

  fireEvent.click(screen.getByRole('tab', { name: 'E4 Сравнительные таблицы' }))
  expect(await screen.findByText(/интервалы рангов пересекаются/)).toBeTruthy()
  expect(screen.queryByText(/1,0–3,0/)).toBeNull()
  await revealNumbers()
  expect(screen.getByText(/1,0–3,0/)).toBeTruthy()

  fireEvent.click(screen.getByRole('tab', { name: 'Ранние сдвиги (CSD)' }))
  expect(await screen.findByText(/Helmich 2024/)).toBeTruthy()
  expect(
    await screen.findByText(/Конкурирующие неклинические объяснения:.*событие всего чата/),
  ).toBeTruthy()
  expect(screen.getByText(/не личный паттерн/)).toBeTruthy()
  expect(screen.queryByText('Wave 6 CSD')).toBeNull()

  fireEvent.click(screen.getByRole('tab', { name: 'Знаковый баланс треугольников' }))
  expect(await screen.findByText(/проверенным жёстким знакам переписи/)).toBeTruthy()
  expect(screen.getByText(/проверенные знаки переписи Q3/)).toBeTruthy()
  expect(screen.queryByText('+++')).toBeNull()
  await revealNumbers()
  expect(await screen.findByText('+++')).toBeTruthy()
  expect(screen.getByText(/0,40–0,70/)).toBeTruthy()
  expect(screen.getByText('0,20')).toBeTruthy()
  expect(screen.queryByText('Wave 6 Bradley–Terry')).toBeNull()
  expect(screen.getByRole('tab', { name: 'Отклик в диалоге (Брэдли–Терри)' })).toBeTruthy()

  bannedSurface(document.body.textContent ?? '')

  fireEvent.click(screen.getByText('Удалить производные данные лаборатории'))
  await waitFor(() =>
    expect(calls.some((item) => item.method === 'DELETE' && item.url.includes('/derived'))).toBe(
      true,
    ),
  )

  fireEvent.click(screen.getByText('Выключить лабораторию'))
  expect(await screen.findByText('Включить лабораторию')).toBeTruthy()
})

it('issues zero analytical lab GETs after disabling the laboratory', async () => {
  const calls: Array<{ url: string; method: string }> = []
  let settings: LabSettingsMock = { ...ON_SETTINGS }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      calls.push({ url, method })
      if (url.includes('/experimental-lab/settings') && method === 'GET') return json(settings)
      if (url.includes('/experimental-lab/settings') && method === 'PUT') {
        const body = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>
        if (body.lab_enabled === false) settings = { ...OFF_SETTINGS }
        else settings = { ...settings, ...body, lab_enabled: settings.lab_enabled }
        return json(settings)
      }
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      if (!settings.lab_enabled && analyticalLabPath(url)) {
        return json({ detail: { message: 'laboratory_disabled' } }, 404)
      }
      if (url.includes('/e1-clinical')) return json({ run_id: 'run-1', items: [] })
      if (labPath(url)) {
        return json({ run_id: 'run-1', items: [], corners: [], people: [], state: 'unavailable' })
      }
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  expect(await screen.findByText('Выключить лабораторию')).toBeTruthy()
  await waitFor(() => expect(calls.some((item) => item.url.includes('/e1-clinical'))).toBe(true))

  fireEvent.click(screen.getByText('Выключить лабораторию'))
  await waitFor(() =>
    expect(
      calls.some((item) => item.method === 'PUT' && item.url.includes('/experimental-lab/settings')),
    ).toBe(true),
  )
  expect(await screen.findByText('Включить лабораторию')).toBeTruthy()
  await new Promise((resolve) => {
    setTimeout(resolve, 50)
  })
  const disablePutIndex = calls.findIndex(
    (item) => item.method === 'PUT' && item.url.includes('/experimental-lab/settings'),
  )
  expect(disablePutIndex).toBeGreaterThanOrEqual(0)
  const strayAnalyticalGets = calls
    .slice(disablePutIndex + 1)
    .filter((item) => item.method === 'GET' && analyticalLabPath(item.url))
  expect(strayAnalyticalGets).toEqual([])
})

it('shows an unavailable badge when E3 tone facts are missing', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url.includes('/experimental-lab/settings') && method === 'GET') return json(ON_SETTINGS)
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      if (url.includes('/e1-clinical')) return json({ run_id: 'run-1', items: [] })
      if (url.includes('/e3-sensitivity')) {
        return json({
          run_id: 'run-1',
          items: [
            {
              id: 's1',
              participant_id: 'p1',
              condition_kind: 'topic',
              condition_key: 'работа',
              shift_key: 'tone_cliff',
              observed_delta: null,
              p_raw: null,
              p_adj: null,
              days_conditioned: 0,
              days_unconditioned: 0,
              boot_low: null,
              boot_high: null,
              state: 'unavailable',
              competing: null,
              evidence: null,
            },
          ],
        })
      }
      if (labPath(url)) return json({ run_id: 'run-1', items: [], corners: [], people: [], state: 'unavailable' })
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  fireEvent.click(await screen.findByRole('tab', { name: 'E3 Чувствительность и триггеры' }))
  expect(await screen.findByText(/часть сдвигов недоступна/)).toBeTruthy()
  expect(screen.getAllByText('недоступно').length).toBeGreaterThan(0)
  bannedSurface(document.body.textContent ?? '')
})

it('joins archetype weights to corner labels and keeps null signed-balance fields as dashes', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url.includes('/experimental-lab/settings') && method === 'GET') return json(ON_SETTINGS)
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      if (url.includes('/e1-clinical')) return json({ run_id: 'run-1', items: [] })
      if (url.includes('/frontier/archetypes')) {
        return json({
          run_id: 'run-2',
          corners: [
            {
              archetype_index: 0,
              label_ru: 'чаще объясняет длинно',
              feature_loadings: null,
              stability: 0.81,
              state: 'shown',
              caveat: 'Это мягкая смесь углов этого архива, не тип личности и не ярлык характера.',
            },
          ],
          people: [
            {
              participant_id: 'p1',
              weights: [{ archetype_index: 0, weight: 0.64 }],
              weight_sum: 0.64,
              caveat: 'Это мягкая смесь углов этого архива, не тип личности и не ярлык характера.',
            },
          ],
          caveat: 'Это мягкая смесь углов этого архива, не тип личности и не ярлык характера.',
        })
      }
      if (url.includes('/frontier/signed-balance')) {
        return json({
          run_id: 'run-2',
          id: 'bal-1',
          state: 'shown',
          t_ppp: 1,
          t_ppm: 0,
          t_pmm: 0,
          t_mmm: 0,
          balance_rate: null,
          low: null,
          high: null,
          null_p: null,
          directed_status_share: null,
          manski_low: null,
          manski_high: null,
          frustration_index: null,
          caveat:
            'Баланс считается только по проверенным жёстким знакам переписи. Слабые речевые намёки в треугольники не входят.',
        })
      }
      if (labPath(url)) return json({ run_id: 'run-1', items: [], corners: [], people: [], state: 'unavailable' })
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  fireEvent.click(await screen.findByRole('tab', { name: 'Мягкие смеси углов архива' }))
  expect(await screen.findByText('чаще объясняет длинно')).toBeTruthy()
  expect(screen.queryByText(/угол 0/)).toBeNull()
  expect(screen.queryByText(/0,64/)).toBeNull()
  await revealNumbers()
  expect(await screen.findByText(/чаще объясняет длинно: 0,64/)).toBeTruthy()

  fireEvent.click(screen.getByRole('tab', { name: 'Знаковый баланс треугольников' }))
  expect(await screen.findByText(/проверенным жёстким знакам переписи/)).toBeTruthy()
  await revealNumbers()
  expect(screen.getAllByText('—').length).toBeGreaterThan(0)
  expect(screen.queryByText('0,00')).toBeNull()
})

it('resets the selected participant and hides numbers after snapshot or corpus change', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url.includes('/experimental-lab/settings') && method === 'GET') return json(ON_SETTINGS)
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/e1-clinical')) {
        return json({
          run_id: 'run-1',
          items: [
            {
              id: 'e1-1',
              participant_id: 'p1',
              signal_key: 'absolutist_rate',
              window_start_day: 20,
              window_end_day: 33,
              baseline_median: 0.04,
              window_median: 0.09,
              mad: 0.01,
              effect: 5,
              boot_low: 0.02,
              boot_high: 0.08,
              days_baseline: 20,
              days_window: 12,
              state: 'shown',
              competing: { explanations: ['событие всего чата'] },
              evidence: null,
            },
          ],
        })
      }
      if (labPath(url)) return json({ run_id: 'run-1', items: [] })
      if (
        (url.includes('/corpora/c2/participants') || url.includes('snapshot_id=snap-2')) &&
        !url.includes('/experimental-lab/')
      ) {
        return json({
          corpus_id: url.includes('/corpora/c2/') ? 'c2' : 'c1',
          snapshot_id: url.includes('snap-2') ? 'snap-2' : 'snap-1',
          participants: [
            {
              id: 'p9',
              display_name: 'Галина',
              initials: 'Г',
              snapshot_message_count: 21,
              linked_accounts_count: 1,
              live_claim_count: 0,
            },
          ],
        })
      }
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <ExperimentalLabWorkbench corpusId="c1" snapshotId="snap-1" />
    </QueryClientProvider>,
  )
  const select = await screen.findByRole('combobox')
  fireEvent.change(select, { target: { value: 'p2' } })
  expect((select as HTMLSelectElement).value).toBe('p2')
  await revealNumbers()
  expect(await screen.findByText('0,04')).toBeTruthy()

  view.rerender(
    <QueryClientProvider client={client}>
      <ExperimentalLabWorkbench corpusId="c1" snapshotId="snap-2" />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Галина')).toBeTruthy()
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe('p9')
  expect(screen.queryByText('0,04')).toBeNull()

  view.rerender(
    <QueryClientProvider client={client}>
      <ExperimentalLabWorkbench corpusId="c2" snapshotId="snap-1" />
    </QueryClientProvider>,
  )
  expect(await screen.findByText('Галина')).toBeTruthy()
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe('p9')
})

it('reads a non-JSON lab error body once instead of consuming the stream twice', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response('лаборатория временно недоступна', { status: 503 })),
  )
  await expect(getLabSettings('c1')).rejects.toThrow('лаборатория временно недоступна')
})

it('maps lab HTTP and raw English errors to Russian without rewriting Cyrillic messages', () => {
  expect(mapLabErrorRu(new Error('HTTP 404'))).toBe('Ресурс экспериментального раздела не найден.')
  expect(mapLabErrorRu(new Error('lab_disabled'))).toBe('Экспериментальная лаборатория выключена.')
  expect(mapLabErrorRu(new Error('snapshot_id is required'))).toBe('Нужен идентификатор снимка.')
  expect(mapLabErrorRu(new Error('http 503'))).toBe(
    'Не удалось выполнить запрос экспериментального раздела',
  )
  expect(mapLabErrorRu(new Error('laboratory temporarily unavailable'))).toBe(
    'Не удалось выполнить запрос экспериментального раздела',
  )
  expect(mapLabErrorRu(new Error('лаборатория временно недоступна'))).toBe(
    'лаборатория временно недоступна',
  )
})

it('shows §6.5 forcing metrics after reveal and loads emoji-safe evidence on demand', async () => {
  const urls: string[] = []
  const onOpenSourceAnchor = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      urls.push(url)
      if (url.includes('/experimental-lab/settings')) return json(ON_SETTINGS)
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      if (url.includes('/e1-clinical')) {
        return json({
          run_id: 'run-1',
          items: [
            {
              id: 'e1-1',
              participant_id: 'p1',
              signal_key: 'absolutist_rate',
              window_start_day: 20,
              window_end_day: 33,
              baseline_median: 0.04,
              window_median: 0.09,
              mad: 0.01,
              effect: 5,
              boot_low: 0.02,
              boot_high: 0.08,
              days_baseline: 20,
              days_window: 12,
              state: 'shown',
              competing: { explanations: ['событие всего чата'] },
              evidence: null,
              split_half_stability: null,
              entropy_norm: 0.42,
            },
          ],
        })
      }
      if (url.includes('/experimental-lab/evidence/e1-1')) {
        expect(url).toContain('snapshot_id=snap-1')
        return json({
          card_id: 'e1-1',
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          submodule: 'clinical_signals',
          items: [
            {
              message_id: 'm-emoji',
              revision_id: 'r-emoji',
              span_start: 2,
              span_end: 4,
              text: 'ок😀да!',
            },
          ],
          split_half_stability: null,
          entropy_norm: 0.42,
        })
      }
      if (labPath(url)) return json({ run_id: 'run-1', items: [] })
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ExperimentalLabWorkbench
        corpusId="c1"
        snapshotId="snap-1"
        onOpenSourceAnchor={onOpenSourceAnchor}
      />
    </QueryClientProvider>,
  )
  expect(await screen.findByText(/положительная прогностическая ценность неизвестна/)).toBeTruthy()
  expect(screen.queryByText(/Устойчивость по половинам/)).toBeNull()
  expect(urls.some((url) => url.includes('/experimental-lab/evidence/'))).toBe(false)
  await revealNumbers()
  expect(await screen.findByText('Устойчивость по половинам: нет данных')).toBeTruthy()
  expect(screen.getByText('Нормированная энтропия: 0,42')).toBeTruthy()
  expect(screen.queryByText('Устойчивость по половинам: 0,00')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Показать первоисточник' }))
  expect(await screen.findByText('😀д')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Открыть в контексте' }))
  expect(onOpenSourceAnchor).toHaveBeenCalledWith({
    corpusId: 'c1',
    snapshotId: 'snap-1',
    messageId: 'm-emoji',
    revisionId: 'r-emoji',
    startCodepoint: 2,
    endCodepoint: 4,
  })
})

it('refuses inverted or out-of-bounds lab evidence spans without highlighting', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/experimental-lab/settings')) return json(ON_SETTINGS)
      if (url.includes('/snapshots')) return json(SNAPSHOTS)
      if (url.includes('/participants') && !url.includes('/experimental-lab/')) return json(ROSTER)
      if (url.includes('/e1-clinical')) {
        return json({
          run_id: 'run-1',
          items: [
            {
              id: 'e1-bad',
              participant_id: 'p1',
              signal_key: 'absolutist_rate',
              window_start_day: 20,
              window_end_day: 33,
              baseline_median: 0.04,
              window_median: 0.09,
              mad: 0.01,
              effect: 5,
              boot_low: 0.02,
              boot_high: 0.08,
              days_baseline: 20,
              days_window: 12,
              state: 'shown',
              competing: { explanations: ['событие всего чата'] },
              evidence: null,
              split_half_stability: 0.5,
              entropy_norm: 0.1,
            },
          ],
        })
      }
      if (url.includes('/experimental-lab/evidence/e1-bad')) {
        return json({
          card_id: 'e1-bad',
          corpus_id: 'c1',
          snapshot_id: 'snap-1',
          submodule: 'clinical_signals',
          items: [
            {
              message_id: 'm-bad',
              revision_id: 'r-bad',
              span_start: 4,
              span_end: 2,
              text: 'abcdef',
            },
            {
              message_id: 'm-over',
              revision_id: 'r-over',
              span_start: 0,
              span_end: 99,
              text: 'xyz',
            },
          ],
        })
      }
      if (labPath(url)) return json({ run_id: 'run-1', items: [] })
      return json({ detail: 'unexpected' }, 500)
    }),
  )
  renderLab()
  await revealNumbers()
  fireEvent.click(await screen.findByRole('button', { name: 'Показать первоисточник' }))
  await waitFor(() => {
    expect((document.body.textContent ?? '').includes('abcdef')).toBe(true)
  })
  expect((document.body.textContent ?? '').includes('xyz')).toBe(true)
  expect(screen.getAllByText('границы фрагмента вне текста')).toHaveLength(2)
  expect(document.querySelector('mark')).toBeNull()
})
