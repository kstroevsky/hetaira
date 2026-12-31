import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarRange, Gauge, Scissors } from 'lucide-react'
import { useState } from 'react'

import { createCorpusDateSlice, previewCorpusDateSlice } from '../api/client'
import type { AnalysisPreflight as AnalysisPreflightValue } from '../api/types'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'

const integer = new Intl.NumberFormat('ru-RU')
const bytes = new Intl.NumberFormat('ru-RU', {
  notation: 'compact',
  maximumFractionDigits: 1,
})

const EXECUTION_CLASS_LABELS: Record<string, string> = {
  STREAMING: 'Потоковый режим · STREAMING',
  MATRIX: 'Матричный режим · MATRIX',
  'SMALL-N RESEARCH': 'Исследовательский лимит · SMALL-N RESEARCH',
}

const CAP_LABELS: Record<string, string> = {
  max_input_messages: 'макс. сообщений',
  max_input_units: 'макс. единиц',
  max_matrix_messages: 'макс. сообщений (матрица)',
  max_matrix_units: 'макс. единиц (матрица)',
  max_batch_messages: 'пакет',
  max_rss_mib: 'лимит ОЗУ (МиБ)',
  max_elapsed_seconds: 'лимит времени (с)',
  max_result_bytes: 'лимит вывода (Б)',
  lexical_vocab_max: 'словарь',
  latency_reservoir_max: 'выборка пауз',
  semantic_windows_max: 'окна тем',
  mention_history: 'окно упоминаний',
  local_parser_batch: 'пакет парсера',
  candidate_history_max: 'окно кандидатов',
}

function capSummary(caps: Record<string, number>) {
  return Object.entries(caps)
    .map(([key, value]) => `${CAP_LABELS[key] ?? key.replaceAll('_', ' ')}: ${integer.format(value)}`)
    .join(' · ')
}

function nextDayIso(dateStr: string): string {
  const parsed = new Date(`${dateStr}T00:00:00Z`)
  if (Number.isNaN(parsed.getTime())) return dateStr
  parsed.setUTCDate(parsed.getUTCDate() + 1)
  return parsed.toISOString().slice(0, 10)
}

function DateSliceInlineBuilder({
  corpusId,
  snapshotId,
}: {
  corpusId: string
  snapshotId: string
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [dateFrom, setDateFrom] = useState('')
  const [dateToInclusive, setDateToInclusive] = useState('')
  const dateToExclusive = dateToInclusive ? nextDayIso(dateToInclusive) : undefined

  const previewQuery = useQuery({
    queryKey: ['date-slice-preview', corpusId, snapshotId, dateFrom, dateToExclusive ?? ''],
    queryFn: () =>
      previewCorpusDateSlice(corpusId, {
        snapshotId,
        dateFrom: dateFrom || undefined,
        dateToExclusive,
      }),
    enabled: open && Boolean(corpusId),
    retry: false,
  })

  const createMutation = useMutation({
    mutationFn: () =>
      createCorpusDateSlice(corpusId, {
        snapshot_id: snapshotId,
        date_from: dateFrom || undefined,
        date_to_exclusive: dateToExclusive,
      }),
    onSuccess: async (created) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['corpora'] }),
        queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
      ])
      window.dispatchEvent(
        new CustomEvent('hetaira:select-corpus', {
          detail: { corpusId: created.corpus_id },
        }),
      )
    },
  })

  if (!open) {
    return (
      <div className="date-slice-trigger-row">
        <button
          type="button"
          className="secondary-btn"
          onClick={() => setOpen(true)}
        >
          <Scissors aria-hidden="true" size={14} /> Создать безопасный срез по датам (≤ 10 000 сообщ.)
        </button>
      </div>
    )
  }

  const preview = previewQuery.data
  const minDate = preview?.archive_min_sent_at?.slice(0, 10)
  const maxDate = preview?.archive_max_sent_at?.slice(0, 10)
  const canCreate = Boolean(
    preview?.within_small_n_limit && (dateFrom || dateToInclusive) && !createMutation.isPending,
  )

  return (
    <div className="date-slice-panel" role="region" aria-label="Создание ограниченного среза по датам">
      <div className="date-slice-header">
        <CalendarRange aria-hidden="true" size={15} />
        <strong>Ограниченный срез для исследовательских моделей</strong>
      </div>
      <small>
        Создаёт отдельный неизменяемый срез корпуса с сохранением исходных реплик и связей;
        основной архив остаётся без изменений.
        {minDate && maxDate ? ` Диапазон архива: ${minDate} .. ${maxDate}.` : ''}
      </small>
      <div className="date-slice-inputs">
        <label>
          От
          <input
            type="date"
            value={dateFrom}
            min={minDate}
            max={maxDate}
            onChange={(e) => setDateFrom(e.target.value)}
          />
        </label>
        <label>
          До (включительно)
          <input
            type="date"
            value={dateToInclusive}
            min={dateFrom || minDate}
            max={maxDate}
            onChange={(e) => setDateToInclusive(e.target.value)}
          />
        </label>
      </div>
      {previewQuery.isError ? (
        <em className="date-slice-error">
          {previewQuery.error instanceof Error
            ? previewQuery.error.message
            : String(previewQuery.error)}
        </em>
      ) : preview ? (
        <div
          className={
            preview.within_small_n_limit ? 'date-slice-status ok' : 'date-slice-status over'
          }
        >
          В диапазоне: <strong>{integer.format(preview.matched_messages)}</strong> сообщений (лимит:{' '}
          {integer.format(preview.small_n_limit)}).{' '}
          {preview.matched_messages === 0
            ? 'Выберите непустой интервал.'
            : preview.within_small_n_limit
              ? 'Готово к безопасному расчёту.'
              : 'Сузьте период, чтобы уложиться в лимит.'}
        </div>
      ) : null}
      {createMutation.isError ? (
        <em className="date-slice-error">
          {createMutation.error instanceof Error
            ? createMutation.error.message
            : String(createMutation.error)}
        </em>
      ) : null}
      <div className="date-slice-actions">
        <button
          type="button"
          className="primary-btn"
          disabled={!canCreate}
          onClick={() => createMutation.mutate()}
        >
          <Scissors aria-hidden="true" size={14} />{' '}
          {createMutation.isPending ? 'Создаём срез…' : 'Создать срез и открыть'}
        </button>
        <button
          type="button"
          className="secondary-btn"
          disabled={createMutation.isPending}
          onClick={() => setOpen(false)}
        >
          Скрыть
        </button>
      </div>
    </div>
  )
}

