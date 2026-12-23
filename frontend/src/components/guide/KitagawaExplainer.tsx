import { type ReactNode, useState } from 'react'

import { Figure, GoTo, Units } from './parts'

function fmtSigned(value: number): string {
  const clean = Math.abs(value) < 0.05 ? 0 : value
  const sign = clean > 0 ? '+' : clean < 0 ? '−' : ''
  return `${sign}${Math.abs(clean).toFixed(1).replace('.', ',')}`
}

function fmtNum(value: number, digits = 1): string {
  return value.toFixed(digits).replace('.', ',')
}

function Way({
  title,
  hard,
  easy,
  children,
}: {
  title: string
  /** [checked, all] before and after */
  hard: [[number, number], [number, number]]
  easy: [[number, number], [number, number]]
  children: ReactNode
}) {
  const row = (name: string, [before, after]: typeof hard) => (
    <>
      <span>{name}</span>
      <Units size="big" tone="early" full={before[0]} empty={before[1] - before[0]} />
      <Units size="big" full={after[0]} empty={after[1] - after[0]} />
    </>
  )
  return (
    <div className="gd-way">
      <h3>{title}</h3>
      <div>
        <span />
        <p>
          <b>Раньше</b>
          <strong>70 %</strong>
        </p>
        <p className="late">
          <b>Позже</b>
          <strong>90 %</strong>
        </p>
        {row('Трудные', hard)}
        {row('Лёгкие', easy)}
      </div>
      <p>{children}</p>
    </div>
  )
}

/** Column width is the share of a task type, height is how often it was checked. */
function Mosaic({
  title,
  average,
  share,
  rates,
  tone,
  testId,
}: {
  title: string
  average: number
  share: number
  rates: [number, number]
  tone: 'early' | 'late'
  testId?: string
}) {
  const parts: Array<[string, number, number]> = [
    ['Миграции', share, rates[0]],
    ['UI', 1 - share, rates[1]],
  ]
  return (
    <div className="gd-mosaic">
      <p>
        <b>{title}</b> <span data-testid={testId}>{fmtNum(average)} %</span>
      </p>
      <div className={tone}>
        {parts.map(([name, width, rate]) => (
          <div key={name} style={{ flexGrow: width * 100 }}>
            <i style={{ height: `${rate * 100}%` }} />
            {width > 0.15 ? <b>{fmtNum(rate * 100, 0)} %</b> : null}
          </div>
        ))}
        <hr style={{ bottom: `${average}%` }} />
      </div>
      <p>
        {parts.map(([name, width]) => (
          <span key={name} style={{ flexGrow: width * 100 }}>
            {width > 0.08 ? name : ''}
          </span>
        ))}
      </p>
    </div>
  )
}

