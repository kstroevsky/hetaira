import { useState } from 'react'

type KitagawaExplainerProps = {
  onOpenOverview?: () => void
}

function fmtSigned(value: number): string {
  const clean = Math.abs(value) < 0.05 ? 0 : value
  const sign = clean > 0 ? '+' : clean < 0 ? '−' : ''
  return `${sign}${Math.abs(clean).toFixed(1).replace('.', ',')}`
}

function fmtNum(value: number, digits = 1): string {
  return value.toFixed(digits).replace('.', ',')
}

export function KitagawaExplainer({ onOpenOverview }: KitagawaExplainerProps) {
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

  return (
    <div style={{ display: 'grid', gap: '24px' }}>
      <section className="hx-fig" aria-label="Две истории за одним средним">
        <header>
          <h2>Среднее выросло одинаково, а истории разные</h2>
          <p>
            Учебный пример: один квадрат — одно решение, закрашен, если его проверили. В обоих
            сценариях среднее растёт с 70 % до 90 %.
          </p>
        </header>
        <div className="hx-grid-2">
          <div style={{ display: 'grid', gap: '10px', padding: '14px', borderRadius: '8px', background: 'var(--sunk)' }}>
            <h3 style={{ margin: 0, fontSize: '16px' }}>1. Стали проверять чаще</h3>
            <div style={{ display: 'grid', gridTemplateColumns: '80px 1fr 1fr', gap: '8px', alignItems: 'center', fontSize: '13px' }}>
              <span />
              <strong>Раньше (70 %)</strong>
              <strong style={{ color: 'var(--accent-2)' }}>Позже (90 %)</strong>
              <span>Трудные</span>
              <div className="hx-units early">
                {Array.from({ length: 3 }, (_, i) => <i key={`a1-${i}`} />)}
                {Array.from({ length: 3 }, (_, i) => <i key={`a2-${i}`} className="n" />)}
              </div>
              <div className="hx-units">
                {Array.from({ length: 5 }, (_, i) => <i key={`b1-${i}`} />)}
                <i className="n" />
              </div>
              <span>Лёгкие</span>
              <div className="hx-units early">
                {Array.from({ length: 4 }, (_, i) => <i key={`c1-${i}`} />)}
              </div>
              <div className="hx-units">
                {Array.from({ length: 4 }, (_, i) => <i key={`d1-${i}`} />)}
              </div>
            </div>
            <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Трудных задач столько же, но проверяют их чаще: было 3 из 6, стало 5 из 6.{' '}
              <strong>Изменилось поведение.</strong>
            </p>
          </div>

          <div style={{ display: 'grid', gap: '10px', padding: '14px', borderRadius: '8px', background: 'var(--sunk)' }}>
            <h3 style={{ margin: 0, fontSize: '16px' }}>2. Просто сменились задачи</h3>
            <div style={{ display: 'grid', gridTemplateColumns: '80px 1fr 1fr', gap: '8px', alignItems: 'center', fontSize: '13px' }}>
              <span />
              <strong>Раньше (70 %)</strong>
              <strong style={{ color: 'var(--accent-2)' }}>Позже (90 %)</strong>
              <span>Трудные</span>
              <div className="hx-units early">
                {Array.from({ length: 3 }, (_, i) => <i key={`e1-${i}`} />)}
                {Array.from({ length: 3 }, (_, i) => <i key={`e2-${i}`} className="n" />)}
              </div>
              <div className="hx-units">
                <i />
                <i className="n" />
              </div>
              <span>Лёгкие</span>
              <div className="hx-units early">
                {Array.from({ length: 4 }, (_, i) => <i key={`f1-${i}`} />)}
              </div>
              <div className="hx-units">
                {Array.from({ length: 8 }, (_, i) => <i key={`g1-${i}`} />)}
              </div>
            </div>
            <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Трудные проверяют по-прежнему (каждое второе), но их доля упала с 6 до 2.{' '}
              <strong>Поведение прежнее.</strong>
            </p>
          </div>
        </div>
      </section>

      <section className="hx-fig" aria-label="Интерактивное разложение Китагавы">
        <header>
          <h2>Проверяют чаще или сменились задачи? (Разложение Китагавы)</h2>
          <p>
            Ширина столбца — доля типа задач, высота — доля проверенных решений. Подвигайте состав
            и переключите режим поведения.
          </p>
        </header>

        <div className="hx-grid-2">
          <div style={{ display: 'grid', gap: '16px', alignContent: 'start' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '18px' }}>
              <div style={{ display: 'grid', gap: '6px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '13.5px' }}>
                  <strong>До правил</strong>
                  <span className="mono-num">57,1 %</span>
                </div>
                <div
                  style={{
                    position: 'relative',
                    display: 'flex',
                    gap: '3px',
                    height: '180px',
                    borderBottom: '1.5px solid var(--ink-3)',
                  }}
                >
                  <div style={{ flex: '8 1 0', position: 'relative', background: 'var(--sunk)' }}>
                    <div
                      style={{
                        position: 'absolute',
                        left: 0,
                        right: 0,
                        bottom: 0,
                        height: '50%',
                        background: 'var(--early)',
                      }}
                    />
                    <span
                      className="mono-num"
                      style={{
                        position: 'absolute',
                        left: 0,
                        right: 0,
                        bottom: '6px',
                        textAlign: 'center',
                        fontSize: '13px',
                        fontWeight: 600,
                        color: 'var(--on-early)',
                      }}
                    >
                      50 %
                    </span>
                  </div>
                  <div style={{ flex: '6 1 0', position: 'relative', background: 'var(--sunk)' }}>
                    <div
                      style={{
                        position: 'absolute',
                        left: 0,
                        right: 0,
                        bottom: 0,
                        height: '66.7%',
                        background: 'var(--early)',
                      }}
                    />
                    <span
                      className="mono-num"
                      style={{
                        position: 'absolute',
                        left: 0,
                        right: 0,
                        bottom: '6px',
                        textAlign: 'center',
                        fontSize: '13px',
                        fontWeight: 600,
                        color: 'var(--on-early)',
                      }}
                    >
                      67 %
                    </span>
                  </div>
                  <span
                    style={{
                      position: 'absolute',
                      left: 0,
                      right: 0,
                      bottom: '57.1%',
                      borderTop: '2px dashed var(--ink)',
                    }}
                  />
                </div>
                <div style={{ display: 'flex', gap: '3px', fontSize: '12px', color: 'var(--ink-3)' }}>
                  <span style={{ flex: '8 1 0' }}>Миграции</span>
                  <span style={{ flex: '6 1 0' }}>UI</span>
                </div>
              </div>

              <div style={{ display: 'grid', gap: '6px' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '13.5px' }}>
                  <strong>После</strong>
                  <span className="mono-num" data-testid="kitagawa-r1">
                    {fmtNum(r1)} %
                  </span>
                </div>
                <div
                  style={{
                    position: 'relative',
                    display: 'flex',
                    gap: '3px',
                    height: '180px',
                    borderBottom: '1.5px solid var(--ink-3)',
                  }}
                >
                  <div
                    style={{
                      flex: `${Math.max(q * 100, 0.01)} 1 0`,
                      position: 'relative',
                      background: 'var(--sunk)',
                      overflow: 'hidden',
                    }}
                  >
                    <div
                      style={{
                        position: 'absolute',
                        left: 0,
                        right: 0,
                        bottom: 0,
                        height: `${b[0] * 100}%`,
                        background: 'var(--accent)',
                      }}
                    />
                    {q > 0.12 ? (
                      <span
                        className="mono-num"
                        style={{
                          position: 'absolute',
                          left: 0,
                          right: 0,
                          bottom: '6px',
                          textAlign: 'center',
                          fontSize: '13px',
                          fontWeight: 600,
                          color: 'var(--on)',
                        }}
                      >
                        {fmtNum(b[0] * 100, 0)} %
                      </span>
                    ) : null}
                  </div>
                  <div
                    style={{
                      flex: `${Math.max((1 - q) * 100, 0.01)} 1 0`,
                      position: 'relative',
                      background: 'var(--sunk)',
                      overflow: 'hidden',
                    }}
                  >
                    <div
                      style={{
                        position: 'absolute',
                        left: 0,
                        right: 0,
                        bottom: 0,
                        height: `${b[1] * 100}%`,
                        background: 'var(--accent)',
                      }}
                    />
                    {q < 0.88 ? (
                      <span
                        className="mono-num"
                        style={{
                          position: 'absolute',
                          left: 0,
                          right: 0,
                          bottom: '6px',
                          textAlign: 'center',
                          fontSize: '13px',
                          fontWeight: 600,
                          color: 'var(--on)',
                        }}
                      >
                        {fmtNum(b[1] * 100, 0)} %
                      </span>
                    ) : null}
                  </div>
                  <span
                    style={{
                      position: 'absolute',
                      left: 0,
                      right: 0,
                      bottom: `${r1}%`,
                      borderTop: '2px dashed var(--ink)',
                    }}
                  />
                </div>
                <div style={{ display: 'flex', gap: '3px', fontSize: '12px', color: 'var(--ink-3)' }}>
                  <span style={{ flex: `${Math.max(q * 100, 1)} 1 0`, overflow: 'hidden' }}>Миграции</span>
                  <span style={{ flex: `${Math.max((1 - q) * 100, 1)} 1 0`, overflow: 'hidden' }}>UI</span>
                </div>
              </div>
            </div>

            <label style={{ display: 'grid', gap: '6px', fontSize: '13.5px' }}>
              <span>
                Доля миграций в позднем периоде:{' '}
                <strong className="mono-num">{migrationShare} %</strong>
              </span>
              <input
                type="range"
                aria-label="Доля миграций в позднем периоде"
                min={0}
                max={100}
                value={migrationShare}
                onChange={(e) => setMigrationShare(Number(e.target.value))}
                style={{ width: '100%', accentColor: 'var(--accent)' }}
              />
            </label>

            <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
              <div className="hx-seg" role="group" aria-label="Как часто проверяют после">
                <button
                  type="button"
                  aria-pressed={ruleImproved}
                  onClick={() => setRuleImproved(true)}
                >
                  Доли как в архиве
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
                className="secondary-small"
                onClick={() => {
                  setMigrationShare(60)
                  setRuleImproved(true)
                }}
              >
                Как в архиве
              </button>
            </div>
          </div>

          <div style={{ display: 'grid', gap: '14px', alignContent: 'start' }}>
            <div
              className="mono-num"
              style={{ fontSize: '30px', fontWeight: 600, letterSpacing: '-0.02em' }}
              data-testid="kitagawa-total"
            >
              {fmtSigned(totalShift)} п.п.
            </div>
            <p aria-live="polite" style={{ margin: 0, fontSize: '15px', lineHeight: 1.48, minHeight: '60px' }}>
              {kitagawaVerdict}
            </p>
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'minmax(110px, 150px) minmax(0, 1fr) 62px',
                gap: '10px 12px',
                alignItems: 'center',
                fontSize: '13.5px',
              }}
            >
              {[
                { label: 'Весь сдвиг', val: totalShift, color: 'var(--ink)' },
                { label: 'Проверяют чаще', val: withinShift, color: 'var(--accent)' },
                { label: 'Сменился состав', val: compShift, color: 'var(--early)' },
              ].map((row) => (
                <div key={row.label} style={{ display: 'contents' }}>
                  <span>{row.label}</span>
                  <span style={{ position: 'relative', height: '24px', background: 'var(--sunk)', borderRadius: '4px' }}>
                    <span
                      style={{
                        position: 'absolute',
                        top: '4px',
                        height: '16px',
                        borderRadius: '2px',
                        background: row.color,
                        ...barStyle(row.val),
                      }}
                    />
                    <span
                      style={{
                        position: 'absolute',
                        left: '30%',
                        top: 0,
                        bottom: 0,
                        borderLeft: '1.5px solid var(--ink-3)',
                      }}
                    />
                  </span>
                  <strong className="mono-num" style={{ textAlign: 'right' }}>
                    {fmtSigned(row.val)}
                  </strong>
                </div>
              ))}
            </div>
            <p className="hx-cap" style={{ margin: 0 }}>
              Обе части всегда складываются во весь сдвиг: изменение внутри групп взвешено средним
              составом, изменение состава — средним поведением.
            </p>
          </div>
        </div>
      </section>

      <section className="hx-fig" aria-label="Консервативные границы пропусков">
        <header>
          <h2>Сколько неизвестного выдержит вывод?</h2>
          <p>
            Доля реплик с откликом до и после середины архива. Переведите часть квадратов в
            «неизвестно» и проверьте, не пересечёт ли граница ноль.
          </p>
        </header>

        <div className="hx-grid-2">
          <div style={{ display: 'grid', gap: '16px', alignContent: 'start' }}>
            <div style={{ display: 'grid', gap: '6px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '13.5px' }}>
                <strong>Раньше</strong>
                <span className="mono-num" style={{ color: 'var(--ink-3)' }}>
                  30 с откликом, {unknownEarly} неизвестно, {12 - unknownEarly} без отклика
                </span>
              </div>
              <div className="hx-units early">
                {Array.from({ length: 30 }, (_, i) => <i key={`ue-ok-${i}`} />)}
                {Array.from({ length: 12 }, (_, i) => (
                  <i key={`ue-r-${i}`} className={i < unknownEarly ? 'u' : 'n'} />
                ))}
              </div>
              <input
                type="range"
                aria-label="Неизвестно раньше"
                min={0}
                max={12}
                value={unknownEarly}
                onChange={(e) => setUnknownEarly(Number(e.target.value))}
                style={{ width: '100%', accentColor: 'var(--accent)' }}
              />
            </div>

            <div style={{ display: 'grid', gap: '6px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '13.5px' }}>
                <strong>Позже</strong>
                <span className="mono-num" style={{ color: 'var(--ink-3)' }}>
                  38 с откликом, {unknownLate} неизвестно, {5 - unknownLate} без отклика
                </span>
              </div>
              <div className="hx-units">
                {Array.from({ length: 38 }, (_, i) => <i key={`ul-ok-${i}`} />)}
                {Array.from({ length: 5 }, (_, i) => (
                  <i key={`ul-r-${i}`} className={i < unknownLate ? 'u' : 'n'} />
                ))}
              </div>
              <input
                type="range"
                aria-label="Неизвестно позже"
                min={0}
                max={5}
                value={unknownLate}
                onChange={(e) => setUnknownLate(Number(e.target.value))}
                style={{ width: '100%', accentColor: 'var(--accent)' }}
              />
            </div>

            <div>
              <button
                type="button"
                className="secondary-small"
                onClick={() => {
                  setUnknownEarly(1)
                  setUnknownLate(2)
                }}
              >
                Как в архиве
              </button>
            </div>
          </div>

          <div style={{ display: 'grid', gap: '14px', alignContent: 'start' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '64px 1fr', gap: '10px 12px', alignItems: 'center', fontSize: '13.5px' }}>
              <span>Раньше</span>
              <div className="hx-rng" style={{ height: '16px' }}>
                <i style={{ left: 0, width: `${scale60to100(lEarly)}%`, background: 'var(--early)' }} />
                <i
                  className="bound"
                  style={{
                    left: `${scale60to100(lEarly)}%`,
                    width: `${Math.max(scale60to100(uEarly) - scale60to100(lEarly), 0.5)}%`,
                  }}
                />
              </div>
              <span>Позже</span>
              <div className="hx-rng" style={{ height: '16px' }}>
                <i style={{ left: 0, width: `${scale60to100(lLate)}%` }} />
                <i
                  className="bound"
                  style={{
                    left: `${scale60to100(lLate)}%`,
                    width: `${Math.max(scale60to100(uLate) - scale60to100(lLate), 0.5)}%`,
                  }}
                />
              </div>
              <span />
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '12px', color: 'var(--ink-3)' }} className="mono-num">
                <span>60 %</span>
                <span>100 %</span>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '140px 1fr', gap: '6px 12px', fontSize: '13.5px' }} className="mono-num">
              <span style={{ color: 'var(--ink-3)' }}>Худший случай</span>
              <span>
                {fmtNum(lLate)} − {fmtNum(uEarly)} ={' '}
                <strong data-testid="missing-low">{fmtSigned(lowBound)} п.п.</strong>
              </span>
              <span style={{ color: 'var(--ink-3)' }}>Лучший случай</span>
              <span>
                {fmtNum(uLate)} − {fmtNum(lEarly)} ={' '}
                <strong data-testid="missing-high">{fmtSigned(highBound)} п.п.</strong>
              </span>
            </div>

            <p
              aria-live="polite"
              data-testid="missing-verdict"
              style={{
                margin: 0,
                fontSize: '15px',
                fontWeight: 600,
                color: boundsCrossZero ? 'var(--con)' : 'var(--accent-2)',
              }}
            >
              {boundsCrossZero
                ? 'Направление неизвестно: нижняя граница дошла до нуля или ниже.'
                : 'Рост сохраняется при любом исходе неизвестных.'}
            </p>

            <p className="hx-cap" style={{ margin: 0 }}>
              Нижняя граница: [L_позже − U_раньше], верхняя: [U_позже − L_раньше]. Это не
              доверительный интервал, а честный разброс из-за пропусков и правого цензурирования.
            </p>

            {onOpenOverview ? (
              <div>
                <button type="button" className="link-inline" onClick={onOpenOverview}>
                  Посмотреть разбор в «Обзоре» →
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </section>
    </div>
  )
}
