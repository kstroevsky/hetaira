import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { AnnotationWorkbench } from './AnnotationWorkbench'
import { TooltipProvider } from './MetricTip'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('requests the server-bounded 80-message preflight before creating a reference set', async () => {
  const preflight = {
    execution_class: 'SMALL-N RESEARCH', allowed: true, refusal_reason: null,
    snapshot_id: 's1', snapshot_manifest_hash: 'a'.repeat(64),
    estimated_input: {
      units: 3, unit: 'messages', messages: 3, snapshot_messages: 3,
      text_codepoints: 100, text_bytes_upper_bound: 400,
      basis: 'selected_snapshot_membership_with_snapshot_text_upper_bound',
    },
    estimated_output: {
      rows: 12, rows_per_input_assumption: 4, input_unit: 'messages',
      rows_per_message_assumption: 4, bytes: 12288, bytes_per_row_assumption: 1024,
      basis: 'conservative_registry_heuristic',
    },
    peak_memory_strategy: 'Bounded selected annotation set.',
    configured_resource_caps: { max_input_messages: 10000 }, bounded_state: {},
    benchmark_status: 'cap_enforced',
  }
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (url.endsWith('/api/corpora/c1/annotation-sets')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.endsWith('/api/corpora/c1/analysis-preflight/human-annotation?selected_messages=80')) {
      return new Response(JSON.stringify(preflight), { status: 200 })
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <AnnotationWorkbench corpusId="c1" />
      </TooltipProvider>
    </QueryClientProvider>,
  )

  expect(await screen.findByText('Эталонной разметки ещё нет')).toBeVisible()
  expect(await screen.findByLabelText('Оценка ресурсов анализа')).toHaveTextContent('3 сообщений')
  await waitFor(() => {
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/corpora/c1/analysis-preflight/human-annotation?selected_messages=80',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
  })
})

