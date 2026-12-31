import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../App'
import { createContinuingThread, uploadExport, uploadMergedExports } from '../api/client'
import type {
  ContinuingThreadDetail,
  ContinuingThreadSummary,
  EvidenceBasketItem,
  MergeImportResult,
} from '../api/types'
import { ImportDialog } from './ImportDialog'
import { InvestigationComposerModal } from './InvestigationComposerModal'
import { ThreadComposerModal } from './ThreadComposerModal'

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
    excerpt: 'Предлагаю фиксировать все исходные якоря в снимке.',
    role: 'support',
    rationale: '',
    ...overrides,
  }
}

function makeThreadSummary(
  overrides: Partial<ContinuingThreadSummary> = {},
): ContinuingThreadSummary {
  return {
    id: 'th-1',
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    thread_key: 'reproducibility-debate',
    version: 1,
    title: 'Спор о воспроизводимости',
    topic_summary: 'Как проверять выводы',
    debate_category: 'evidence_standard',
    status: 'active',
    turn_count: 2,
    episode_count: 2,
    branch_count: 1,
    link_count: 1,
    provisional_link_count: 0,
    has_long_gap: true,
    max_gap_hours: 72,
    content_hash: 'hash-sum-1',
    created_at: '2026-01-14T00:00:00Z',
    ...overrides,
  }
}

function makeThreadDetail(
  overrides: Partial<ContinuingThreadDetail> = {},
): ContinuingThreadDetail {
  return {
    id: 'th-new',
    corpus_id: 'c1',
    snapshot_id: 'snap-1',
    thread_key: 'reproducibility-debate',
    version: 1,
    latest_version: 1,
    predecessor_id: null,
    title: 'Спор о воспроизводимости',
    topic_summary: 'Как проверять выводы',
    debate_category: 'evidence_standard',
    status: 'active',
    reviewer: 'operator',
    first_observed_at: '2026-01-10T10:00:00Z',
    archive_earliest_at: '2026-01-01T00:00:00Z',
    archive_latest_at: '2026-01-20T00:00:00Z',
    archive_bound_note: 'Наблюдаемо только в границах архива.',
    content_hash: 'hash-1',
    membership_hash: 'mhash-1',
    created_at: '2026-01-14T00:00:00Z',
    versions: [
      {
        id: 'th-new',
        version: 1,
        reviewer: 'operator',
        content_hash: 'hash-1',
        created_at: '2026-01-14T00:00:00Z',
      },
    ],
    episodes: [],
    turns: [],
    links: [],
    branches: [],
    separated_evidence_counts: {
      attention_turns: 2,
      formulations: 1,
      objections: 1,
      distinctions: 0,
      qualifications: 0,
      revisions: 0,
      repetitions: 0,
      reuses_without_endorsement: 0,
      endorsements: 0,
      unresolved_branches: 0,
    },
    participant_contributions: [],
    live_claims: {
      corpus_id: 'c1',
      view_type: 'idea',
      subject_id: 'reproducibility-debate',
      lens: null,
      all_lenses: [
        'intellectual',
        'social',
        'relational',
        'cultural',
        'personal',
        'historical',
      ],
      available_lenses: [],
      participants: [],
      items: [],
    },
    ...overrides,
  }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  window.history.replaceState({}, '', '/')
})

