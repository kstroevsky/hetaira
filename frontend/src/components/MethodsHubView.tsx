import { useQuery } from '@tanstack/react-query'
import { BookOpenCheck } from 'lucide-react'

import { fetchRecalculationStatus } from '../api/client'
import { METHOD_GROUPS } from './Sidebar'
import { ValiditySteps } from './ui/EpistemicMarks'

type MethodsHubViewProps = {
  corpusId: string
  snapshotId?: string
  onOpenMethod: (methodLabel: string) => void
  onOpenGuide: () => void
}

export function MethodsHubView({
  corpusId,
  snapshotId,
  onOpenMethod,
  onOpenGuide,
}: MethodsHubViewProps) {
  const recalcQuery = useQuery({
    queryKey: ['recalculation-status', corpusId, snapshotId ?? 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId),
  })

  const staleSet = new Set(recalcQuery.data?.stale_run_types ?? [])
  const calculatedSet = new Set(recalcQuery.data?.calculated_run_types ?? [])
  const hasStatusData = Boolean(recalcQuery.data)
  const currentRunType = recalcQuery.data?.current_run_type ?? null
  const isRunning = recalcQuery.data?.status === 'running'

  return (
    <div className="hx-page">
      <header className="hx-ph">
        <h1>Методы и проверка</h1>
        <p className="hx-lead">
          15 рабочих столов отвечают на четыре вопроса. Начните с вопроса, а не с названия метода.
        </p>
      </header>

      <div className="hx-methods-hub-grid" aria-label="Карта 15 методов по четырём вопросам">
        {METHOD_GROUPS.map(({ question, items }) => (
          <section key={question} className="hx-hub-group" aria-label={question}>
            <h2>{question}</h2>
            <ul className="hx-hub-list">
              {items.map(({ label, icon: Icon, runType, subtitle }) => {
                const isProtocol =
                  runType === 'capabilities' ||
                  runType === 'recovery-laboratory' ||
                  runType === 'reference-annotations'
                const isMethodRunning = isRunning && currentRunType === runType
                const isStale = staleSet.has(runType)
                const isCalculated = calculatedSet.has(runType)

                const dotClass = isMethodRunning
                  ? 'hx-st old'
                  : isStale
                    ? 'hx-st old'
                    : isProtocol
                      ? 'hx-st ok'
                      : hasStatusData && !isCalculated
                        ? 'hx-st no'
                        : 'hx-st ok'
                const statusLabel = isMethodRunning
                  ? 'Считается'
                  : isStale
                    ? 'Устарело'
                    : isProtocol
                      ? 'Протокол'
                      : hasStatusData && !isCalculated
                        ? 'Нет расчёта'
                        : 'Рассчитано'

                return (
                  <li key={label}>
                    <button
                      type="button"
                      className="hx-hub-row"
                      onClick={() => onOpenMethod(label)}
                    >
                      <Icon aria-hidden="true" size={20} className="hx-hub-icon" />
                      <span className="hx-hub-copy">
                        <strong>{label}</strong>
                        <small>{subtitle}</small>
                      </span>
                      <i
                        className={dotClass}
                        title={statusLabel}
                        aria-label={statusLabel}
                      />
                    </button>
                  </li>
                )
              })}
            </ul>
          </section>
        ))}
      </div>

      <section className="hx-hub-footer" aria-label="Ступени проверки методов">
        <div className="hx-hub-legend-row">
          <span className="hx-key-item">
            <i className="hx-st ok" aria-hidden="true" /> Рассчитано / готово
          </span>
          <span className="hx-key-item">
            <i className="hx-st old" aria-hidden="true" /> Устарело после правки
          </span>
          <span className="hx-key-item">
            <i className="hx-st no" aria-hidden="true" /> Нет расчёта
          </span>
          <button
            type="button"
            className="link-inline"
            style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            onClick={onOpenGuide}
          >
            <BookOpenCheck aria-hidden="true" size={14} /> Как читать графики и знаки
          </button>
        </div>

        <ValiditySteps
          steps={[
            {
              label: '1. Расчёт',
              detail: 'Программа закончила локальный проход',
              state: 'done',
            },
            {
              label: '2. Сверка с текстом',
              detail: 'Оператор проверил цитаты и спорные случаи',
              state: 'provisional',
            },
            {
              label: '3. Научная проверка',
              detail: 'Эталон, двойная разметка и хронологические срезы',
              state: 'pending',
            },
          ]}
        />
      </section>
    </div>
  )
}
