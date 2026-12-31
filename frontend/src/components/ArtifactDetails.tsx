import { ChevronDown, ChevronRight } from 'lucide-react'
import { useState } from 'react'

import type { ValidityCheck, ValidityReport } from '../api/types'
import { MethodTip } from './MethodTip'

type NamedValidityReport = {
  key: string
  report: ValidityReport
}

const stateLabels: Record<ValidityCheck['state'], string> = {
  passed: 'пройдено',
  failed: 'ошибка',
  unavailable: 'недоступно',
  unassessed: 'не оценено',
  not_applicable: 'не применимо',
}

function findValidityReports(value: unknown): NamedValidityReport[] {
  if (!value || typeof value !== 'object') return []
  const record = value as Record<string, unknown>
  const reports: NamedValidityReport[] = []
  if (record.validity_report && typeof record.validity_report === 'object') {
    reports.push({ key: 'result', report: record.validity_report as ValidityReport })
  }
  if (record.validity_reports && typeof record.validity_reports === 'object') {
    for (const [key, report] of Object.entries(record.validity_reports as Record<string, unknown>)) {
      if (report && typeof report === 'object') {
        reports.push({ key, report: report as ValidityReport })
      }
    }
  }
  return reports
}

function scientificValidityLabel(value: string) {
  if (value === 'unassessed') return 'не оценена'
  if (value === 'provisional') return 'предварительная'
  if (value === 'validated') return 'подтверждена'
  return value
}

function validityLabel(reports: NamedValidityReport[]) {
  const states = [...new Set(reports.map(({ report }) => report.scientific_validity))]
  if (states.length === 1) return scientificValidityLabel(states[0])
  return states.map(scientificValidityLabel).join(' · ')
}

function actionableText(check: ValidityCheck) {
  if (check.state === 'failed') {
    return 'Действие: исправьте причину и пересчитайте проверку перед научным продвижением.'
  }
  if (check.state === 'unavailable') {
    return 'Действие: добавьте недостающие данные или зависимость и повторите проверку.'
  }
  if (check.state === 'unassessed') {
    return 'Действие: выполните и зафиксируйте проверку перед научным продвижением.'
  }
  return null
}

function messageIdsFromEvidence(reference: Record<string, unknown>) {
  const ids = new Set<string>()
  if (reference.object_type === 'message' && typeof reference.object_id === 'string') {
    ids.add(reference.object_id)
  }
  for (const field of ['message_id', 'source_message_id', 'target_message_id', 'reply_message_id']) {
    const value = reference[field]
    if (typeof value === 'string') ids.add(value)
  }
  return [...ids]
}

function ReferenceLinks({
  runRefs,
  evidenceRefs,
}: {
  runRefs: string[]
  evidenceRefs: Array<Record<string, unknown>>
}) {
  if (!runRefs.length && !evidenceRefs.length) return null
  return (
    <div className="validity-references">
      {runRefs.map((runId) => (
        <a
          href={`/api/analysis-runs/${encodeURIComponent(runId)}/executions`}
          key={`run-${runId}`}
          rel="noreferrer"
          target="_blank"
        >
          run {runId}
        </a>
      ))}
      {evidenceRefs.map((reference, index) => {
        const messageIds = messageIdsFromEvidence(reference)
        return (
          <span className="validity-evidence-ref" key={`evidence-${index}`}>
            {messageIds.map((messageId) => (
              <a
                href={`/api/messages/${encodeURIComponent(messageId)}/microscope`}
                key={messageId}
                rel="noreferrer"
                target="_blank"
              >
                message {messageId}
              </a>
            ))}
            <code>{JSON.stringify(reference)}</code>
          </span>
        )
      })}
    </div>
  )
}

function ValidityCheckRow({ check }: { check: ValidityCheck }) {
  const action = actionableText(check)
  return (
    <li className={`validity-check ${check.state}`}>
      <div>
        <strong>{check.name}</strong>
        <span>{stateLabels[check.state]}</span>
      </div>
      {check.reason ? <small>{check.reason}</small> : null}
      {action ? <small className="validity-action">{action}</small> : null}
      <ReferenceLinks evidenceRefs={check.evidence_refs} runRefs={check.run_refs} />
    </li>
  )
}