export function AnalysisPreflightDetails({
  preflight,
  corpusId,
}: {
  preflight: AnalysisPreflightValue
  corpusId?: string
}) {
  const inputCount = preflight.estimated_input.messages ?? preflight.estimated_input.units
  const inputLabel =
    preflight.estimated_input.unit === 'messages'
      ? 'сообщений'
      : preflight.estimated_input.unit.replaceAll('_', ' ')
  const classLabel =
    EXECUTION_CLASS_LABELS[preflight.execution_class] ?? preflight.execution_class
  const showSliceBuilder = Boolean(
    corpusId &&
      !preflight.allowed &&
      preflight.execution_class === 'SMALL-N RESEARCH' &&
      preflight.estimated_input.unit === 'messages',
  )
  return (
    <aside
      className={`analysis-preflight ${preflight.allowed ? '' : 'blocked'}`}
      aria-label="Оценка ресурсов анализа"
    >
      <Gauge aria-hidden="true" />
      <div>
        <strong>{classLabel}</strong>
        <span>
          {integer.format(inputCount)} {inputLabel} · вход ≤{' '}
          {bytes.format(preflight.estimated_input.text_bytes_upper_bound)} Б · выход ≈{' '}
          {integer.format(preflight.estimated_output.rows)} строк /{' '}
          {bytes.format(preflight.estimated_output.bytes)} Б
        </span>
        <small>Лимиты: {capSummary(preflight.configured_resource_caps)}</small>
        {!preflight.allowed ? (
          <small>
            Запуск заблокирован защитой от перегрузки памяти: объём выборки превышает безопасный
            предел этого режима.
          </small>
        ) : null}
        {preflight.refusal_reason ? <em>{preflight.refusal_reason}</em> : null}
        {showSliceBuilder && corpusId ? (
          <DateSliceInlineBuilder corpusId={corpusId} snapshotId={preflight.snapshot_id} />
        ) : null}
      </div>
    </aside>
  )
}

export function AnalysisPreflight({
  corpusId,
  runType,
  includeEncoder,
  selectedMessages,
}: {
  corpusId: string
  runType: string
  includeEncoder?: boolean
  selectedMessages?: number
}) {
  const query = useAnalysisPreflight({
    corpusId,
    runType,
    includeEncoder,
    selectedMessages,
  })
  if (!query.data?.estimated_input || !query.data.estimated_output) return null
  return <AnalysisPreflightDetails preflight={query.data} corpusId={corpusId} />
}
