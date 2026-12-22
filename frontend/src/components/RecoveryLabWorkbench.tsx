import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play, ShieldCheck } from 'lucide-react'

import {
  evaluateRecoveryHeldOutManifest,
  fetchRecoveryLabPreflights,
  fetchRecoveryLabTemplates,
  fetchRecoveryReports,
  fetchSpecificationFamilies,
  runRecoveryLabTemplate,
} from '../api/client'
import type { RecoveryReport } from '../api/types'
import { AnalysisPreflightDetails } from './AnalysisPreflight'
import { ArtifactDetails } from './ArtifactDetails'
import { InteractiveHeatmapGrid } from './charts/D3ScientificCharts'
import { MethodPageHeader } from './charts/MethodChrome'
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

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? value as Record<string, unknown> : null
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
  const preflights = useQuery({
    queryKey: ['recovery-lab-preflights', corpusId],
    queryFn: () => fetchRecoveryLabPreflights(corpusId),
  })
  const families = useQuery({
    queryKey: ['specification-families', corpusId],
    queryFn: () => fetchSpecificationFamilies(corpusId),
  })
  const run = useMutation({
    mutationFn: (templateId: string) => runRecoveryLabTemplate(corpusId, {
      template_id: templateId,
      manifest_role: 'DEVELOPMENT',
    }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['recovery-lab-reports', corpusId] })
    },
  })
  const evaluateHeldOut = useMutation({
    mutationFn: (contractId: string) => evaluateRecoveryHeldOutManifest(corpusId, contractId),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['recovery-lab-reports', corpusId] })
    },
  })

  if (templates.isLoading || reports.isLoading || families.isLoading || preflights.isLoading) {
    return <main className="recovery-empty">Загружаем LAB-01…</main>
  }
  if (templates.error || reports.error || families.error || preflights.error) {
    return (
      <main className="recovery-empty" aria-label="Лаборатория надёжности">
        <ShieldCheck />
        <h1>Не удалось открыть LAB-01</h1>
        <p>{String(templates.error ?? reports.error ?? families.error ?? preflights.error)}</p>
      </main>
    )
  }

  const templateItems = templates.data ?? []
  const reportItems = reports.data ?? []
  const familyItems = families.data ?? []
  const contracts = reportItems.filter((report) => report.report_kind === 'recovery_contract')

  // Build Engine x Condition matrix dynamically from frozen recovery templates
  const uniqueEngines = Array.from(new Set(templateItems.map((t) => t.engine)))
  const uniqueConditions = Array.from(
    new Set(templateItems.flatMap((t) => t.conditions)),
  ).slice(0, 8)
  const coverageValues = uniqueEngines.map((eng) =>
    uniqueConditions.map((cond) => {
      const matched = templateItems.filter((t) => t.engine === eng && t.conditions.includes(cond))
      return matched.length > 0 ? matched.length : 0
    }),
  )

  return (
    <main className="recovery-workbench hx-method-page" aria-label="Лаборатория надёжности">
      <MethodPageHeader
        title="Лаборатория восстановления"
        lead="Мы сами создаём данные с известным ответом и смотрим, найдёт ли его метод. Production fit gate не меняется автоматически."
        statusBadge={<span className="hx-chip">LAB-01 · RECOVERY TESTS</span>}
      />

      <div className="hx-method-body">
        {run.error || evaluateHeldOut.error ? (
          <div className="recovery-error">{String(run.error ?? evaluateHeldOut.error)}</div>
        ) : null}

        {uniqueEngines.length > 0 && uniqueConditions.length > 0 ? (
          <section className="hx-fig" aria-label="Матрица покрытия синтетических испытаний">
            <header className="hx-fig-head">
              <h3>
                {templateItems.length} испытаний для {uniqueEngines.length} движков. Пустые клетки —
                непроверенные условия
              </h3>
              <p className="hx-fig-sub">
                Зёрна контрольных прогонов намеренно скрыты, виден только хеш manifest.
              </p>
            </header>
            <InteractiveHeatmapGrid
              rows={uniqueEngines.map((e) => engineNames[e] ?? e)}
              cols={uniqueConditions.map((c) => (c.length > 14 ? `${c.slice(0, 13)}…` : c))}
              values={coverageValues}
              ariaLabel="Покрытие движков по условиям испытаний"
            />
          </section>
        ) : null}

        <section className="recovery-grid">
        <article className="recovery-wide">
          <h2>Замороженные сценарии</h2>
          <small>
            Held-out seed values намеренно скрыты; отображается только hash manifest. Повторный
            held-out запуск того же scenario manifest переиспользует исходный результат.
          </small>
          {templateItems.map((template) => {
            const preflight = preflights.data?.[template.id]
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
                  {preflight ? <AnalysisPreflightDetails preflight={preflight} /> : null}
                  <button
                    type="button"
                    disabled={run.isPending || !preflight?.allowed}
                    onClick={() => run.mutate(template.id)}
                  >
                    <Play /> Development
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
          {contracts.map((report) => {
            const evaluated = reportItems.find(
              (item) => item.report_kind === 'held_out_manifest_evaluation'
                && item.source_report_ids.includes(report.id),
            )
            const manifest = asRecord(report.interpretation_scope.held_out_manifest)
            const manifestHash = typeof manifest?.content_hash === 'string'
              ? manifest.content_hash
              : null
            return (
              <div key={report.id}>
                <strong>{engineNames[report.engine] ?? report.engine}</strong>
                <span>{report.evidence_status}</span>
                <small>
                  development grid {String(report.interpretation_scope.development_grid_coverage ?? 'unknown')}
                  {manifestHash ? ` · held-out ${manifestHash.slice(0, 12)}…` : ''}
                </small>
                <small>
                  tolerances {Object.keys(report.recovery_tolerances).length} · eligibility rules{' '}
                  {Object.keys(report.sample_eligibility_rules).length}
                </small>
                <button
                  type="button"
                  disabled={evaluateHeldOut.isPending || Boolean(evaluated) || !manifestHash}
                  onClick={() => evaluateHeldOut.mutate(report.id)}
                >
                  <ShieldCheck /> {evaluated ? 'Held-out manifest выполнен' : 'Held-out manifest один раз'}
                </button>
                {evaluated ? <small>{evaluated.evidence_status}</small> : null}
              </div>
            )
          })}
        </article>

        <article>
          <h2>Научная граница</h2>
          <p>Simulation evidence относится только к объявленным synthetic DGP.</p>
          <p>Русские linguistic labels и причинные интерпретации этим не валидируются.</p>
          <p>Текущий excitation moment baseline не считается fitted Hawkes timing model.</p>
          <p>Недостаток evidence оставляет метод diagnostic-only или unavailable.</p>
        </article>

        <article className="recovery-wide">
          <h2 className="method-heading">
            Specification families <MethodTip tip="specificationFamilies" />
          </h2>
          <small>
            LAB-02 · finite predeclared sensitivity families. Correlated specifications are not
            independent replications, and the service never selects a “best” result.
          </small>
          {familyItems.length === 0 ? <p>Specification families ещё не зарегистрированы.</p> : null}
          {familyItems.map((family) => {
            const available = family.members.filter((member) => member.status === 'bound').length
            const unavailable = family.members.length - available
            return (
              <div className="recovery-report" key={family.id}>
                <div>
                  <strong>{family.family_key}@{family.family_version}</strong>
                  <span>{family.manifest_role} · {family.members.length}/{family.budget} members</span>
                  <small>{family.estimand}</small>
                  <small>
                    bound {available} · unavailable {unavailable} · population{' '}
                    {family.population_hash.slice(0, 12)}…
                  </small>
                </div>
                <dl>
                  <div>
                    <dt>winner selection</dt>
                    <dd>{String(family.selection_policy.best_result_selection)}</dd>
                  </div>
                  <div>
                    <dt>independent replications</dt>
                    <dd>
                      {String(
                        family.dependence_policy
                          .correlated_specifications_are_independent_replications,
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt>evaluation</dt>
                    <dd>{family.evaluation ? 'recorded' : 'not evaluated'}</dd>
                  </div>
                </dl>
                {family.evaluation ? (
                  <small>
                    denominator {family.evaluation.summary.family_member_denominator} · failed{' '}
                    {family.evaluation.summary.failed_member_ids.length} · unavailable{' '}
                    {family.evaluation.summary.unavailable_member_ids.length} · winner selected no
                  </small>
                ) : null}
              </div>
            )
          })}
        </article>

        <article className="recovery-wide">
          <h2>Recovery reports</h2>
          {reportItems.filter((report) => report.report_kind !== 'recovery_contract').length === 0
            ? <p>Запусков пока нет.</p>
            : null}
          {reportItems.filter((report) => report.report_kind !== 'recovery_contract').map((report) => (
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

      <ArtifactDetails
        title="Полный технический результат лаборатории"
        value={{
          templates: templateItems,
          reports: reportItems,
          specification_families: familyItems,
        }}
      />
      </div>
    </main>
  )
}