it('connects split policies, signal-blind acquisition, sentinel drift, and chronological evaluation using exact backend schemas and resets state on set switch', async () => {
  const set1 = {
    id: 'set-1',
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    name: 'ru-pilot-v1',
    language: 'ru',
    codebook_key: 'foundational-conversation-ru',
    codebook_version: '0.1.0',
    codebook_artifact_hash: 'b'.repeat(64),
    status: 'frozen',
    target_size: 2,
    sampling_spec: { judgment_protocol: 'blind_ab_final_v1' },
    manifest_hash: 'c'.repeat(64),
    frozen_at: '2026-01-10T00:00:00Z',
    created_at: '2026-01-01T00:00:00Z',
  }
  const set2 = {
    ...set1,
    id: 'set-2',
    snapshot_id: 'snap-2',
    name: 'ru-pilot-v2',
  }
  const policies = [
    {
      id: 'pol-1',
      annotation_set_id: 'set-1',
      task: 'dialogue_act',
      policy_version: 'split-unit-policy@0.1.0',
      generalization_target: 'unseen_conversation',
      independence_unit: 'conversation',
      grouping_keys: ['conversation_id'],
      connected_groups: [{ group_id: 'g1' }, { group_id: 'g2' }],
      group_to_split: { g1: 'train', g2: 'test' },
      source_versions: { snapshot_id: 'snap-1' },
      identity_versions: {},
      claim_scope: 'within_corpus_conversation_holdout',
      limitation: null,
      manifest_hash: 'd'.repeat(64),
      frozen_at: '2026-01-10T00:00:00Z',
    },
  ]
  const acqManifests = [
    {
      id: 'acq-1',
      snapshot_id: 'snap-1',
      selector: 'reference_active_learning',
      selector_version: 'reference-acquisition-v1',
      population_count: 1,
      exclusion_count: 0,
      population_hash: 'e'.repeat(64),
      source_lineage: {
        selector_metadata: {
          manifest_role: 'DEVELOPMENT',
          selection_mode: 'ACTIVE_LEARNING',
          annotator_payload_policy: 'signal_blind',
        },
      },
    },
  ]
  const driftProtocols = [
    {
      id: 'drift-1',
      source_annotation_set_id: 'set-1',
      original_codebook: 'foundational-conversation-ru@0.1.0',
      repeated_codebook: 'foundational-conversation-ru@0.2.0',
      washout_period_seconds: 86400,
      cadence_seconds: 604800,
      first_repeat_after: '2026-02-01T00:00:00Z',
      sentinel_unit_count: 4,
      manifest_hash: 'f'.repeat(64),
      frozen_at: '2026-01-12T00:00:00Z',
      summary: {
        schema: 'hetaira.reference-drift-report.v1',
        eligible_checks: 3,
        ineligible_checks: 0,
        incomplete_checks: 1,
        within_annotator_within_codebook: {
          eligible_repeated_units: 2,
          eligible_repeated_judgments: 2,
          exact_matches: 2,
          exact_stability: 0.75,
          endpoint_comparable: 2,
          endpoint_matches: 2,
          endpoint_stability: 1.0,
        },
        within_annotator_before_after_codebook_revision: {
          eligible_repeated_units: 1,
          eligible_repeated_judgments: 1,
          exact_matches: 0,
          exact_stability: 0.5,
          endpoint_comparable: 1,
          endpoint_matches: 1,
          endpoint_stability: 0.5,
        },
        reviewer_changed: {
          count: 2,
          pooled_with_intra_rater_stability: false,
        },
        counts_as_second_independent_human: false,
        counts_as_extra_gold: false,
        counts_as_scientific_validation: false,
      },
    },
  ]
  const chronoManifests = [
    {
      id: 'chrono-1',
      annotation_set_id: 'set-1',
      analysis_run_id: 'run-foundation-1',
      evaluation_version: 'chronological-evaluation@0.2.0',
      split_policy_ids: ['pol-1'],
      producer_identity: { producer: 'foundation@0.1.0' },
      producer_hash: '1'.repeat(64),
      codebook_identity: { key: 'foundational-conversation-ru', version: '0.1.0' },
      slice_spec: [
        { key: '2026-Q1', start_at: '2026-01-01T00:00:00Z', end_at: '2026-04-01T00:00:00Z' },
        { key: '2026-Q2', start_at: '2026-04-01T00:00:00Z', end_at: '2026-07-01T00:00:00Z' },
      ],
      minimum_support: { sample_units: 5 },
      operating_policy: { threshold_retuning: 'forbidden' },
      manifest_hash: '2'.repeat(64),
      frozen_at: '2026-01-15T00:00:00Z',
      latest_result: {
        id: 'res-1',
        content_hash: '3'.repeat(64),
        report: {
          chronological_slices: [
            {
              slice: { key: '2026-Q1' },
              evidence_status: 'SUPPORTED',
              support: { sufficient: true, failures: [] },
              metrics: { sample_units: 12, task_macro_f1: 0.812, micro_f1: 0.83 },
            },
            {
              slice: { key: '2026-Q2' },
              evidence_status: 'INSUFFICIENT_SUPPORT',
              support: {
                sufficient: false,
                failures: [{ dimension: 'sample_units', observed: 1, minimum: 5 }],
              },
              metrics: { sample_units: 1, task_macro_f1: null, micro_f1: null },
            },
          ],
        },
      },
    },
  ]

  let frozenTestCalled = false
  let evaluateChronoCalled = false
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url.endsWith('/api/corpora/c1/annotation-sets')) {
      return new Response(JSON.stringify([set1, set2]), { status: 200 })
    }
    if (url.includes('/api/corpora/c1/analysis-preflight/human-annotation')) {
      return new Response(
        JSON.stringify({
          execution_class: 'SMALL-N RESEARCH',
          allowed: true,
          refusal_reason: null,
          snapshot_id: 'snap-1',
          snapshot_manifest_hash: 'a'.repeat(64),
          estimated_input: {
            units: 2,
            unit: 'messages',
            messages: 2,
            snapshot_messages: 2,
            text_codepoints: 80,
            text_bytes_upper_bound: 320,
            basis: 'selected_snapshot_membership_with_snapshot_text_upper_bound',
          },
          estimated_output: {
            rows: 8,
            rows_per_input_assumption: 4,
            input_unit: 'messages',
            rows_per_message_assumption: 4,
            bytes: 8192,
            bytes_per_row_assumption: 1024,
            basis: 'conservative_registry_heuristic',
          },
          peak_memory_strategy: 'Bounded.',
          configured_resource_caps: { max_input_messages: 10000 },
          bounded_state: {},
          benchmark_status: 'cap_enforced',
        }),
        { status: 200 },
      )
    }
    if (url.includes('/units?limit=200')) {
      return new Response(JSON.stringify({ items: [], next_ordinal: null }), { status: 200 })
    }
    if (url.endsWith('/statistics')) {
      return new Response(
        JSON.stringify({
          total_units: 2,
          confirmed_units: 2,
          difficult_units: 0,
          freeze_ready: true,
          split_counts: { train: 1, development: 0, test: 1 },
          double_annotation: { completed: 0, required: 0 },
          agreement: { raw_rate: null },
        }),
        { status: 200 },
      )
    }
    if (url.endsWith('/api/annotation-sets/set-1/split-unit-policies')) {
      return new Response(JSON.stringify(policies), { status: 200 })
    }
    if (url.endsWith('/api/annotation-sets/set-2/split-unit-policies')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.endsWith('/api/annotation-sets/set-1/acquisition-manifests')) {
      return new Response(JSON.stringify(acqManifests), { status: 200 })
    }
    if (url.endsWith('/api/annotation-sets/set-2/acquisition-manifests')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.endsWith('/api/annotation-sets/set-1/frozen-test-manifest') && method === 'POST') {
      frozenTestCalled = true
      return new Response(JSON.stringify(acqManifests[0]), { status: 201 })
    }
    if (url.includes('/api/reference-acquisition-manifests/acq-1/blind-queue/next')) {
      return new Response(
        JSON.stringify({
          unit_id: 'unit-blind-7',
          slot: 'A',
          blind: true,
          anchor_message_id: 'msg-7',
          anchor_revision_id: 'rev-7',
          anchor_conversation_id: 'conv-1',
          messages: [
            {
              message_id: 'msg-7',
              text: 'Нужна проверка методики на тестовом срезе.',
              labelable: true,
            },
          ],
          judgments: [{ task: 'dialogue_act', slot: 'A', status: 'NOT_ANNOTATED' }],
        }),
        { status: 200 },
      )
    }
    if (url.endsWith('/api/annotation-sets/set-1/reference-drift-protocols')) {
      return new Response(JSON.stringify(driftProtocols), { status: 200 })
    }
    if (url.endsWith('/api/annotation-sets/set-2/reference-drift-protocols')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (url.includes('/api/annotation-sets/set-1/blind-queue/next')) {
      return new Response(
        JSON.stringify({
          unit_id: 'unit-drift-blind-3',
          slot: 'A',
          blind: true,
          anchor_message_id: 'msg-3',
          anchor_revision_id: 'rev-3',
          anchor_conversation_id: 'conv-1',
          messages: [
            {
              message_id: 'msg-3',
              text: 'Повторяем оценку без раскрытия статуса повтора.',
              labelable: true,
            },
          ],
          judgments: [{ task: 'proposition', slot: 'A', status: 'NOT_ANNOTATED' }],
        }),
        { status: 200 },
      )
    }
    if (url.endsWith('/api/annotation-sets/set-1/chronological-manifests')) {
      return new Response(JSON.stringify(chronoManifests), { status: 200 })
    }
    if (url.endsWith('/api/annotation-sets/set-2/chronological-manifests')) {
      return new Response(JSON.stringify([]), { status: 200 })
    }
    if (
      url.endsWith('/api/chronological-evaluation-manifests/chrono-1/evaluate') &&
      method === 'POST'
    ) {
      evaluateChronoCalled = true
      return new Response(JSON.stringify(chronoManifests[0].latest_result.report), { status: 200 })
    }
    if (url.endsWith('/api/runs?snapshot_id=snap-1')) {
      return new Response(
        JSON.stringify([
          {
            id: 'run-human-99',
            snapshot_id: 'snap-1',
            run_type: 'human-annotation',
            status: 'completed',
            progress: 1,
            configuration: {},
            started_at: null,
            completed_at: null,
            error: null,
          },
          {
            id: 'run-foundation-1',
            snapshot_id: 'snap-1',
            run_type: 'deterministic-foundation',
            status: 'completed',
            progress: 1,
            configuration: {},
            started_at: null,
            completed_at: null,
            error: null,
          },
        ]),
        { status: 200 },
      )
    }
    if (url.endsWith('/api/runs?snapshot_id=snap-2')) {
      return new Response(
        JSON.stringify([
          {
            id: 'run-foundation-2',
            snapshot_id: 'snap-2',
            run_type: 'deterministic-foundation',
            status: 'completed',
            progress: 1,
            configuration: {},
            started_at: null,
            completed_at: null,
            error: null,
          },
        ]),
        { status: 200 },
      )
    }
    return new Response('not found', { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <AnnotationWorkbench corpusId="c1" />
      </TooltipProvider>
    </QueryClientProvider>,
  )

  // REF-04 Split-unit policy tab visible by default
  expect(
    await screen.findByRole('row', { name: 'Речевой акт Разговор 2 Новые разговоры' }),
  ).toBeVisible()

  // REF-01 Acquisition tab: freeze test manifest + fetch signal-blind item (real unit_context schema)
  fireEvent.click(screen.getByRole('tab', { name: 'Отбор и проверка (1)' }))
  expect(
    await screen.findByRole('row', { name: /^Очередь отбора, для обучения 1 0 e{12}$/ }),
  ).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Заморозить контрольную выборку' }))
  await waitFor(() => expect(frozenTestCalled).toBe(true))
  fireEvent.click(screen.getByRole('button', { name: 'Следующая реплика очереди' }))
  expect(await screen.findByText(/unit-blind-7/)).toBeVisible()
  expect(screen.getByText(/Разметить: Речевой акт/)).toBeVisible()
  expect(screen.getByText(/Нужна проверка методики на тестовом срезе\./)).toBeVisible()

  // REF-03 Drift tab: displays real separated within-codebook, codebook-revision, and reviewer-changed metrics
  fireEvent.click(screen.getByRole('tab', { name: 'Дрейф (1)' }))
  expect(await screen.findByRole('row', { name: 'Кодбук прежний 2 0,75 1,00' })).toBeVisible()
  expect(screen.getByRole('row', { name: 'Кодбук изменился 1 0,50 0,50' })).toBeVisible()
  expect(screen.getByText(/Повторил другой человек: 2, это считается отдельно/)).toBeVisible()
  expect(screen.getByText(/Повтор не заменяет второго независимого аннотатора/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Следующая реплика очереди' }))
  expect(await screen.findByText(/unit-drift-blind-3/)).toBeVisible()
  expect(screen.getByText(/Повторяем оценку без раскрытия статуса повтора\./)).toBeVisible()

  // REF-05 Chronological evaluation tab: excludes human-annotation run, displays slice.slice.key, task_macro_f1, support.failures
  fireEvent.click(screen.getByRole('tab', { name: 'Хронология (1)' }))
  const runSelect = (await screen.findByLabelText('Расчёт')) as HTMLSelectElement
  expect(runSelect.value).toBe('run-foundation-1')
  expect(Array.from(runSelect.options).map((opt) => opt.value)).toEqual(['run-foundation-1'])
  expect(screen.getByRole('row', { name: '2026-Q1 хватает 12 0,81 0,83 —' })).toBeVisible()
  expect(
    screen.getByRole('row', { name: '2026-Q2 мало 1 нет нет реплик: 1, нужно 5' }),
  ).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Оценить' }))
  await waitFor(() => expect(evaluateChronoCalled).toBe(true))

  // Switching annotation set resets panel state completely (no stale blind items or foreign run IDs)
  fireEvent.change(screen.getByLabelText('Набор'), { target: { value: 'set-2' } })
  expect(await screen.findByText(/Правила ещё не заморожены/)).toBeVisible()
  expect(screen.queryByText(/unit-blind-7/)).not.toBeInTheDocument()
  expect(screen.queryByText(/unit-drift-blind-3/)).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name: 'Хронология (0)' }))
  const set2RunSelect = (await screen.findByLabelText('Расчёт')) as HTMLSelectElement
  await waitFor(() => expect(set2RunSelect.value).toBe('run-foundation-2'))
})

