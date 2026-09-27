import { ChevronDown, ChevronRight } from 'lucide-react'
import { useState } from 'react'

import type { ValidityReport } from '../api/types'
import { MethodTip } from './MethodTip'

function findValidityReports(value: unknown): ValidityReport[] {
  if (!value || typeof value !== 'object') return []
  const record = value as Record<string, unknown>
  const reports: ValidityReport[] = []
  if (record.validity_report && typeof record.validity_report === 'object') {
    reports.push(record.validity_report as ValidityReport)
  }
  if (record.validity_reports && typeof record.validity_reports === 'object') {
    reports.push(...Object.values(record.validity_reports as Record<string, ValidityReport>))
  }
  return reports
}

function validityLabel(reports: ValidityReport[]) {
  const states = [...new Set(reports.map((report) => report.scientific_validity))]
  if (states.length === 1) {
    if (states[0] === 'unassessed') return 'не оценена'
    if (states[0] === 'provisional') return 'предварительная'
    return states[0]
  }
  return states.join(' · ')
}

export function ArtifactDetails({ value, title = 'Полный технический результат' }: {
  value: unknown
  title?: string
}) {
  const [open, setOpen] = useState(false)
  const validityReports = findValidityReports(value)
  const unavailable = validityReports.flatMap((report) => report.unavailable_reasons)
  return (
    <section className="artifact-details">
      {validityReports.length ? (
        <div className="validity-summary" aria-label="Научная валидность результата">
          <strong>Валидность: {validityLabel(validityReports)}</strong>
          <span>Выполнение задачи и научная валидность учитываются отдельно.</span>
          {unavailable.length ? <small>{[...new Set(unavailable)].join(' · ')}</small> : null}
        </div>
      ) : (
        <div className="validity-summary unassessed" aria-label="Научная валидность результата">
          <strong>Валидность: не оценена</strong>
          <span>Для результата нет ValidityReport; научная валидность не оценена.</span>
        </div>
      )}
      <header className="artifact-details-heading">
        <button aria-expanded={open} onClick={() => setOpen((value) => !value)} type="button">
          {open ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
          <strong>{title}</strong>
        </button>
        <MethodTip tip="technicalResult" />
      </header>
      {open ? <pre>{JSON.stringify(value, null, 2)}</pre> : null}
    </section>
  )
}
