import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BookOpenCheck } from 'lucide-react'

import { fetchRecalculationStatus } from '../api/client'
import { METHOD_GROUPS } from './Sidebar'
import { MarkLegend, ValiditySteps } from './ui/EpistemicMarks'

type MethodMeta = {
  runType: string
  level: 'L1' | 'L2' | 'Протокол'
  summary: string
}

const METHOD_META: Record<string, MethodMeta> = {
  Разметка: {
    runType: 'reference-annotations',
    level: 'Протокол',
    summary: 'Слепая ручная разметка, двойной контроль, дрейф аннотаторов и замороженные срезы.',
  },
  'Граф диалога': {
    runType: 'conversation-graph',
    level: 'L1',
    summary: 'Явные ответы из источника, потоковый проход 100k+ и лексические кандидаты на проверку.',
  },
  Лингвистика: {
    runType: 'linguistic-analysis',
    level: 'L1',
    summary: 'Разбор каждого слова: словарь, догадки, неразобранные токены, сущности и отрицания.',
  },
  Идентичность: {
    runType: 'semantic-identity',
    level: 'L2',
    summary: 'Тематические профили, дискурсивные роли и маркеры самопрезентации с опорой на цитаты.',
  },
  Аргументы: {
    runType: 'reasoning-graph',
    level: 'L1',
    summary: 'Тезисы, основания, контраргументы и связи поддержки/оспаривания внутри дискуссии.',
  },
  Позиции: {
    runType: 'stance-trajectories',
    level: 'L2',
    summary: 'Траектории отношения участников по сессиям без подстановки молчания за согласие.',
  },
  Исходы: {
    runType: 'outcome-events',
    level: 'L2',
    summary: 'Принятые, отложенные и снятые решения с явным учётом незавершённых исходов.',
  },
  'Потоки знаний': {
    runType: 'knowledge-flow',
    level: 'L2',
    summary: 'Введение, подхват и переформулирование терминов и предложений между участниками.',
  },
  Динамика: {
    runType: 'interaction-dynamics',
    level: 'L2',
    summary: 'Ритм сессий, время отклика, темп переписки и неравномерность участия.',
  },
  Состояния: {
    runType: 'semantic-state-dynamics',
    level: 'L2',
    summary: 'Смена режимов и фаз обсуждения по времени без сглаживания длинных пауз.',
  },
  Сети: {
    runType: 'network-sequence-dynamics',
    level: 'L2',
    summary: 'Графы взаимодействия, посредничество, взаимность и сравнение со случайными перестановками.',
  },
  Статистика: {
    runType: 'statistical-synthesis',
    level: 'L2',
    summary: 'Разложение Китагавы, бутстреп-интервалы, границы пропусков и проверка устойчивости.',
  },
  Надёжность: {
    runType: 'recovery-laboratory',
    level: 'Протокол',
    summary: 'Контроль дрейфа, хронологические срезы и воспроизводимость расчётов по снимкам.',
  },
  Возможности: {
    runType: 'capabilities',
    level: 'Протокол',
    summary: 'Реестр локальных модулей, статусы готовности и границы применимости инструментов.',
  },
  Эксперименты: {
    runType: 'experimental-information-affect',
    level: 'L2',
    summary: 'Экспериментальные расчёты, отделённые от подтверждённых выводов обсерватории.',
  },
}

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
          Карта всех 15 аналитических и проверочных инструментов Hetaira. Каждый метод работает
          локально на этом компьютере и возвращает наблюдения со ссылками на исходные реплики.
        </p>
      </header>

      <section className="hx-fig" aria-label="Как устроена проверка методов">
        <header>
          <h2>Готово, сверено и доказано — три разных ступени</h2>
          <p>
            Завершённый автоматический расчёт не означает научную валидность. Перед переносом
            результата в исследование его сверяют с текстом источника и проверяют протоколами.
          </p>
        </header>
        <ValiditySteps
          steps={[
            {
              label: '1. Расчёт',
              detail: 'Локальный конвейер обработал снимок корпуса',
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
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '12px 20px', alignItems: 'center' }}>
          <MarkLegend />
          <button
            type="button"
            className="secondary-small"
            style={{ marginLeft: 'auto' }}
            onClick={onOpenGuide}
          >
            <BookOpenCheck aria-hidden="true" size={14} /> Как читать графики и знаки
          </button>
        </div>
      </section>

      {METHOD_GROUPS.map(({ group, items }) => (
        <section key={group} className="hx-fig" aria-label={group}>
          <header>
            <h2>{group}</h2>
          </header>
          <div className="hx-methods-grid">
            {items.map(({ label, icon: Icon }) => {
              const meta = METHOD_META[label]
              const isMethodRunning = isRunning && currentRunType === meta?.runType
              const isStale = Boolean(meta && staleSet.has(meta.runType))
              const isCalculated = Boolean(meta && calculatedSet.has(meta.runType))
              const isProtocol = meta?.level === 'Протокол'
              const statusClass = isMethodRunning
                ? 'hx-chip acc'
                : isStale
                  ? 'hx-chip warn'
                  : isProtocol
                    ? 'hx-chip'
                    : hasStatusData && !isCalculated
                      ? 'hx-chip'
                      : 'hx-chip ok'
              const statusLabel = isMethodRunning
                ? 'Считается…'
                : isStale
                  ? 'Устарело'
                  : isProtocol
                    ? 'Протокол'
                    : hasStatusData && !isCalculated
                      ? 'Нет расчёта'
                      : 'Рассчитано'

              return (
                <button
                  key={label}
                  type="button"
                  className="hx-method-card"
                  onClick={() => onOpenMethod(label)}
                >
                  <div className="hx-method-card-head">
                    <span className="hx-method-title">
                      <Icon aria-hidden="true" size={16} />
                      <strong>{label}</strong>
                    </span>
                    <span className={statusClass}>{statusLabel}</span>
                  </div>
                  <p className="hx-method-desc">{meta?.summary}</p>
                  <div className="hx-method-foot">
                    <span className="hx-chip">{meta?.level ?? 'L2'}</span>
                    <span className="hx-method-open">
                      Открыть <ArrowRight aria-hidden="true" size={14} />
                    </span>
                  </div>
                </button>
              )
            })}
          </div>
        </section>
      ))}
    </div>
  )
}
