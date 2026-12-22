import { Gauge } from 'lucide-react'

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

export function AnalysisPreflightDetails({ preflight }: { preflight: AnalysisPreflightValue }) {
  const inputCount = preflight.estimated_input.messages ?? preflight.estimated_input.units
  const inputLabel =
    preflight.estimated_input.unit === 'messages'
      ? 'сообщений'
      : preflight.estimated_input.unit.replaceAll('_', ' ')
  const classLabel =
    EXECUTION_CLASS_LABELS[preflight.execution_class] ?? preflight.execution_class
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
  return <AnalysisPreflightDetails preflight={query.data} />
}
