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
import { MethodTip } from './MethodTip'
import { countRu, dateRu, intRu, shareRu } from './ui/formatRu'
import {
  Fold,
  MethodError,
  MethodFigure,
  MethodLoading,
  MethodPage,
  MethodSection,
  MethodTable,
  MethodTrust,
  MoreButton,
} from './ui/MethodFrame'
import { numRu } from './ui/methodLabels'
import { useMore } from './ui/useMore'
import { ScrollArea } from './ui/ScrollArea'

const LABEL = 'Лаборатория восстановления'

const ENGINES: Record<string, string> = {
  change_point: 'Точки изменения',
  community: 'Сообщества Leiden',
  hmm: 'Скрытые состояния',
  receiver_choice: 'Выбор адресата',
  receiver_null: 'Нулевые модели',
  semantic_change_apd: 'Семантический сдвиг',
  survival: 'Время ожидания',
  hawkes_timing: 'Процесс Хоукса',
}
/** The order of the columns. «Без тренда» accompanies «Эффекта нет», so it gets no column of its own. */
const CONDITIONS: Record<string, string> = {
  no_effect: 'Эффекта нет',
  weak_effects: 'Слабый эффект',
  short_histories: 'Короткая история',
  irregular_gaps: 'Неровные паузы',
  informative_truncation_missingness: 'Пропуски',
  misspecification: 'Неверная модель',
  actor_churn: 'Смена состава',
  spurious_missed_relational_events: 'Ошибки событий',
}
const OTHER_CONDITIONS: Record<string, string> = {
  stationary: 'Без тренда',
  deferred_engine: 'Метода ещё нет',
}
const NOT_BUILT = 'deferred_engine'

const EVIDENCE: Record<string, { text: string; tone: string }> = {
  development_measurement_only: { text: 'Измерено при разработке', tone: '' },
  engine_unavailable: { text: 'Результатов нет', tone: 'warn' },
  frozen_development_contract: { text: 'Правила заморожены', tone: '' },
  held_out_manifest_passed: { text: 'Контрольная проверка пройдена', tone: 'acc' },
  held_out_manifest_failed: { text: 'Контрольная проверка не пройдена', tone: 'warn' },
  held_out_manifest_incomplete: { text: 'Контрольная проверка не закончена', tone: 'dash' },
}
const FAMILIES: Record<string, string> = {
  'semantic-change-window-family': 'Окна для семантического сдвига',
}

const engineRu = (engine: string) => ENGINES[engine] ?? engine
const conditionRu = (code: string) => CONDITIONS[code] ?? OTHER_CONDITIONS[code] ?? code

function EvidenceChip({ status }: { status: string }) {
  const known = EVIDENCE[status]
  return <span className={`vw-chip ${known?.tone ?? ''}`}>{known?.text ?? status}</span>
}

type CellState = 'none' | 'frozen' | 'run' | 'passed' | 'unknown'
const CELLS: Record<CellState, string> = {
  passed: 'Контрольная проверка пройдена',
  run: 'Есть прогон разработки',
  frozen: 'Сценарий есть, не запускался',
  none: 'Сценария нет',
  unknown: 'Метод ещё не реализован',
}

function ReportCard({ report }: { report: RecoveryReport }) {
  const { repetitions, available_repetitions: available, convergence_rate: converged } = report.metrics
  const measured = Object.entries(report.metrics).filter(
    ([, value]) => value === null || typeof value === 'number' || typeof value === 'string',
  )
  return (
    <article className="lab-card">
      <header>
        <h3>{engineRu(report.engine)}</h3>
        <EvidenceChip status={report.evidence_status} />
      </header>
      <p className="ov-note">
        {report.manifest_role === 'DEVELOPMENT' ? 'Прогон разработки' : 'Контрольный прогон'},{' '}
        {dateRu(report.created_at)}
        {report.scenarios?.length ? `: ${report.scenarios.map((item) => item.scenario_key).join(', ')}` : ''}
      </p>
      <p>
        {typeof repetitions === 'number' ? `Повторов ${repetitions}. ` : null}
        {typeof available === 'number' ? `Результат получен в ${available}. ` : null}
        {typeof converged === 'number' ? `Сошлось ${shareRu(converged)}. ` : null}
        {report.interpretation_scope.scientific_fit_gate_updated === true
          ? 'Рабочий порог изменён.'
          : 'Рабочий порог не менялся.'}
      </p>
      {measured.length ? (
        <Fold title={`Все показатели: ${measured.length}`}>
          <MethodTable
            head={['Показатель', 'Значение']}
            numeric={[1]}
            minWidth={260}
            rows={measured.map(([name, value]) => ({
              key: name,
              cells: [
                <code>{name}</code>,
                typeof value === 'number'
                  ? numRu(value, Number.isInteger(value) ? 0 : 3)
                  : value === null
                    ? '—'
                    : String(value),
              ],
            }))}
          />
        </Fold>
      ) : null}
    </article>
  )
}