it('counts progress over the whole set, not only the loaded page of units', async () => {
  const unit = (ordinal: number, split: string, status: string) => ({
    id: `unit-${ordinal}`,
    ordinal,
    object_type: 'message',
    object_id: `message-${ordinal}`,
    revision_id: `revision-${ordinal}`,
    group_id: `group-${ordinal}`,
    split,
    strata: {},
    status,
    sender_id: null,
    sent_at: '2026-01-01T00:00:00Z',
    text: `Синтетическая реплика ${ordinal}`,
    text_hash: 'a'.repeat(64),
    annotations: [],
  })
  const set = {
    id: 'set-1',
    name: 'Синтетический набор',
    codebook_key: 'foundational-conversation-ru',
    codebook_version: '0.1.0',
    manifest_hash: null,
    status: 'draft',
    target_size: 300,
    sampling_spec: {},
    created_at: '2026-01-01T00:00:00Z',
  }
  const responses: Array<[RegExp, unknown]> = [
    [/\/annotation-sets$/, [set]],
    [/\/units\?limit=200$/, { items: [unit(0, 'train', 'annotated'), unit(1, 'pending', 'pending')], next_ordinal: 2 }],
    [
      /\/statistics$/,
      {
        total_units: 300,
        status_counts: { annotated: 40, reviewed: 7, pending: 253 },
        split_counts: {},
        confirmed_units: 7,
        difficult_units: 0,
        freeze_ready: false,
        double_annotation: { completed: 0, required: 0 },
        agreement: { raw_rate: null },
      },
    ],
  ]
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const match = responses.find(([pattern]) => pattern.test(String(input)))
      return match
        ? new Response(JSON.stringify(match[1]), { status: 200 })
        : new Response('not found', { status: 404 })
    }),
  )

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <AnnotationWorkbench corpusId="c1" />
      </TooltipProvider>
    </QueryClientProvider>,
  )

  expect(await screen.findByText(/Размечено 47 из 300 реплик/)).toBeVisible()
  expect(screen.getByText(/Показаны первые 2 из 300/)).toBeVisible()
  expect(screen.getByText('Ещё не распределены')).toBeVisible()
})

