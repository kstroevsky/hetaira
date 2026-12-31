import { Tags } from 'lucide-react'

import { ExampleRibbon, Figure, Units } from './parts'
import { ScrollArea } from '../ui/ScrollArea'

const SETS = [
  ['Ноябрь', 16, 'dev', 'настройка'],
  ['Январь', 18, 'train', 'обучение'],
  ['Март', 14, 'test', 'проверка'],
  ['Апрель', 28, 'train', 'обучение'],
  ['Май', 13, 'train', 'обучение'],
] as const

const TOTALS = [
  [52, 'Обучение', 'По ним правят правила'],
  [16, 'Настройка', 'По ним выбирают вариант'],
  [12, 'Проверка', 'Открывают один раз, в конце'],
]

const STEPS = [
  { title: 'Правила разбиения', text: 'Записаны и неизменны', units: <Units tone="early" full={6} /> },
  {
    title: 'Контрольная выборка',
    text: '12 реплик, выбраны без сигналов',
    units: <Units full={12} />,
  },
  {
    title: 'Отбор для обучения',
    text: 'Сигналы: разногласие, редкость, трудность',
    units: <Units tone="ink" full={5} empty={9} />,
  },
  {
    title: 'Слепая очередь',
    text: 'Человек не видит, почему выпала реплика',
    units: <Units empty={14} />,
  },
]

const REPEATS = [168, 336, 504]
const at = (hours: number) => 60 + (hours / 620) * 940

export function ProtocolsExplainer({ onOpenAnnotations }: { onOpenAnnotations: () => void }) {
  return (
    <>
      <Figure
        title="Разговор целиком попадает только в один набор"
        lead="Размечают 80 реплик из 89. Соседние реплики не могут оказаться одновременно в обучении и в проверке."
        caption="9 реплик в набор не вошли. Число реплик в столбцах показано по архиву, числа внизу — по набору."
      >
        <ScrollArea className="gd-scroll" label="Деление реплик на наборы">
          <div className="gd-sets">
            {SETS.map(([month, size, kind, name]) => (
              <div key={month}>
                <i className={kind} style={{ height: 28 + size * 4 }} />
                <b>{month}</b>
                <small>{size} реплик</small>
                <small>{name}</small>
              </div>
            ))}
          </div>
        </ScrollArea>
        <div className="gd-three">
          {TOTALS.map(([count, name, text]) => (
            <div key={name}>
              <p>
                <strong>{count}</strong> <b>{name}</b>
              </p>
              <p>{text}</p>
            </div>
          ))}
        </div>
      </Figure>

      <Figure
        title="Проверку замораживают раньше, чем появляются подсказки"
        lead="Иначе в неё попадут только удобные или только трудные случаи."
        caption="Порядок важен: шаг 3 невозможен, пока не завершён шаг 2."
      >
        <ol className="gd-flow">
          {STEPS.map(({ title, text, units }, index) => (
            <li key={title}>
              <b>
                {index + 1}. {title}
              </b>
              {units}
              <p>{text}</p>
            </li>
          ))}
        </ol>
      </Figure>

      <Figure
        title="Человек сравнивается с самим собой неделю спустя"
        lead="Пять контрольных реплик незаметно возвращаются в очередь. Если решения разошлись, сместился аннотатор или кодбук."
        caption="Сроки задают в форме протокола. Интерфейс никогда не сообщает, что реплика повторная."
      >
        <ScrollArea className="gd-scroll" label="Повторный контроль по времени">
          <svg
            className="gd-svg"
            viewBox="0 0 1040 180"
            role="img"
            aria-label="Шкала времени: первая разметка, перерыв 24 часа, повторы через 168, 336 и 504 часа"
          >
            <defs>
              <pattern
                id="gd-pause"
                width="6"
                height="6"
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(45)"
              >
                <line x1="0" y1="0" x2="0" y2="6" stroke="var(--ink-3)" strokeWidth="1.5" />
              </pattern>
            </defs>
            <path d="M60 96H1010" className="arrow" />
            <rect
              x={at(0)}
              y="66"
              width={at(24) - at(0) + 14}
              height="60"
              fill="url(#gd-pause)"
              stroke="var(--ink-3)"
            />
            <text x={at(12) + 7} y="150" textAnchor="middle">
              перерыв 24 ч
            </text>
            <circle cx={at(0)} cy="96" r="11" className="dot full" />
            <text x={at(0) - 8} y="44" className="b">
              Первая разметка
            </text>
            {REPEATS.map((hours, index) => {
              const from = at(hours - 168) + (index ? 14 : 52)
              const to = at(hours) - 14
              return (
                <g key={hours}>
                  <path
                    d={`M${from} 84C${from + 40} 58,${to - 40} 58,${to} 84`}
                    className="hop"
                  />
                  <text x={(from + to) / 2} y="58" textAnchor="middle" className="dim">
                    +7 суток
                  </text>
                  <circle cx={at(hours)} cy="96" r="11" className="dot" />
                  <text x={at(hours)} y="44" textAnchor="middle" className="b">
                    Повтор {index + 1}
                  </text>
                  <text x={at(hours)} y="150" textAnchor="middle">
                    {hours} ч
                  </text>
                  <text x={at(hours)} y="168" textAnchor="middle" className="dim">
                    те же 5 реплик
                  </text>
                </g>
              )
            })}
          </svg>
        </ScrollArea>
      </Figure>

      <Figure
        title="Оценка смотрит только вперёд"
        lead="Модель видит реплики до начала среза. Всё, что позже его конца, не участвует."
      >
        <ExampleRibbon
          label="Разговоры до 22 марта можно использовать, мартовский оценивают, поздние закрыты"
          bar={(_reply, talk) => (talk === 3 ? 'added' : talk > 3 ? 'absent' : '')}
        />
        <div className="gd-periods">
          <div>
            <b>Можно использовать</b>
            <small>до 22 марта</small>
          </div>
          <div className="now">
            <b>Срез оценки</b>
            <small>март</small>
          </div>
          <div className="closed">
            <b>Закрыто</b>
            <small>после среза</small>
          </div>
        </div>
      </Figure>

      <div>
        <button type="button" className="vw-btn primary" onClick={onOpenAnnotations}>
          <Tags aria-hidden="true" size={16} />
          Открыть разметку
        </button>
      </div>
    </>
  )
}