export function KitagawaExplainer({ onOpenOverview }: { onOpenOverview: () => void }) {
  const [migrationShare, setMigrationShare] = useState(60)
  const [ruleImproved, setRuleImproved] = useState(true)
  const [unknownEarly, setUnknownEarly] = useState(1)
  const [unknownLate, setUnknownLate] = useState(2)

  // Kitagawa common-support decomposition
  const a: [number, number] = [4 / 8, 4 / 6]
  const b: [number, number] = ruleImproved ? [10 / 12, 6 / 8] : a
  const p = 8 / 14
  const q = migrationShare / 100
  const r0 = (p * a[0] + (1 - p) * a[1]) * 100
  const r1 = (q * b[0] + (1 - q) * b[1]) * 100
  const totalShift = r1 - r0
  const compShift =
    ((q - p) * ((a[0] + b[0]) / 2) + (p - q) * ((a[1] + b[1]) / 2)) * 100
  const withinShift =
    ((b[0] - a[0]) * ((p + q) / 2) + (b[1] - a[1]) * ((2 - p - q) / 2)) * 100

  const barStyle = (val: number) => {
    const pos = (v: number) => ((v + 15) / 50) * 100
    const left = pos(Math.min(0, val))
    const width = Math.max((Math.abs(val) / 50) * 100, 1)
    return { left: `${Math.max(0, Math.min(99, left))}%`, width: `${Math.min(100, width)}%` }
  }

  const kitagawaVerdict = ruleImproved
    ? Math.abs(compShift) < 1
      ? 'Почти весь рост — внутри типов задач: и миграции, и UI проверяют чаще.'
      : compShift > 0
        ? 'Рост общий, но часть его создана сменой состава задач.'
        : 'Смена состава скрывает часть роста: внутри типов задач он больше, чем в среднем.'
    : Math.abs(compShift) < 1
      ? 'Проверяют как раньше, состав почти прежний. Средняя доля стоит на месте.'
      : compShift > 0
        ? 'Никто не стал проверять чаще, а средняя доля выросла. Вот почему сравнивать средние опасно.'
        : 'Никто не стал проверять реже, а средняя доля упала: изменился только состав.'

  // Conservative missingness bounds: [L_later - U_earlier, U_later - L_earlier]
  const lEarly = (30 / 42) * 100
  const uEarly = ((30 + unknownEarly) / 42) * 100
  const lLate = (38 / 43) * 100
  const uLate = ((38 + unknownLate) / 43) * 100
  const lowBound = lLate - uEarly
  const highBound = uLate - lEarly
  const boundsCrossZero = lowBound <= 0.01

  const scale60to100 = (pct: number) => Math.max(0, Math.min(100, ((pct - 60) / 40) * 100))

  const stripAt = (value: number) => ((value + 25) / 60) * 100
  const range = `от ${fmtSigned(lowBound)} до ${fmtSigned(highBound)} п.п.`

  return (
    <>
      <Figure
        title="Среднее выросло одинаково, а истории разные"
        lead="Один квадрат — одно решение, закрашен, если решение проверили. Раньше и позже по 10 решений."
        caption="Поэтому рядом с ростом Hetaira показывает, что случилось внутри одинаковых групп."
      >
        <div className="gd-two wide">
          <Way title="Стали проверять чаще" hard={[[3, 6], [5, 6]]} easy={[[4, 4], [4, 4]]}>
            Трудных решений столько же, но проверяют их чаще: было 3 из 6, стало 5 из 6.{' '}
            <b>Изменилось поведение.</b>
          </Way>
          <Way title="Просто сменились задачи" hard={[[3, 6], [1, 2]]} easy={[[4, 4], [8, 8]]}>
            Трудные проверяют как раньше, каждое второе. Их всего лишь стало меньше: было 6, стало 2.{' '}
            <b>Поведение прежнее.</b>
          </Way>
        </div>
      </Figure>

      <Figure
        title="Попробуйте сами: проверяют чаще или сменились задачи?"
        lead="Ширина столбца — доля типа задач, высота — доля проверенных решений. Подвигайте состав и посмотрите, что будет, если проверять как раньше."
      >
        <div className="gd-two wide">
          <div className="gd-stack">
            <div className="gd-mosaics">
              <Mosaic title="До правил" average={r0} share={p} rates={a} tone="early" />
              <Mosaic
                title="После"
                average={r1}
                share={q}
                rates={b}
                tone="late"
                testId="kitagawa-r1"
              />
            </div>
            <label className="gd-range">
              <span>
                Доля миграций в позднем периоде: <b>{migrationShare} %</b>
              </span>
              <input
                type="range"
                aria-label="Доля миграций в позднем периоде"
                min={0}
                max={100}
                value={migrationShare}
                onChange={(event) => setMigrationShare(Number(event.target.value))}
              />
            </label>
            <div className="vw-acts">
              <div className="vw-seg" role="group" aria-label="Как часто проверяют после">
                <button type="button" aria-pressed={ruleImproved} onClick={() => setRuleImproved(true)}>
                  Проверяют чаще
                </button>
                <button
                  type="button"
                  aria-pressed={!ruleImproved}
                  onClick={() => setRuleImproved(false)}
                >
                  Проверяют как раньше
                </button>
              </div>
              <button
                type="button"
                className="ov-link"
                onClick={() => {
                  setMigrationShare(60)
                  setRuleImproved(true)
                }}
              >
                Вернуть как было
              </button>
            </div>
          </div>

          <div className="gd-stack">
            <strong className="gd-big" data-testid="kitagawa-total">
              {fmtSigned(totalShift)} п.п.
            </strong>
            <p className="gd-say" aria-live="polite">
              {kitagawaVerdict}
            </p>
            <dl className="gd-parts">
              {(
                [
                  ['Весь сдвиг', totalShift, 'ink'],
                  ['Проверяют чаще', withinShift, 'late'],
                  ['Сменился состав', compShift, 'early'],
                ] as const
              ).map(([label, value, tone]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>
                    <span aria-hidden="true">
                      <i className={tone} style={barStyle(value)} />
                    </span>
                    <b>{fmtSigned(value)}</b>
                  </dd>
                </div>
              ))}
            </dl>
            <p className="gd-cap">
              Обе части всегда складываются во весь сдвиг. Это разложение Китагавы: изменение
              поведения взвешено средним составом, изменение состава — средним поведением.
            </p>
          </div>
        </div>
      </Figure>

      <Figure
        title="Сколько неизвестного выдержит вывод?"
        lead="Доля реплик с откликом до и после середины архива. Переведите часть квадратов в «неизвестно»."
        caption="Нижняя граница: поздний период без неизвестных откликов минус ранний, где все неизвестные откликнулись. Верхняя — наоборот. Это не доверительный интервал, а честный разброс из-за пропусков."
      >
        <div className="gd-two wide">
          <div className="gd-stack">
            {(
              [
                ['Раньше', 30, 12, unknownEarly, setUnknownEarly, 'early'],
                ['Позже', 38, 5, unknownLate, setUnknownLate, ''],
              ] as const
            ).map(([label, full, rest, unknown, setUnknown, tone]) => (
              <div key={label} className="gd-unknown">
                <p>
                  <b>{label}</b>{' '}
                  <span>
                    {full} с откликом, {unknown} неизвестно, {rest - unknown} без отклика
                  </span>
                </p>
                <Units tone={tone} full={full} unknown={unknown} empty={rest - unknown} />
                <input
                  type="range"
                  aria-label={`Неизвестно ${label.toLowerCase()}`}
                  min={0}
                  max={rest}
                  value={unknown}
                  onChange={(event) => setUnknown(Number(event.target.value))}
                />
              </div>
            ))}
            <div>
              <button
                type="button"
                className="vw-btn sm"
                onClick={() => {
                  setUnknownEarly(1)
                  setUnknownLate(2)
                }}
              >
                Вернуть как было
              </button>
            </div>
          </div>

          <div className="gd-stack">
            <div className="gd-bounds" aria-hidden="true">
              {(
                [
                  ['Раньше', lEarly, uEarly, 'early'],
                  ['Позже', lLate, uLate, 'late'],
                ] as const
              ).map(([label, low, high, tone]) => (
                <div key={label}>
                  <span>{label}</span>
                  <div>
                    <i className={tone} style={{ width: `${scale60to100(low)}%` }} />
                    <i
                      className="hatch"
                      style={{ width: `${scale60to100(high) - scale60to100(low)}%` }}
                    />
                  </div>
                </div>
              ))}
              <p>
                <span>60 %</span>
                <span>100 %</span>
              </p>
            </div>
            <dl className="gd-cases">
              <dt>Худший случай</dt>
              <dd>
                {fmtNum(lLate)} − {fmtNum(uEarly)} ={' '}
                <b data-testid="missing-low">{fmtSigned(lowBound)} п.п.</b>
              </dd>
              <dt>Лучший случай</dt>
              <dd>
                {fmtNum(uLate)} − {fmtNum(lEarly)} ={' '}
                <b data-testid="missing-high">{fmtSigned(highBound)} п.п.</b>
              </dd>
            </dl>
            <div className="gd-strip" role="img" aria-label={`Границы сдвига: ${range}`}>
              <i
                className={boundsCrossZero ? 'crosses' : ''}
                style={{
                  left: `${stripAt(lowBound)}%`,
                  width: `${Math.max(stripAt(highBound) - stripAt(lowBound), 0.8)}%`,
                }}
              />
              <hr style={{ left: `${stripAt(0)}%` }} />
              <span style={{ left: `${stripAt(0)}%` }}>без изменений</span>
            </div>
            <p className="gd-say" aria-live="polite" data-testid="missing-verdict">
              {boundsCrossZero
                ? 'Направление неизвестно: граница дошла до нуля или ниже.'
                : 'Рост есть при любом исходе неизвестных.'}
            </p>
          </div>
        </div>
      </Figure>

      <div>
        <GoTo onClick={onOpenOverview}>Где это в архиве: разбор в «Обзоре»</GoTo>
      </div>
    </>
  )
}