function ValidityCheckGroup({ title, checks }: { title: string; checks: ValidityCheck[] }) {
  return (
    <section className="validity-check-group">
      <h5>{title}</h5>
      <ul>
        {checks.map((check, index) => (
          <ValidityCheckRow check={check} key={`${check.name}-${index}`} />
        ))}
      </ul>
    </section>
  )
}

function ValidityReportDetails({ entry, showKey }: { entry: NamedValidityReport; showKey: boolean }) {
  const { key, report } = entry
  const scientificChecks = [
    report.statistical_eligibility,
    report.temporal_eligibility,
    report.uncertainty,
    report.multiplicity,
    report.stability,
    report.sensitivity,
  ]
  return (
    <article className="validity-report-details">
      {showKey ? <h4>{key}</h4> : null}
      <dl className="validity-overview">
        <div><dt>Выполнение</dt><dd>{report.execution_status}</dd></div>
        <div><dt>Проверка источника</dt><dd>{report.source_review_status}</dd></div>
        <div><dt>Научная валидность</dt><dd>{scientificValidityLabel(report.scientific_validity)}</dd></div>
        <div><dt>Продвижение</dt><dd>{report.promotion_disposition}</dd></div>
        <div><dt>Эффективный n</dt><dd>{report.effective_sample_size ?? 'не задан'}</dd></div>
        <div><dt>Эффективные кластеры</dt><dd>{report.effective_cluster_count ?? 'не заданы'}</dd></div>
        <div><dt>Области обобщения</dt><dd>{report.generalization_domains.length ? report.generalization_domains.join(' · ') : 'не заявлены'}</dd></div>
        <div><dt>Недостающие контроли</dt><dd>{report.missing_controls.length ? report.missing_controls.join(' · ') : 'нет'}</dd></div>
      </dl>
      {report.input_provenance_checks.length ? (
        <ValidityCheckGroup checks={report.input_provenance_checks} title="Входы и происхождение" />
      ) : null}
      <ValidityCheckGroup checks={scientificChecks} title="Статистическая и временная пригодность" />
      {report.unavailable_reasons.length ? (
        <div className="validity-unavailable-reasons">
          <strong>Причины недоступности</strong>
          <ul>{report.unavailable_reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
        </div>
      ) : null}
      <ReferenceLinks evidenceRefs={report.evidence_refs} runRefs={report.run_refs} />
    </article>
  )
}

export function ArtifactDetails({ value, title = 'Полный технический результат' }: {
  value: unknown
  title?: string
}) {
  const [validityOpen, setValidityOpen] = useState(false)
  const [rawOpen, setRawOpen] = useState(false)
  const validityReports = findValidityReports(value)
  const unavailable = validityReports.flatMap(({ report }) => report.unavailable_reasons)
  return (
    <section className="artifact-details">
      {validityReports.length ? (
        <div className="validity-summary" aria-label="Научная валидность результата">
          <strong>Валидность: {validityLabel(validityReports)}</strong>
          <span>
            Выполнение: {[...new Set(validityReports.map(({ report }) => report.execution_status))].join(' · ')};
            {' '}проверка источника: {[...new Set(validityReports.map(({ report }) => report.source_review_status))].join(' · ')};
            {' '}научная валидность: {validityLabel(validityReports)}.
          </span>
          {unavailable.length ? <small>{[...new Set(unavailable)].join(' · ')}</small> : null}
          <button
            aria-expanded={validityOpen}
            className="validity-details-toggle"
            onClick={() => setValidityOpen((value) => !value)}
            type="button"
          >
            {validityOpen ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
            Проверки валидности
          </button>
        </div>
      ) : (
        <div className="validity-summary unassessed" aria-label="Научная валидность результата">
          <strong>Валидность: не оценена</strong>
          <span>Для результата нет ValidityReport; научная валидность не оценена.</span>
        </div>
      )}
      {validityOpen ? (
        <div className="validity-details-panel">
          {validityReports.map((entry) => (
            <ValidityReportDetails
              entry={entry}
              key={entry.key}
              showKey={validityReports.length > 1 || entry.key !== 'result'}
            />
          ))}
        </div>
      ) : null}
      <header className="artifact-details-heading">
        <button aria-expanded={rawOpen} onClick={() => setRawOpen((value) => !value)} type="button">
          {rawOpen ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
          <strong>{title}</strong>
        </button>
        <MethodTip tip="technicalResult" />
      </header>
      {rawOpen ? <pre>{JSON.stringify(value, null, 2)}</pre> : null}
    </section>
  )
}