export function RecoveryLabWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const templates = useQuery({
    queryKey: ['recovery-lab-templates'],
    queryFn: ({ signal }) => fetchRecoveryLabTemplates(signal),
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
  const refresh = () => client.invalidateQueries({ queryKey: ['recovery-lab-reports', corpusId] })
  const run = useMutation({
    mutationFn: (templateId: string) =>
      runRecoveryLabTemplate(corpusId, { template_id: templateId, manifest_role: 'DEVELOPMENT' }),
    onSuccess: refresh,
  })
  const evaluateHeldOut = useMutation({
    mutationFn: (contractId: string) => evaluateRecoveryHeldOutManifest(corpusId, contractId),
    onSuccess: refresh,
  })
  const results = [...(reports.data ?? [])]
    .filter((report) => report.report_kind !== 'recovery_contract')
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
  const shownResults = useMore(results, 3)

  const failed = templates.error ?? reports.error ?? families.error ?? preflights.error
  if (failed)
    return (
      <MethodPage
        label={LABEL}
        title="Лаборатория не открылась"
        lead="Сценарии и отчёты не загрузились. Данные архива это не затронуло."
      >
        <p className="mt-error" role="alert">
          {failed.message}
        </p>
      </MethodPage>
    )
  if (!templates.data || !reports.data || !families.data || !preflights.data)
    return <MethodLoading label={LABEL}>Загружаем сценарии…</MethodLoading>

  const contracts = reports.data.filter((report) => report.report_kind === 'recovery_contract')
  const passed = results.filter((report) => report.evidence_status === 'held_out_manifest_passed')
  const keysOf = (items: RecoveryReport[]) =>
    new Set(items.flatMap((item) => (item.scenarios ?? []).map((scenario) => scenario.scenario_key)))
  const passedKeys = keysOf(passed)
  const runKeys = keysOf(results)

  /* Which method was tried under which condition */
  const present = new Set(templates.data.flatMap((template) => template.conditions))
  const columns = [
    ...Object.keys(CONDITIONS).filter((code) => present.has(code)),
    ...[...present].filter((code) => !(code in CONDITIONS) && !(code in OTHER_CONDITIONS)),
  ]
  const known = Object.keys(ENGINES)
  const engines = [...new Set(templates.data.map((template) => template.engine))].sort(
    (a, b) => (known.indexOf(a) + 1 || 99) - (known.indexOf(b) + 1 || 99),
  )
  const cell = (engine: string, condition: string): CellState => {
    const own = templates.data.filter((template) => template.engine === engine)
    if (own.every((template) => template.conditions.includes(NOT_BUILT))) return 'unknown'
    const here = own.filter((template) => template.conditions.includes(condition))
    if (!here.length) return 'none'
    if (here.every((template) => passedKeys.has(template.id))) return 'passed'
    return here.some((template) => runKeys.has(template.id)) ? 'run' : 'frozen'
  }
  const matrix = engines.map((engine) => columns.map((condition) => cell(engine, condition)))
  const used = (Object.keys(CELLS) as CellState[]).filter((state) =>
    matrix.some((row) => row.includes(state)),
  )

  return (
    <MethodPage
      label={LABEL}
      title="Лаборатория восстановления"
      lead="Мы сами создаём данные с известным ответом и смотрим, найдёт ли его метод. Если не находит на синтетике, верить ему на архиве рано."
    >
      <MethodError error={run.error ?? evaluateHeldOut.error} />
      {columns.length ? (
        <MethodFigure
          title={`${countRu(templates.data.length, 'испытание', 'испытания', 'испытаний')} для ${countRu(engines.length, 'метода', 'методов', 'методов')}. Пустые клетки — непроверенные условия`}
          cap="Зёрна контрольных прогонов намеренно скрыты, виден только хеш. Повторный контрольный прогон вернёт первый результат."
        >
          <ScrollArea className="ov-table-wrap" label="Испытания методов по условиям">
            <table className="lab-matrix">
              <thead>
                <tr>
                  <th scope="col">
                    <span className="sr-only">Метод</span>
                  </th>
                  {columns.map((condition) => (
                    <th key={condition} scope="col">
                      {conditionRu(condition)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {engines.map((engine, row) => (
                  <tr key={engine}>
                    <th scope="row">{engineRu(engine)}</th>
                    {matrix[row].map((state, column) => (
                      <td key={columns[column]}>
                        <span className={`lab-cell ${state}`} title={CELLS[state]}>
                          <i aria-hidden="true" />
                          <span className="sr-only">{CELLS[state]}</span>
                        </span>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollArea>
          <ul className="lab-key">
            {used.map((state) => (
              <li key={state}>
                <span className={`lab-cell ${state}`} aria-hidden="true">
                  <i />
                </span>
                {CELLS[state]}
              </li>
            ))}
          </ul>
        </MethodFigure>
      ) : null}

      <div className="vw-two">
        <MethodSection
          rule={false}
          title={results.length ? `Отчёты: ${results.length}` : 'Отчётов пока нет'}
        >
          {results.length ? (
            shownResults.shown.map((report) => <ReportCard key={report.id} report={report} />)
          ) : (
            <p>
              Запустите любой сценарий разработки ниже. Рабочие пороги от этого не изменятся.
            </p>
          )}
          <MoreButton list={shownResults} />
        </MethodSection>
        <MethodSection
          rule={false}
          title={
            <>
              Семейства проверок <MethodTip tip="specificationFamilies" />
            </>
          }
          sub="Заранее объявленные варианты настроек. Лучший не выбирается."
        >
          {families.data.length ? (
            families.data.map((family) => {
              const available = family.members.filter((member) => member.status === 'bound').length
              const unavailable = family.members.length - available
              const summary = family.evaluation?.summary
              return (
                <article className="lab-card" key={family.id}>
                  <header>
                    <h3>{FAMILIES[family.family_key] ?? family.family_key}</h3>
                  </header>
                  <div className="lab-units" aria-hidden="true">
                    {family.members.map((member) => (
                      <i key={member.member_id} className={member.status === 'bound' ? '' : 'none'} />
                    ))}
                  </div>
                  <p>
                    Посчитано вариантов: {available} из {family.members.length}.{' '}
                    {unavailable ? `Недоступно: ${unavailable}. ` : null}
                    {summary
                      ? `С ошибкой: ${summary.failed_member_ids.length}. `
                      : 'Общей оценки ещё нет. '}
                    {family.dependence_policy.correlated_specifications_are_independent_replications
                      ? null
                      : 'Варианты связаны между собой и не заменяют независимое повторение.'}
                  </p>
                </article>
              )
            })
          ) : (
            <p>Ни одного семейства не зарегистрировано.</p>
          )}
        </MethodSection>
      </div>

      <MethodSection
        title="Замороженные правила"
        sub="Правило решает, какой результат на синтетике считать достаточным. Человек замораживает его до контрольного прогона."
      >
        {contracts.length ? (
          <div className="lab-cards">
            {contracts.map((contract) => {
              const evaluated = results.find(
                (item) =>
                  item.report_kind === 'held_out_manifest_evaluation' &&
                  item.source_report_ids.includes(contract.id),
              )
              const manifest = contract.interpretation_scope.held_out_manifest as
                | { content_hash?: unknown }
                | null
                | undefined
              const hash = typeof manifest?.content_hash === 'string' ? manifest.content_hash : null
              return (
                <article className="lab-card" key={contract.id}>
                  <header>
                    <h3>{engineRu(contract.engine)}</h3>
                    <EvidenceChip status={(evaluated ?? contract).evidence_status} />
                  </header>
                  <p>
                    Допусков: {Object.keys(contract.recovery_tolerances).length}. Требований к
                    данным: {Object.keys(contract.sample_eligibility_rules).length}.{' '}
                    {contract.interpretation_scope.development_grid_coverage === 'partial'
                      ? 'При разработке пройдены не все сценарии метода.'
                      : null}
                  </p>
                  <p className="ov-note">
                    {hash ? `Хеш контрольного набора: ${hash.slice(0, 12)}` : 'Контрольного набора нет'}
                  </p>
                  <button
                    type="button"
                    className="vw-btn sm"
                    disabled={evaluateHeldOut.isPending || Boolean(evaluated) || !hash}
                    onClick={() => evaluateHeldOut.mutate(contract.id)}
                  >
                    <ShieldCheck size={15} aria-hidden="true" />{' '}
                    {evaluated
                      ? 'Контрольный прогон проведён'
                      : evaluateHeldOut.isPending
                        ? 'Проверяем…'
                        : 'Провести контрольный прогон'}
                  </button>
                  {evaluated ? null : (
                    <p className="ov-note">Прогон один: после него правило менять поздно.</p>
                  )}
                </article>
              )
            })}
          </div>
        ) : (
          <p>Замороженных правил пока нет. Программа сама порогов не создаёт.</p>
        )}
      </MethodSection>

      <MethodSection
        title="Все сценарии"
        sub="Прогон разработки помогает выбрать правила. Контрольный оценивает уже замороженные."
      >
        <MethodTable
          head={['Сценарий', 'Метод', 'Условия', 'Объём', 'Прогон']}
          numeric={[3]}
          minWidth={860}
          rows={templates.data.map((template) => {
            const preflight = preflights.data[template.id]
            const notBuilt = template.conditions.includes(NOT_BUILT)
            const running = run.isPending && run.variables === template.id
            return {
              key: template.id,
              cells: [
                <code>{template.id}</code>,
                engineRu(template.engine),
                template.conditions.map((code) => conditionRu(code).toLowerCase()).join(', '),
                `${preflight ? intRu(preflight.estimated_input.units) : '—'}, повторов ${template.repetitions}`,
                <>
                  <button
                    type="button"
                    className="vw-btn sm"
                    aria-label={`Запустить ${template.id}`}
                    disabled={run.isPending || notBuilt || !preflight?.allowed}
                    onClick={() => run.mutate(template.id)}
                  >
                    <Play size={14} aria-hidden="true" /> {running ? 'Считаем…' : 'Запустить'}
                  </button>
                  {preflight && !preflight.allowed ? (
                    <small className="lab-refusal">{preflight.refusal_reason}</small>
                  ) : null}
                </>,
              ],
            }
          })}
        />
      </MethodSection>

      <MethodSection title="Что это доказывает">
        <ul className="mt-limits lab-scope">
          <li>Синтетика проверяет только объявленный способ порождения данных.</li>
          <li>Русские языковые метки и причинные выводы она не подтверждает.</li>
          <li>Без достаточных свидетельств метод остаётся диагностикой или недоступен.</li>
          <li>Грубая оценка возбуждения не считается подогнанной моделью Хоукса.</li>
        </ul>
      </MethodSection>

      <MethodTrust
        value={{
          templates: templates.data,
          reports: reports.data,
          specification_families: families.data,
        }}
        run={
          results.length
            ? { text: `Прогонов: ${results.length}`, done: true }
            : { text: 'Прогонов нет', done: false }
        }
        limits={[
          'Отчёта о валидности для лаборатории нет.',
          passed.length
            ? `Контрольную проверку прошли: ${[...new Set(passed.map((report) => engineRu(report.engine)))].join(', ')}.`
            : 'Ни один метод пока не прошёл контрольную проверку.',
        ]}
        tech={[
          ...families.data.map(
            (family): [string, string] => [
              `${family.family_key}@${family.family_version}`,
              `${family.manifest_role}, вариантов ${family.members.length} из ${family.budget}, выбор лучшего: ${String(family.selection_policy.best_result_selection)}, популяция ${family.population_hash.slice(0, 12)}`,
            ],
          ),
          ...reports.data.map(
            (report): [string, string] => [
              `Отчёт ${report.id.slice(0, 8)}`,
              `${report.engine}, ${report.evidence_status}, ${report.content_hash.slice(0, 12)}`,
            ],
          ),
        ]}
      />
    </MethodPage>
  )
}