it('offers only the tasks and labels of the set and counts signs as the server does', async () => {
  const text = 'Да 👍 согласна'
  const posted: unknown[] = []
  const unit = {
    id: 'unit-1', ordinal: 0, object_type: 'message', object_id: 'm1', revision_id: 'revision-1', group_id: 'g1',
    split: 'train', strata: {}, status: 'pending', sender_id: 'p1', sent_at: '2026-01-01T00:00:00Z', text,
    text_hash: 'a'.repeat(64), annotations: [],
  }
  const set = {
    id: 'set-1', name: 'Синтетический набор', status: 'draft', target_size: 1, created_at: '2026-01-01T00:00:00Z',
    codebook_key: 'foundational-conversation-ru', codebook_version: '0.1.0', manifest_hash: null,
    sampling_spec: { judgment_protocol: 'blind_ab_final_v1', required_tasks: ['dialogue_act', 'stance'] },
  }
  const judgment = (task: string, status: string) => ({ id: task, task, slot: 'A', stage: 'independent', status, annotator: null, submitted_at: null, annotations: [] })
  const context = {
    unit_id: 'unit-1', slot: 'A', blind: true, anchor_message_id: 'm1', anchor_conversation_id: 'c', anchor_revision_id: 'revision-1',
    episode_size: 1,
    messages: [{ message_id: 'm1', sender_id: 'p1', sender_name: 'Анна', sent_at: '2026-01-01T00:00:00Z', text, context_role: 'anchor', labelable: true }],
    judgments: [judgment('dialogue_act', 'ABSENT'), judgment('stance', 'NOT_ANNOTATED')],
  }
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (init?.method && init.method !== 'GET') {
      posted.push([url, JSON.parse(String(init.body))])
      return new Response(JSON.stringify({}), { status: 200 })
    }
    const payload = url.endsWith('/annotation-sets') ? [set]
      : url.includes('/units?') ? { items: [unit], next_ordinal: null }
        : url.includes('/context') ? context : null
    return payload ? new Response(JSON.stringify(payload), { status: 200 }) : new Response('not found', { status: 404 })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <AnnotationWorkbench corpusId="c1" />
      </TooltipProvider>
    </QueryClientProvider>,
  )

  const kind = (await screen.findByLabelText('Что размечаем')) as HTMLSelectElement
  expect(Array.from(kind.options).map((option) => option.value)).toEqual(['dialogue_act', 'stance'])
  // A saved judgment cannot be changed, so the button is off and says why
  expect(await screen.findByText(/Это решение уже сохранено/)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Сохранить решение' })).toBeDisabled()

  fireEvent.change(kind, { target: { value: 'stance' } })
  expect(screen.getByLabelText('Метка')).toHaveValue('support')
  fireEvent.click(screen.getByRole('button', { name: 'Сохранить решение' }))
  await waitFor(() => expect(posted).toHaveLength(1))
  expect(posted[0]).toEqual([
    expect.stringContaining('/stance/'),
    expect.objectContaining({
      status: 'PRESENT',
      annotations: [
        expect.objectContaining({
          kind: 'stance',
          value: expect.objectContaining({ position: 'support', holder_id: 'p1' }),
          spans: [{ start_codepoint: 0, end_codepoint: 13 }],
        }),
      ],
    }),
  ])
})
