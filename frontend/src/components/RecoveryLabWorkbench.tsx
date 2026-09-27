import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play, ShieldCheck } from 'lucide-react'

import {
  fetchRecoveryLabTemplates,
  fetchRecoveryReports,
  runRecoveryLabTemplate,
} from '../api/client'
import type { RecoveryReport } from '../api/types'
import { MethodTip } from './MethodTip'

const engineNames: Record<string, string> = {
  receiver_choice: 'Receiver choice / REM',
  survival: 'Kaplan–Meier survival',
  change_point: 'Change-point diagnostics',
  hmm: 'Hard-EM HMM',
  receiver_null: 'Receiver-label nulls',
  community: 'Leiden communities',
  hawkes_timing: 'Fitted Hawkes timing',
}

function formatMetric(value: unknown) {
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return String(value)
    return Math.abs(value) >= 100 ? value.toFixed(1) : value.toFixed(3)
  }
  if (typeof value === 'string') return value
  if (value === null) return 'unavailable'
  return JSON.stringify(value)
}

function metricRows(report: RecoveryReport) {
  return Object.entries(report.metrics)
    .filter(([, value]) => ['number', 'string'].includes(typeof value) || value === null)
    .slice(0, 10)
}

export function RecoveryLabWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const templates = useQuery({
    queryKey: ['recovery-lab-templates'],
    queryFn: fetchRecoveryLabTemplates,
  })
  const reports = useQuery({
    queryKey: ['recovery-lab-reports', corpusId],
    queryFn: () => fetchRecoveryReports(corpusId),
  })
  const run = useMutation({
    mutationFn: (request: {
      templateId: string
      role: 'DEVELOPMENT' | 'HELD_OUT_EVALUATION'
      contractId?: string
    }) => runRecoveryLabTemplate(corpusId, {
      template_id: request.templateId,
      manifest_role: request.role,
      ...(request.contractId ? { recovery_contract_report_id: request.contractId } : {}),
    }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['recovery-lab-reports', corpusId] })
    },
  })

  if (templates.isLoading || reports.isLoading) {
    return <main className="recovery-empty">Загружаем LAB-01…</main>
  }
  if (templates.error || reports.error) {
    return (
      <main className="recovery-empty" aria-label="Лаборатория надёжности">
        <ShieldCheck />
        <h1>Не удалось открыть LAB-01</h1>
        <p>{String(templates.error ?? reports.error)}</p>
      </main>
    )
  }

  const templateItems = templates.data ?? []
  const reportItems = reports.data ?? []
  const contracts = reportItems.filter((report) => report.report_kind === 'recovery_contract')
  const simulationReports = reportItems.filter(
    (report) => report.report_kind === 'simulation_result',
  )

  return (
    <main className="recovery-workbench" aria-label="Лаборатория надёжности">
      <header>
        <span>LAB-01 · RECOVERY TESTS · PROVISIONAL</span>
        <h1 className="method-heading">Лаборатория восстановления <MethodTip tip="recoveryLab" /></h1>
        <p>
          Синтетическая проверка статистических движков. Development evidence выбирает правила;
          held-out manifest оценивает уже замороженный контракт. Production fit gate не меняется
          автоматически.
        </p>
      </header>
      {run.error ? <div className="recovery-error">{String(run.error)}</div> : null}
      <section className="recovery-grid">
        <article className="recovery-wide">
          <h2>Замороженные сценарии</h2>
          <small>
            Held-out seed values намеренно скрыты; отображается только hash manifest. Повторный
            held-out запуск того же scenario manifest переиспользует исходный результат.
          </small>
          {templateItems.map((template) => {
            const contract = contracts.find((item) => item.engine === template.engine)
            const evaluated = simulationReports.find(
              (item) => item.manifest_role === 'HELD_OUT_EVALUATION'
                && item.scenarios.some((scenario) => scenario.scenario_key === template.id),
            )
            return (
              <div className="recovery-scenario" key={template.id}>
                <div>
                  <strong>{template.id}</strong>
                  <span>{engineNames[template.engine] ?? template.engine}</span>
                  <small>{template.conditions.join(' · ')}</small>
                  <small>
                    reps {template.repetitions} · dev seeds {template.development_seed_schedule.length}
                    {' · '}held-out {template.held_out_seed_schedule_hash.slice(0, 12)}…
                  </small>
                </div>
                <div className="recovery-actions">
                  <button
                    type="button"
                    disabled={run.isPending}
                    onClick={() => run.mutate({ templateId: template.id, role: 'DEVELOPMENT' })}
                  >
                    <Play /> Development
                  </button>
                  <button
                    type="button"
                    disabled={run.isPending || !contract || Boolean(evaluated)}
                    title={!contract ? 'Сначала нужен frozen development recovery contract' : undefined}
                    onClick={() => contract && run.mutate({
                      templateId: template.id,
                      role: 'HELD_OUT_EVALUATION',
                      contractId: contract.id,
                    })}
                  >
                    <ShieldCheck /> {evaluated ? 'Held-out выполнен' : 'Held-out один раз'}
                  </button>
                </div>
              </div>
            )
          })}
        </article>

        <article>
          <h2>Recovery contracts</h2>
          <small>
            Пороговые правила здесь только читаются. Сервер не создаёт recovery tolerance или
            sample-eligibility threshold автоматически.
          </small>
          {contracts.length === 0 ? <p>Замороженных development-контрактов пока нет.</p> : null}
          {contracts.map((report) => (
            <div key={report.id}>
              <strong>{engineNames[report.engine] ?? report.engine}</strong>
              <span>{report.evidence_status}</span>
              <small>
                tolerances {Object.keys(report.recovery_tolerances).length} · eligibility rules{' '}
                {Object.keys(report.sample_eligibility_rules).length}
              </small>
            </div>
          ))}
        </article>

        <article>
          <h2>Научная граница</h2>
          <p>Simulation evidence относится только к объявленным synthetic DGP.</p>
          <p>Русские linguistic labels и причинные интерпретации этим не валидируются.</p>
          <p>Текущий excitation moment baseline не считается fitted Hawkes timing model.</p>
          <p>Недостаток evidence оставляет метод diagnostic-only или unavailable.</p>
        </article>

        <article className="recovery-wide">
          <h2>Recovery reports</h2>
          {simulationReports.length === 0 ? <p>Запусков пока нет.</p> : null}
          {simulationReports.map((report) => (
            <div className="recovery-report" key={report.id}>
              <div>
                <strong>{engineNames[report.engine] ?? report.engine}</strong>
                <span>{report.manifest_role} · {report.evidence_status}</span>
                <small>report {report.id.slice(0, 8)} · {report.content_hash.slice(0, 12)}…</small>
              </div>
              <dl>
                {metricRows(report).map(([key, value]) => (
                  <div key={key}>
                    <dt>{key}</dt>
                    <dd>{formatMetric(value)}</dd>
                  </div>
                ))}
              </dl>
              <small>
                production gate updated:{' '}
                {report.interpretation_scope.scientific_fit_gate_updated === true ? 'yes' : 'no'}
              </small>
            </div>
          ))}
        </article>
      </section>
    </main>
  )
}
