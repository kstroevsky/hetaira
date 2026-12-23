import '../styles/guide.css'

import { useQuery } from '@tanstack/react-query'
import { HelpCircle } from 'lucide-react'

import { fetchRecalculationStatus } from '../api/client'
import { Figure } from './guide/parts'
import { METHOD_GROUPS } from './Sidebar'
import { methodStatus, methodStatusTitle } from './ui/methodStatus'

/** Which layer each method writes to; a layer reads only the layers above it. */
const LAYERS = [
  ['L0', 'Источник', 'Неизменяемые реплики', ['Разметка']],
  ['L1', 'Наблюдения', 'Что видно в тексте', ['Лингвистика', 'Граф диалога', 'Аргументы', 'Идентичность']],
  [
    'L2',
    'Измерения',
    'Что посчитано',
    ['Позиции', 'Исходы', 'Потоки знаний', 'Динамика', 'Состояния', 'Сети', 'Статистика'],
  ],
  ['?', 'Проверка', 'Можно ли верить', ['Надёжность', 'Возможности', 'Эксперименты']],
] as const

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
  const { data: status } = useQuery({
    queryKey: ['recalculation-status', corpusId, snapshotId ?? 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId),
  })

  return (
    <div className="vw-page mt-page gd-page">
      <div className="vw-main">
        <header className="vw-head">
          <div>
            <h1>Методы и проверка</h1>
            <p className="vw-lead">
              15 рабочих столов отвечают на четыре вопроса. Начните с вопроса, а не с названия
              метода.
            </p>
          </div>
        </header>

        <div className="gd-hub">
          {METHOD_GROUPS.map(({ question, items }) => (
            <section key={question} aria-label={question}>
              <h2>{question}</h2>
              <ul>
                {items.map(({ label, icon: Icon, runType, subtitle }) => {
                  const state = methodStatus(runType, status)
                  const title = state && methodStatusTitle(runType, state)
                  return (
                    <li key={label}>
                      <button type="button" onClick={() => onOpenMethod(label)}>
                        <Icon aria-hidden="true" size={20} />
                        <span>
                          <b>{label}</b>
                          <small>{subtitle}</small>
                        </span>
                        {state ? (
                          <i className={`hx-st ${state}`} role="img" title={title} aria-label={title} />
                        ) : null}
                      </button>
                    </li>
                  )
                })}
              </ul>
            </section>
          ))}
        </div>

        <div className="hx-key">
          <span className="hx-key-item">
            <i className="hx-st ok" aria-hidden="true" /> Рассчитано или расчёт не нужен
          </span>
          <span className="hx-key-item">
            <i className="hx-st old" aria-hidden="true" /> Устарело после правок авторства
          </span>
          <span className="hx-key-item">
            <i className="hx-st no" aria-hidden="true" /> Нет расчёта
          </span>
          <button type="button" className="ov-link" onClick={onOpenGuide}>
            <HelpCircle aria-hidden="true" size={15} />
            Как читать графики и знаки
          </button>
        </div>

        <Figure
          title="Что на чём стоит"
          lead="Каждый слой читает только слои выше. Поэтому правка авторства внизу не меняет источник, а источник меняет всё."
        >
          <ol className="gd-layers">
            {LAYERS.map(([level, name, text, methods]) => (
              <li key={level}>
                <span className={`gd-lv ${level === '?' ? 'l3' : level.toLowerCase()}`}>{level}</span>
                <div>
                  <b>{name}</b>
                  <small>{text}</small>
                </div>
                <div className="vw-acts">
                  {methods.map((method) => (
                    <button
                      key={method}
                      type="button"
                      className="vw-btn sm"
                      aria-label={`${method}, слой «${name}»`}
                      onClick={() => onOpenMethod(method)}
                    >
                      {method}
                    </button>
                  ))}
                </div>
              </li>
            ))}
            <li className="people">
              <span className="gd-lv l3">L3</span>
              <p>
                <b>Интерпретации</b> пишут люди в «Обзоре», «Участниках», «Отношениях» и «Идеях». Ни
                один метод их не создаёт.
              </p>
            </li>
          </ol>
        </Figure>
      </div>
    </div>
  )
}
