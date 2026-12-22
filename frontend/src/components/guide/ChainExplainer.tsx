import { useMemo, useState } from 'react'

const SAMPLE_REPLY = 'Проверили релиз 🚀 и закрепили точный адрес цитаты в снимке.'
const EMOJI_CP_INDEX = 16

export function ChainExplainer() {
  const codepoints = useMemo(() => Array.from(SAMPLE_REPLY), [])
  const [cpIndex, setCpIndex] = useState(EMOJI_CP_INDEX)

  const pre = codepoints.slice(0, cpIndex).join('')
  const currentChar = codepoints[cpIndex] === ' ' ? '\u00a0' : codepoints[cpIndex] ?? ''
  const post = codepoints.slice(cpIndex + 1).join('')
  const utf16Start = pre.length
  const unitWidth = (codepoints[cpIndex] ?? '').length
  const utf16End = utf16Start + unitWidth

  const note =
    cpIndex < EMOJI_CP_INDEX
      ? 'До эмодзи оба счёта совпадают: один видимый знак равен одной единице UTF-16.'
      : cpIndex === EMOJI_CP_INDEX
        ? 'Эмодзи 🚀 выглядит как один знак, но в UTF-16 занимает сразу две единицы.'
        : 'После эмодзи счёт «на глаз» отстаёт на единицу. Подсветка без пересчёта промахнулась бы.'

  return (
    <div style={{ display: 'grid', gap: '24px' }}>
      <section className="hx-fig" aria-label="Четыре слоя доказательства L3 → L0">
        <header>
          <h2>Четыре слоя от вывода к тексту</h2>
          <p>
            Чем глубже слой, тем меньше в нём нашего мнения. Вывод (L3) нельзя сохранить без
            ссылки на неизменяемую ревизию реплики (L0).
          </p>
        </header>

        <ol className="hx-core-stack" aria-label="Слои L3, L2, L1, L0">
          <li className="hx-core-row l3">
            <div className="hx-core-meta">
              <span className="hx-chip acc">L3</span>
              <strong>Интерпретация</strong>
              <span>Пишет человек</span>
            </div>
            <div className="hx-core-body">
              <p style={{ margin: '0 0 6px', fontSize: '17px', fontWeight: 500 }}>
                Рост доли проверенных решений относится к миграциям; по UI уровень остался прежним.
              </p>
              <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)' }}>
                Хранит область применимости, альтернативные объяснения, оспаривания и историю версий.
              </p>
            </div>
          </li>

          <li className="hx-core-row l2">
            <div className="hx-core-meta">
              <span className="hx-chip">L2</span>
              <strong>Измерение</strong>
              <span>Считает программа</span>
            </div>
            <div className="hx-core-body">
              <div className="hx-grid-2">
                <div>
                  <strong className="mono-num" style={{ color: 'var(--accent-2)', fontSize: '18px' }}>
                    50 → 83 %
                  </strong>{' '}
                  <span>миграции</span>
                  <div className="hx-units" style={{ marginTop: '6px' }}>
                    {Array.from({ length: 10 }, (_, i) => (
                      <i key={`m-ok-${i}`} />
                    ))}
                    {Array.from({ length: 2 }, (_, i) => (
                      <i key={`m-no-${i}`} className="n" />
                    ))}
                  </div>
                </div>
                <div>
                  <strong className="mono-num" style={{ color: 'var(--accent-2)', fontSize: '18px' }}>
                    67 → 75 %
                  </strong>{' '}
                  <span>интерфейс (UI)</span>
                  <div className="hx-units" style={{ marginTop: '6px' }}>
                    {Array.from({ length: 6 }, (_, i) => (
                      <i key={`u-ok-${i}`} />
                    ))}
                    {Array.from({ length: 2 }, (_, i) => (
                      <i key={`u-no-${i}`} className="n" />
                    ))}
                  </div>
                </div>
              </div>
              <p style={{ margin: '8px 0 0', fontSize: '13.5px', color: 'var(--ink-2)' }}>
                Слова участника и автоматический подсчёт всегда хранятся отдельно — текст реплики не
                исправляется под метрику.
              </p>
            </div>
          </li>

          <li className="hx-core-row l1">
            <div className="hx-core-meta">
              <span className="hx-chip">L1</span>
              <strong>Наблюдение</strong>
              <span>Размечает программа</span>
            </div>
            <div className="hx-core-body">
              <div className="hx-grid-2">
                <div style={{ borderTop: '3px solid var(--accent)', paddingTop: '8px' }}>
                  <strong>Пропозиция 1</strong> <span className="hx-chip">Миграции</span>
                  <p style={{ margin: '4px 0 0', fontSize: '13.5px', color: 'var(--ink-2)' }}>
                    Утверждение о росте доли проверок, точный диапазон знаков в тексте.
                  </p>
                </div>
                <div style={{ borderTop: '3px solid var(--ink-3)', paddingTop: '8px' }}>
                  <strong>Пропозиция 2</strong> <span className="hx-chip">UI</span>
                  <p style={{ margin: '4px 0 0', fontSize: '13.5px', color: 'var(--ink-2)' }}>
                    Утверждение о стабильном уровне, привязанное к своему фрагменту.
                  </p>
                </div>
              </div>
            </div>
          </li>

          <li className="hx-core-row l0">
            <div className="hx-core-meta">
              <span className="hx-chip" style={{ background: 'rgba(255,255,255,0.16)', color: '#fff', borderColor: 'transparent' }}>
                L0
              </span>
              <strong>Источник</strong>
              <span>Сказал участник</span>
            </div>
            <div className="hx-core-body">
              <p style={{ margin: '0 0 8px', fontFamily: 'var(--serif)', fontSize: '17px', lineHeight: 1.55 }}>
                «По миграциям доля проверенных решений выросла с 50% до 85%, а по UI осталась около
                70%.»
              </p>
              <p style={{ margin: 0, fontSize: '13px', opacity: 0.85 }}>
                Ревизия неизменяема (append-only) и сохраняет точный NFC-текст, включая русскую «ё».
                Если реплику отредактируют, появится новая ревизия, а прежняя останется под выводом.
              </p>
            </div>
          </li>
        </ol>
      </section>

      <section className="hx-fig" aria-label="Интерактивный пример адресации UTF-16">
        <header>
          <h2>Почему адрес фрагмента считают с пересчётом UTF-16</h2>
          <p>
            Подвигайте ползунок по реплике и посмотрите, как расходятся номер видимого знака и
            позиция в единицах UTF-16 после эмодзи.
          </p>
        </header>

        <p
          style={{
            margin: 0,
            padding: '16px 18px',
            borderRadius: '8px',
            background: 'var(--sunk)',
            fontFamily: 'var(--serif)',
            fontSize: '18px',
            lineHeight: 1.55,
          }}
        >
          {pre}
          <mark
            style={{
              background: 'var(--accent)',
              color: 'var(--on)',
              borderRadius: '3px',
              padding: '2px 2px',
            }}
          >
            {currentChar}
          </mark>
          {post}
        </p>

        <label style={{ display: 'grid', gap: '6px', fontSize: '13.5px', fontWeight: 500 }}>
          <span>Место в реплике (codepoint {cpIndex})</span>
          <input
            type="range"
            aria-label="Место в реплике"
            min={0}
            max={codepoints.length - 1}
            value={cpIndex}
            onChange={(event) => setCpIndex(Number(event.target.value))}
            style={{ width: '100%', accentColor: 'var(--accent)' }}
          />
        </label>

        <div className="hx-grid-3">
          <div>
            <div style={{ fontSize: '12.5px', color: 'var(--ink-3)' }}>На глаз, знак по счёту</div>
            <strong className="mono-num" style={{ fontSize: '26px' }} data-testid="utf16-eye">
              {cpIndex + 1}
            </strong>
          </div>
          <div>
            <div style={{ fontSize: '12.5px', color: 'var(--ink-3)' }}>Адрес в UTF-16</div>
            <strong
              className="mono-num"
              style={{ fontSize: '26px', color: 'var(--accent)' }}
              data-testid="utf16-range"
            >
              {utf16Start}–{utf16End}
            </strong>
          </div>
          <div>
            <div style={{ fontSize: '12.5px', color: 'var(--ink-3)' }}>Знак занимает</div>
            <strong className="mono-num" style={{ fontSize: '26px' }}>
              {unitWidth === 2 ? '2 единицы' : '1 единица'}
            </strong>
          </div>
        </div>

        <p aria-live="polite" style={{ margin: 0, fontSize: '14.5px', color: 'var(--ink-2)' }}>
          {note}
        </p>

        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="secondary-small"
            onClick={() => setCpIndex(EMOJI_CP_INDEX)}
          >
            К эмодзи
          </button>
          <button
            type="button"
            className="secondary-small"
            onClick={() => setCpIndex(Math.min(EMOJI_CP_INDEX + 8, codepoints.length - 1))}
          >
            После эмодзи
          </button>
        </div>
      </section>
    </div>
  )
}
