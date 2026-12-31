import { useQuery } from '@tanstack/react-query'
import { Gauge } from 'lucide-react'

import { fetchAnalysisPreflight } from '../api/client'
import type { AnalysisPreflight as AnalysisPreflightValue } from '../api/types'

const integer = new Intl.NumberFormat('ru-RU')
const bytes = new Intl.NumberFormat('ru-RU', {
  notation: 'compact',
  maximumFractionDigits: 1,
})

function capSummary(caps: Record<string, number>) {
  return Object.entries(caps)
    .map(([key, value]) => `${key.replaceAll('_', ' ')}: ${integer.format(value)}`)
    .join(' · ')
}

export function AnalysisPreflightDetails({ preflight }: { preflight: AnalysisPreflightValue }) {
  const inputCount = preflight.estimated_input.messages ?? preflight.estimated_input.units
  const inputLabel = preflight.estimated_input.unit === 'messages'
    ? 'сообщений'
    : preflight.estimated_input.unit.replaceAll('_', ' ')
  return (
    <aside
      className={`analysis-preflight ${preflight.allowed ? '' : 'blocked'}`}
      aria-label="Оценка ресурсов анализа"
    >
      <Gauge aria-hidden="true" />
      <div>
        <strong>{preflight.execution_class}</strong>
        <span>
          {integer.format(inputCount)} {inputLabel} · вход ≤{' '}
          {bytes.format(preflight.estimated_input.text_bytes_upper_bound)} B · выход ≈{' '}
          {integer.format(preflight.estimated_output.rows)} строк /{' '}
          {bytes.format(preflight.estimated_output.bytes)} B
        </span>
        <small>{preflight.peak_memory_strategy}</small>
        <small>Лимиты: {capSummary(preflight.configured_resource_caps)}</small>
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
  const query = useQuery({
    queryKey: ['analysis-preflight', corpusId, runType, includeEncoder, selectedMessages],
    queryFn: () => fetchAnalysisPreflight(corpusId, runType, includeEncoder, selectedMessages),
  })
  if (!query.data?.estimated_input || !query.data.estimated_output) return null
  return <AnalysisPreflightDetails preflight={query.data} />
}