describe('Slice 12: Multi-Export Merge Import & P0.4 Continuing Thread Composer', () => {
  it('accepts TAR archives (not standalone .html/.htm) for Telegram HTML single import', async () => {
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    const onClose = vi.fn()

    render(
      <ImportDialog
        open
        corpusId="c1"
        onClose={onClose}
        onSubmit={onSubmit}
        onSubmitMerge={vi.fn()}
      />,
    )

    fireEvent.change(screen.getByLabelText('Формат'), {
      target: { value: 'telegram_html' },
    })

    const fileInput = screen.getByLabelText('Выбрать файл') as HTMLInputElement
    expect(fileInput.accept).toContain('.tar.gz')
    expect(fileInput.accept).toContain('.tgz')
    expect(fileInput.accept).not.toContain('.html')
    expect(fileInput.accept).not.toContain('.htm')

    const tarFile = new File(['tar-bytes'], 'export_html.tar.gz', {
      type: 'application/gzip',
    })
    fireEvent.change(fileInput, { target: { files: [tarFile] } })
    fireEvent.click(screen.getByRole('button', { name: 'Импортировать' }))

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledWith('telegram_html', tarFile)
      expect(onClose).toHaveBeenCalledTimes(1)
    })
  })

  it('accumulates 2+ JSON/TAR files in merge mode, renders recovered summary, and hides it when switching back to single tab', async () => {
    const mergeResponse: MergeImportResult = {
      import_run_id: 'ir-1',
      corpus_id: 'c1',
      snapshot_id: 'snap-merged-9999',
      artifact_id: 'art-1',
      source_hash: 'sha-1',
      imported_messages: 420,
      imported_participants: 15,
      warnings: ['Одно сообщение потеряло reply-цель в раннем экспорте'],
      merge_manifest: {
        counts: {
          export_count: 2,
          total_merged_messages: 420,
          recovered_deleted: 37,
          recovered_reply_targets: 12,
          multi_revision_messages: 9,
          identity_conflicts: 1,
          reply_conflicts: 0,
        },
      },
    }
    const onSubmitMerge = vi.fn().mockResolvedValue(mergeResponse)
    const onClose = vi.fn()

    render(
      <ImportDialog
        open
        corpusId="c1"
        onClose={onClose}
        onSubmit={vi.fn()}
        onSubmitMerge={onSubmitMerge}
      />,
    )

    fireEvent.click(screen.getByRole('tab', { name: /Слияние экспортов/i }))

    const submitBtn = screen.getByRole('button', {
      name: 'Объединить и импортировать',
    }) as HTMLButtonElement
    expect(submitBtn.disabled).toBe(true)

    const fileInput = screen.getByLabelText('Выбрать файлы') as HTMLInputElement
    expect(fileInput.accept).toContain('.json')
    expect(fileInput.accept).toContain('.tar.gz')
    expect(fileInput.accept).not.toContain('.html')
    expect(fileInput.accept).not.toContain('.htm')

    const olderExport = new File(['{}'], 'export_old.json', { type: 'application/json' })
    const newerExport = new File(['tar-bytes'], 'export_new.tar.gz', {
      type: 'application/gzip',
    })

    // Select sequentially (simulating picking from two separate directories)
    fireEvent.change(fileInput, { target: { files: [olderExport] } })
    expect(submitBtn.disabled).toBe(true)

    fireEvent.change(fileInput, { target: { files: [newerExport] } })
    expect(submitBtn.disabled).toBe(false)
    expect(screen.getByText(/Выбрано экспортов: 2/)).toBeTruthy()

    // Enable explicit ordering and swap order
    fireEvent.click(screen.getByLabelText(/Сохранить заданный порядок файлов/i))
    fireEvent.click(screen.getByLabelText('Поднять export_new.tar.gz'))

    fireEvent.click(submitBtn)

    await waitFor(() => {
      expect(onSubmitMerge).toHaveBeenCalledWith([newerExport, olderExport], {
        platform: 'auto',
        preserveInputOrder: true,
      })
    })

    // Summary banner must appear without silently dismissing the dialog
    expect(await screen.findByText(/Слияние завершено/)).toBeTruthy()
    expect(screen.getByText('37')).toBeTruthy()
    expect(screen.getByText('12')).toBeTruthy()
    expect(screen.getByText('9')).toBeTruthy()
    expect(onClose).not.toHaveBeenCalled()

    // Switching back to single tab must clear and hide the merge summary banner
    fireEvent.click(screen.getByRole('tab', { name: /Один файл/i }))
    expect(screen.queryByText(/Слияние завершено/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Отмена' })).toBeTruthy()
  })

  it('blocks Escape and close button while a merge upload is in flight', async () => {
    let resolveMerge!: (val: MergeImportResult) => void
    const pendingMerge = new Promise<MergeImportResult>((resolve) => {
      resolveMerge = resolve
    })
    const onSubmitMerge = vi.fn().mockReturnValue(pendingMerge)
    const onClose = vi.fn()

    render(
      <ImportDialog
        open
        corpusId="c1"
        onClose={onClose}
        onSubmit={vi.fn()}
        onSubmitMerge={onSubmitMerge}
      />,
    )

    fireEvent.click(screen.getByRole('tab', { name: /Слияние экспортов/i }))
    const fileInput = screen.getByLabelText('Выбрать файлы')
    fireEvent.change(fileInput, {
      target: {
        files: [
          new File(['{}'], 'a.json', { type: 'application/json' }),
          new File(['{}'], 'b.json', { type: 'application/json' }),
        ],
      },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Объединить и импортировать' }))

    await waitFor(() => {
      expect(
        (screen.getByRole('button', { name: 'Объединяем и импортируем…' }) as HTMLButtonElement)
          .disabled,
      ).toBe(true)
    })

    fireEvent.keyDown(window, { key: 'Escape' })
    fireEvent.click(screen.getByLabelText('Закрыть'))
    expect(onClose).not.toHaveBeenCalled()

    resolveMerge({
      import_run_id: 'ir-2',
      corpus_id: 'c1',
      snapshot_id: 'snap-2',
      artifact_id: 'art-2',
      source_hash: 'sha-2',
      imported_messages: 10,
      imported_participants: 2,
      warnings: [],
      merge_manifest: { counts: { total_merged_messages: 10, recovered_deleted: 1 } },
    })

    await screen.findByText(/Слияние завершено/)
  })

  it('creates a v1 ContinuingThread with episode transitions, cross-episode links, and <=120-char idempotency_key even for 150-char thread_key', async () => {
    const capturedRequests: Array<{ url: string; body: Record<string, unknown> }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/api/corpora/c1/threads') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        capturedRequests.push({ url, body })
        return jsonResponse(
          makeThreadDetail({
            thread_key: String(body.thread_key),
            title: String(body.title),
            version: 1,
          }),
          201,
        )
      }
      return jsonResponse({})
    })

    const onClearBasket = vi.fn()
    const onClose = vi.fn()
    const onCreatedThread = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const longKey = 'k'.repeat(150)

    render(
      <QueryClientProvider client={qc}>
        <ThreadComposerModal
          open
          corpusId="c1"
          activeSnapshotId="snap-1"
          items={[
            makeBasketItem({ message_id: 'm1', revision_id: 'r1', sender_name: 'Алиса' }),
            makeBasketItem({
              message_id: 'm2',
              revision_id: 'r2',
              sender_name: 'Борис',
              excerpt: 'Но без исходного контекста вывод ломается.',
            }),
          ]}
          existingThreads={[]}
          onRemoveItem={vi.fn()}
          onClearBasket={onClearBasket}
          onClose={onClose}
          onCreatedThread={onCreatedThread}
        />
      </QueryClientProvider>,
    )

    fireEvent.change(screen.getByLabelText('Название ветки'), {
      target: { value: 'Спор о якорях' },
    })
    fireEvent.change(screen.getByLabelText('Категория спора'), {
      target: { value: 'evidence_standard' },
    })
    fireEvent.change(screen.getByLabelText(/Ключ ветки/i), {
      target: { value: longKey },
    })
    fireEvent.change(screen.getByLabelText('Эпизод: реплика m2'), {
      target: { value: '2' },
    })
    fireEvent.change(screen.getByLabelText('Переход: реплика m2'), {
      target: { value: 'objection' },
    })

    fireEvent.click(screen.getByRole('button', { name: /Добавить связь/i }))
    fireEvent.change(screen.getByLabelText('Обоснование связи 1'), {
      target: { value: 'Прямое возражение на тезис из эпизода 1' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Создать ветку' }))

    await waitFor(() => {
      expect(capturedRequests).toHaveLength(1)
      expect(onClearBasket).toHaveBeenCalledTimes(1)
      expect(onClose).toHaveBeenCalledTimes(1)
      expect(onCreatedThread).toHaveBeenCalledTimes(1)
    })

    const sent = capturedRequests[0].body
    expect(sent.snapshot_id).toBe('snap-1')
    expect(sent.thread_key).toBe(longKey)
    expect(String(sent.idempotency_key).length).toBeLessThanOrEqual(120)
    expect(sent.debate_category).toBe('evidence_standard')
    expect(sent.memberships).toEqual([
      expect.objectContaining({
        message_id: 'm1',
        revision_id: 'r1',
        episode_index: 1,
        transition_kind: 'first_observed',
      }),
      expect.objectContaining({
        message_id: 'm2',
        revision_id: 'r2',
        episode_index: 2,
        transition_kind: 'objection',
      }),
    ])
    expect(sent.links).toEqual([
      expect.objectContaining({
        source_message_id: 'm2',
        target_message_id: 'm1',
        link_kind: 'cross_episode_continuation',
        evidence_rationale: 'Прямое возражение на тезис из эпизода 1',
      }),
    ])
  })

  it('preserves topic_summary and selected second thread across version -> new -> version toggle', async () => {
    const capturedBodies: Array<Record<string, unknown>> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.endsWith('/api/corpora/c1/threads') && init?.method === 'POST') {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>
        capturedBodies.push(body)
        return jsonResponse(
          makeThreadDetail({
            thread_key: String(body.thread_key),
            title: String(body.title),
            topic_summary: String(body.topic_summary ?? ''),
            version: 2,
            latest_version: 2,
          }),
          201,
        )
      }
      return jsonResponse({})
    })

    const onCreatedThread = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const t1 = makeThreadSummary({
      id: 'th-1',
      thread_key: 'thread-one',
      title: 'Первая ветка',
      topic_summary: 'Описание первой ветки',
      debate_category: 'fact',
    })
    const t2 = makeThreadSummary({
      id: 'th-2',
      thread_key: 'thread-two',
      title: 'Вторая ветка',
      topic_summary: 'Описание второй ветки',
      debate_category: 'value',
    })

    render(
      <QueryClientProvider client={qc}>
        <ThreadComposerModal
          open
          corpusId="c1"
          activeSnapshotId="snap-1"
          items={[makeBasketItem({ message_id: 'm1', revision_id: 'r1' })]}
          existingThreads={[t1, t2]}
          onRemoveItem={vi.fn()}
          onClearBasket={vi.fn()}
          onClose={vi.fn()}
          onCreatedThread={onCreatedThread}
        />
      </QueryClientProvider>,
    )

    // Enter version mode and pick T2
    fireEvent.click(screen.getByRole('tab', { name: /Новая версия существующей/i }))
    fireEvent.change(screen.getByLabelText('Какую ветку продолжаем'), {
      target: { value: 'thread-two' },
    })

    // Toggle to new mode, clear inputs, then return to version mode -> MUST restore T2 (not T1)
    fireEvent.click(screen.getByRole('tab', { name: /Новая ветка/i }))
    fireEvent.change(screen.getByLabelText('Название ветки'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('tab', { name: /Новая версия существующей/i }))

    expect((screen.getByLabelText('Название ветки') as HTMLInputElement).value).toBe(
      'Вторая ветка',
    )
    expect(
      (screen.getByLabelText('Кратко о теме') as HTMLTextAreaElement)
        .value,
    ).toBe('Описание второй ветки')

    fireEvent.click(screen.getByRole('button', { name: 'Сохранить новую версию' }))

    await waitFor(() => {
      expect(capturedBodies).toHaveLength(1)
      expect(capturedBodies[0].thread_key).toBe('thread-two')
      expect(capturedBodies[0].title).toBe('Вторая ветка')
      expect(capturedBodies[0].topic_summary).toBe('Описание второй ветки')
      expect(capturedBodies[0].debate_category).toBe('value')
      expect(onCreatedThread).toHaveBeenCalledWith(
        expect.objectContaining({ thread_key: 'thread-two', version: 2 }),
      )
    })
  })

  it('blocks thread submission on mixed snapshots and self-referencing links', () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })

    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <ThreadComposerModal
          open
          corpusId="c1"
          activeSnapshotId="snap-2"
          items={[
            makeBasketItem({ snapshot_id: 'snap-1', message_id: 'm1', revision_id: 'r1' }),
            makeBasketItem({ snapshot_id: 'snap-2', message_id: 'm2', revision_id: 'r2' }),
          ]}
          existingThreads={[]}
          onRemoveItem={vi.fn()}
          onClearBasket={vi.fn()}
          onClose={vi.fn()}
          onCreatedThread={vi.fn()}
        />
      </QueryClientProvider>,
    )

    expect(screen.getByText(/смешаны реплики из разных снимков/i)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Название ветки'), {
      target: { value: 'Тест' },
    })
    expect(
      (screen.getByRole('button', { name: 'Создать ветку' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)

    rerender(
      <QueryClientProvider client={qc}>
        <ThreadComposerModal
          open
          corpusId="c1"
          activeSnapshotId="snap-1"
          items={[
            makeBasketItem({ snapshot_id: 'snap-1', message_id: 'm1', revision_id: 'r1' }),
            makeBasketItem({ snapshot_id: 'snap-1', message_id: 'm2', revision_id: 'r2' }),
          ]}
          existingThreads={[]}
          onRemoveItem={vi.fn()}
          onClearBasket={vi.fn()}
          onClose={vi.fn()}
          onCreatedThread={vi.fn()}
        />
      </QueryClientProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: /Добавить связь/i }))
    fireEvent.change(screen.getByLabelText('К реплике, связь 1'), { target: { value: 'm2' } })
    expect(
      screen.getByText(/Связь ветки должна соединять две разные реплики/i),
    ).toBeTruthy()
    expect(
      (screen.getByRole('button', { name: 'Создать ветку' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)
  })

  it('guards InvestigationComposerModal against mid-flight unmount/corpus-switch callbacks and disables basket/Escape controls while pending', async () => {
    let resolveEv!: (res: Response) => void
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/evidence-sets')) {
        return new Promise<Response>((resolve) => {
          resolveEv = resolve
        })
      }
      if (url.includes('/interpretations')) {
        return Promise.resolve(jsonResponse({ revision: { id: 'rev-1' } }, 201))
      }
      if (url.includes('/saved-investigations')) {
        return Promise.resolve(jsonResponse({ id: 'inv-1' }, 201))
      }
      return Promise.resolve(jsonResponse({}))
    })

    const onClearBasket = vi.fn()
    const onClose = vi.fn()
    const onCreated = vi.fn()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })

    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <InvestigationComposerModal
          open
          corpusId="c1"
          activeSnapshotId="snap-1"
          participants={[{ id: 'p1', display_name: 'Алиса' }]}
          items={[makeBasketItem()]}
          onUpdateItem={vi.fn()}
          onRemoveItem={vi.fn()}
          onClearBasket={onClearBasket}
          onClose={onClose}
          onCreatedInvestigation={onCreated}
        />
      </QueryClientProvider>,
    )

    fireEvent.change(screen.getByLabelText('Название исследования'), {
      target: { value: 'Тест гонки' },
    })
    fireEvent.change(screen.getByLabelText('Исследовательский вопрос'), {
      target: { value: 'Проверяем гонку?' },
    })
    fireEvent.change(screen.getByLabelText('Вывод'), {
      target: { value: 'Вывод защищён от размонтирования.' },
    })
    fireEvent.change(screen.getByLabelText('Границы применимости'), {
      target: { value: 'Только снимок snap-1.' },
    })

    fireEvent.click(screen.getByRole('button', { name: 'Опубликовать исследование' }))

    await waitFor(() => {
      expect(
        (screen.getByRole('button', { name: /Сохраняем…/i }) as HTMLButtonElement).disabled,
      ).toBe(true)
    })

    // Basket clear button and Escape must be blocked while publish is in flight
    expect(
      (screen.getByRole('button', { name: 'Очистить' }) as HTMLButtonElement).disabled,
    ).toBe(true)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onClose).not.toHaveBeenCalled()

    unmount()
    resolveEv(jsonResponse({ id: 'es-1' }, 201))
    await new Promise((r) => setTimeout(r, 40))

    expect(onClearBasket).not.toHaveBeenCalled()
    expect(onClose).not.toHaveBeenCalled()
    expect(onCreated).not.toHaveBeenCalled()
  })

  it('sends multipart files and query parameters matching FastAPI /imports/merge contract and formats Pydantic 422 array errors', async () => {
    let seenUrl = ''
    let seenFiles: FormDataEntryValue[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url.includes('/imports/merge')) {
        seenUrl = url
        const fd = init?.body as FormData
        seenFiles = fd.getAll('files')
        return jsonResponse({
          import_run_id: 'ir-9',
          corpus_id: 'c1',
          snapshot_id: 'snap-9',
          artifact_id: 'art-9',
          source_hash: 'sha-9',
          imported_messages: 50,
          imported_participants: 4,
          warnings: [],
          merge_manifest: { counts: { total_merged_messages: 50, recovered_deleted: 3 } },
        })
      }
      if (url.includes('/threads')) {
        return jsonResponse(
          {
            detail: [
              {
                loc: ['body', 'idempotency_key'],
                msg: 'String should have at most 120 characters',
                type: 'string_too_long',
              },
            ],
          },
          422,
        )
      }
      return jsonResponse({})
    })

    const f1 = new File(['{}'], 'old.json', { type: 'application/json' })
    const f2 = new File(['tar'], 'new.tar.gz', { type: 'application/gzip' })
    const result = await uploadMergedExports('c1', [f1, f2], {
      platform: 'telegram_html',
      preserveInputOrder: true,
    })

    expect(seenUrl).toBe(
      '/api/corpora/c1/imports/merge?platform=telegram_html&preserve_input_order=true',
    )
    expect(seenFiles).toHaveLength(2)
    expect(result.merge_manifest.counts?.recovered_deleted).toBe(3)

    await expect(
      createContinuingThread('c1', {
        snapshot_id: 'snap-1',
        thread_key: 'k',
        title: 't',
        memberships: [{ message_id: 'm1' }],
      }),
    ).rejects.toThrow('body.idempotency_key: String should have at most 120 characters')
  })

  it('shows the Russian mixed-clock message from a plain import conflict', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      jsonResponse(
        {
          detail: {
            code: 'telegram_time_basis_conflict',
            message:
              'В этом корпусе время сообщений записано по-другому. Импортируйте этот экспорт в новый корпус.',
          },
        },
        409,
      ),
    )
    await expect(
      uploadExport('c1', 'telegram', new File(['{}'], 'result.json', { type: 'application/json' })),
    ).rejects.toThrow(
      'В этом корпусе время сообщений записано по-другому. Импортируйте этот экспорт в новый корпус.',
    )
  })

  it('renders AppWorkspace with unique sibling modal keys and routes historical-snapshot S1 thread creation cleanly in IdeaHistoryView', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    const threadListQueries: string[] = []
    let s1Created = false

    const s1ThreadSummary = makeThreadSummary({
      id: 'th-s1-new',
      snapshot_id: 'snap-s1',
      thread_key: 's1-historical-thread',
      title: 'Историческая ветка из S1',
    })
    const s1ThreadDetail = makeThreadDetail({
      id: 'th-s1-new',
      snapshot_id: 'snap-s1',
      thread_key: 's1-historical-thread',
      title: 'Историческая ветка из S1',
    })

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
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
            message_count: 20,
            loaded_message_count: 20,
            participant_count: 2,
            validated_language: true,
            epistemic_levels: ['L0'],
            snapshot_id: 'snap-s2',
            snapshot_manifest_hash: 'bbbb2222cccc3333',
          },
          run: null,
          messages: [],
          selected_message_id: null,
          microscope: null,
        })
      }
      if (url.includes('/archive-search/facets')) {
        return jsonResponse({
          snapshot_id: 'snap-s1',
          participants: [],
          conversations: [],
        })
      }
      if (url.includes('/archive-search') && init?.method === 'POST') {
        return jsonResponse({
          status: 'complete',
          snapshot_id: 'snap-s1',
          snapshot_manifest_hash: 'aaaa1111bbbb2222',
          query: 'якорь',
          mode: 'literal',
          hits: [
            {
              message_id: 'm1',
              revision_id: 'r1',
              conversation_id: 'conv-1',
              conversation_title: 'Чат',
              external_id: '101',
              sender_id: 'p1',
              sender_name: 'Алиса',
              sender_identity_status: 'resolved',
              sent_at: '2026-01-10T10:00:00Z',
              text: 'Исторический якорь из снимка S1',
              match_spans: [],
            },
          ],
          has_more: false,
          next_cursor: null,
          total_scanned: 1,
          returned_count: 1,
          trace_id: 'tr-1',
          normalization_policy: 'nfc_casefold',
          execution_strategy: 'python_scan',
          status_message: null,
          bounds: {
            lexical_candidate_cap: 200,
            phrase_candidate_cap: 50,
            scan_cap: 1000,
            timeout_ms: 5000,
          },
          warnings: [],
        })
      }
      if (url.includes('/api/corpora/c1/threads') && init?.method === 'POST') {
        s1Created = true
        return jsonResponse(s1ThreadDetail, 201)
      }
      if (url.includes('/api/corpora/c1/threads')) {
        threadListQueries.push(url)
        if (url.includes('snapshot_id=snap-s1')) {
          return jsonResponse(s1Created ? [s1ThreadSummary] : [])
        }
        return jsonResponse([])
      }
      if (url.includes('/api/corpora/c1/ideas/s1-historical-thread')) {
        return jsonResponse(s1ThreadDetail)
      }
      if (url.includes('/observatory') || url.includes('/group-portrait')) {
        return jsonResponse({ detail: 'not found' }, 404)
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

    // Wait for workspace load (active snapshot is snap-s2)
    await screen.findByText(/Снимок snap-s2/)

    // Verify ZERO React duplicate-key errors were logged
    const dupKeyErrors = errorSpy.mock.calls.filter((args) =>
      String(args[0] ?? '').includes('two children with the same key'),
    )
    expect(dupKeyErrors).toHaveLength(0)

    // Search returns a hit from historical snapshot snap-s1; pin it to Evidence Basket
    const searchInput = screen.getByLabelText('Поиск по архиву')
    fireEvent.change(searchInput, { target: { value: 'якорь' } })
    fireEvent.submit(searchInput.closest('form')!)

    const pinBtn = await screen.findByRole('button', { name: /В доказательства/i })
    fireEvent.click(pinBtn)

    // Open Thread Composer from top basket strip -> MUST query threads for snap-s1 (not snap-s2)
    fireEvent.click(await screen.findByRole('button', { name: 'Собрать ветку спора' }))

    await waitFor(() => {
      expect(threadListQueries.some((u) => u.includes('snapshot_id=snap-s1'))).toBe(true)
    })

    fireEvent.change(screen.getByLabelText('Название ветки'), {
      target: { value: 'Историческая ветка из S1' },
    })
    fireEvent.change(screen.getByLabelText(/Ключ ветки/i), {
      target: { value: 's1-historical-thread' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Создать ветку' }))

    // Redirected IdeaHistoryView MUST display the newly created S1 thread AND historical banner!
    expect(await screen.findByRole('heading', { name: 'Историческая ветка из S1' })).toBeTruthy()
    expect(screen.getByText(/Исторический снимок/i)).toBeTruthy()
    expect(window.location.search).toContain('idea_snapshot=snap-s1')
  })

  it('clears stale selectedIdeaSnapshotId on cross-corpus popstate and pins IdeaHistoryView detail version to snapshot summary version', async () => {
    const requestedThreadsUrls: string[] = []
    const requestedIdeaUrls: string[] = []

    const c1 = {
      id: 'c1',
      name: 'Корпус 1',
      language: 'ru',
      is_validated_language: true,
      description: '',
      created_at: '2026-01-01T00:00:00Z',
    }
    const c2 = {
      id: 'c2',
      name: 'Корпус 2',
      language: 'ru',
      is_validated_language: true,
      description: '',
      created_at: '2026-01-02T00:00:00Z',
    }

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString()
      if (url === '/api/corpora') return jsonResponse([c1, c2])
      if (url.startsWith('/api/workspace')) {
        const isC2 = url.includes('corpus_id=c2')
        return jsonResponse({
          corpus: isC2 ? c2 : c1,
          overview: {
            message_count: 10,
            loaded_message_count: 10,
            participant_count: 2,
            validated_language: true,
            epistemic_levels: ['L0'],
            snapshot_id: isC2 ? 'snap-c2-live' : 'snap-c1-s2',
            snapshot_manifest_hash: 'aaaa1111bbbb2222',
          },
          run: null,
          messages: [],
          selected_message_id: null,
          microscope: null,
        })
      }
      if (url.includes('/threads')) {
        requestedThreadsUrls.push(url)
        if (url.includes('/c1/threads') && url.includes('snapshot_id=snap-c1-s1')) {
          return jsonResponse([
            makeThreadSummary({
              id: 'th-c1-v1',
              corpus_id: 'c1',
              snapshot_id: 'snap-c1-s1',
              thread_key: 'shared-debate',
              version: 1,
              title: 'Спор v1 в S1',
            }),
          ])
        }
        if (url.includes('/c2/threads') && url.includes('snapshot_id=snap-c2-live')) {
          return jsonResponse([
            makeThreadSummary({
              id: 'th-c2-v1',
              corpus_id: 'c2',
              snapshot_id: 'snap-c2-live',
              thread_key: 'c2-thread',
              version: 1,
              title: 'Ветка корпуса 2',
            }),
          ])
        }
        return jsonResponse({ detail: 'Snapshot not found for corpus' }, 404)
      }
      if (url.includes('/ideas/shared-debate')) {
        requestedIdeaUrls.push(url)
        return jsonResponse(
          makeThreadDetail({
            id: 'th-c1-v1',
            corpus_id: 'c1',
            snapshot_id: 'snap-c1-s1',
            thread_key: 'shared-debate',
            version: 1,
            latest_version: 2,
            title: 'Спор v1 в S1',
          }),
        )
      }
      if (url.includes('/ideas/c2-thread')) {
        requestedIdeaUrls.push(url)
        return jsonResponse(
          makeThreadDetail({
            id: 'th-c2-v1',
            corpus_id: 'c2',
            snapshot_id: 'snap-c2-live',
            thread_key: 'c2-thread',
            version: 1,
            latest_version: 1,
            title: 'Ветка корпуса 2',
          }),
        )
      }
      if (url.includes('/source') || url.includes('/microscope')) {
        return jsonResponse({ detail: 'not found' }, 404)
      }
      if (url.includes('/observatory') || url.includes('/group-portrait')) {
        return jsonResponse({ detail: 'not found' }, 404)
      }
      return jsonResponse({})
    })

    // Start directly on historical S1 thread in corpus c1 with no explicit version param
    window.history.replaceState(
      {},
      '',
      '/?view=ideas&corpus=c1&idea=shared-debate&idea_snapshot=snap-c1-s1',
    )
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <App />
      </QueryClientProvider>,
    )

    // IdeaHistoryView must request version=1 matching snap-c1-s1 summary (not omit version -> v2!)
    expect(await screen.findByRole('heading', { name: 'Спор v1 в S1' })).toBeTruthy()
    expect(requestedIdeaUrls.some((u) => u.includes('/ideas/shared-debate?version=1'))).toBe(true)

    // Simulate popstate Back to a deep link on corpus c2
    window.history.replaceState({}, '', '/?corpus=c2&snapshot=snap-c2-live&message=m2')
    fireEvent(window, new PopStateEvent('popstate'))

    await screen.findByText(/Снимок snap-c2-/)

    // Now click "Идеи и споры" -> MUST query c2's snap-c2-live, NEVER c1's stale snap-c1-s1!
    fireEvent.click(screen.getByRole('button', { name: 'Идеи и споры' }))
    expect(await screen.findByRole('heading', { name: 'Ветка корпуса 2' })).toBeTruthy()
    expect(
      requestedThreadsUrls.some(
        (u) => u.includes('/c2/threads') && u.includes('snap-c1-s1'),
      ),
    ).toBe(false)
    expect(window.location.search).not.toContain('snap-c1-s1')

    // Now simulate cross-corpus popstate Back to c1's historical S1 idea -> MUST preserve snap-c1-s1
    // and NEVER be clobbered to snap-c1-s2 by [corpusId] effects!
    const countBeforeBack = requestedThreadsUrls.length
    window.history.replaceState(
      {},
      '',
      '/?view=ideas&corpus=c1&idea=shared-debate&idea_snapshot=snap-c1-s1',
    )
    fireEvent(window, new PopStateEvent('popstate'))

    expect(await screen.findByRole('heading', { name: 'Спор v1 в S1' })).toBeTruthy()
    expect(screen.getByText(/Исторический снимок/i)).toBeTruthy()
    const urlsAfterBack = requestedThreadsUrls.slice(countBeforeBack)
    expect(urlsAfterBack.some((u) => u.includes('/c1/threads') && u.includes('snap-c1-s2'))).toBe(
      false,
    )
  })
})
