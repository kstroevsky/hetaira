import { useState } from 'react'

import { Figure, Units } from './parts'

const SAMPLE_REPLY = 'Проверили релиз 🚀 и закрепили точный адрес цитаты в снимке.'
const EMOJI_CP_INDEX = 16
const codepoints = Array.from(SAMPLE_REPLY)

const SOURCE =
  'Если разбить по типам задач, то по миграциям доля проверенных решений выросла с 50% до 85%, а по UI осталась около 70%.'
const FIRST = 'по миграциям доля проверенных решений выросла с 50% до 85%'
const SECOND = 'по UI осталась около 70%'

function span(part: string): string {
  const from = SOURCE.indexOf(part)
  return `${from}–${from + part.length}`
}

export function ChainExplainer() {
  const [cpIndex, setCpIndex] = useState(EMOJI_CP_INDEX)

  const pre = codepoints.slice(0, cpIndex).join('')
  const currentChar = codepoints[cpIndex] === ' ' ? '\u00a0' : codepoints[cpIndex] ?? ''
  const post = codepoints.slice(cpIndex + 1).join('')
  const utf16Start = pre.length
  const unitWidth = (codepoints[cpIndex] ?? '').length
  const utf16End = utf16Start + unitWidth

  const note =
    cpIndex < EMOJI_CP_INDEX
      ? 'До эмодзи оба счёта совпадают.'
      : cpIndex === EMOJI_CP_INDEX
        ? 'Эмодзи выглядит как один знак, но занимает два места.'
        : 'После эмодзи счёт «по знакам» отстаёт на единицу. Подсветка по нему промахнулась бы.'

  return (
    <>
      <div className="gd-core-wrap">
        <ol className="gd-core" aria-label="Четыре слоя доказательства: сверху вывод, снизу исходный текст">
          <li className="l3">
            <div>
              <span className="gd-lv l3">L3</span>
              <b>Интерпретация</b>
              <small>Пишет человек</small>
            </div>
            <div>
              <p className="gd-claim">
                Нормы доказательности устойчиво повысили долю проверенных решений по миграциям
                (с&nbsp;50&nbsp;% до ~83&nbsp;%), тогда как в UI-задачах эффект остаётся умеренным.
              </p>
              <p>Рядом хранятся область применения, другое объяснение, оспаривание и прежние версии.</p>
            </div>
          </li>
          <li className="l2">
            <div>
              <span className="gd-lv l2">L2</span>
              <b>Измерение</b>
              <small>Считает программа</small>
            </div>
            <div>
              <div className="gd-two">
                <div className="gd-shift">
                  <span>
                    <strong>50 → 83 %</strong> миграции
                  </span>
                  <Units tone="early" full={4} empty={4} />
                  <Units full={10} empty={2} />
                </div>
                <div className="gd-shift">
                  <span>
                    <strong>67 → 75 %</strong> UI
                  </span>
                  <Units tone="early" full={4} empty={2} />
                  <Units full={6} empty={2} />
                </div>
              </div>
              <p>
                Участник пишет «до 85%» и «около 70%», подсчёт решений даёт 83 и 75. Реплику не
                исправляем: слова и измерение хранятся отдельно.
              </p>
            </div>
          </li>
          <li className="l1">
            <div>
              <span className="gd-lv">L1</span>
              <b>Наблюдение</b>
              <small>Размечает программа</small>
            </div>
            <div className="gd-two">
              <div className="gd-prop first">
                <b>Пропозиция 1</b> <span className="vw-chip">Миграции</span>
                <p>
                  Доля выросла. Утверждение, знаки <code>{span(FIRST)}</code>
                </p>
              </div>
              <div className="gd-prop">
                <b>Пропозиция 2</b> <span className="vw-chip">UI</span>
                <p>
                  Доля не изменилась. Утверждение, знаки <code>{span(SECOND)}</code>
                </p>
              </div>
            </div>
          </li>
          <li className="l0">
            <div>
              <span className="gd-lv">L0</span>
              <b>Источник</b>
              <small>Сказал участник</small>
            </div>
            <div>
              <p className="gd-source">
                {SOURCE.slice(0, SOURCE.indexOf(FIRST))}
                <u className="first">{FIRST}</u>
                {SOURCE.slice(SOURCE.indexOf(FIRST) + FIRST.length, SOURCE.indexOf(SECOND))}
                <u>{SECOND}</u>.
              </p>
              <p>
                Ревизия неизменяема. Если реплику отредактируют, появится новая, а эта останется под
                выводом.
              </p>
            </div>
          </li>
        </ol>
        <p className="gd-cap">
          Чем глубже слой, тем меньше в нём нашего мнения. Вывод без пути до L0 сохранить нельзя.
        </p>
      </div>

      <Figure
        title="Почему адрес фрагмента считают не в знаках"
        lead="Ведите ползунок по реплике и следите за двумя счётчиками."
        caption="Браузер считает текст в единицах UTF-16, поэтому и адреса доказательств хранятся в них. Нумерация начинается с нуля."
      >
        <p className="gd-sample">
          {pre}
          <mark>{currentChar}</mark>
          {post}
        </p>
        <label className="gd-range">
          Место в реплике
          <input
            type="range"
            min={0}
            max={codepoints.length - 1}
            value={cpIndex}
            onChange={(event) => setCpIndex(Number(event.target.value))}
          />
        </label>
        <dl className="gd-counts">
          <div>
            <dt>На глаз, знак по счёту</dt>
            <dd data-testid="utf16-eye">{cpIndex + 1}</dd>
          </div>
          <div>
            <dt>Адрес в UTF-16</dt>
            <dd className="accent" data-testid="utf16-range">
              {utf16Start}–{utf16End}
            </dd>
          </div>
          <div>
            <dt>Знак занимает</dt>
            <dd>{unitWidth === 2 ? '2 единицы' : '1 единица'}</dd>
          </div>
        </dl>
        <p aria-live="polite">{note}</p>
        <div className="vw-acts">
          <button type="button" className="vw-btn sm" onClick={() => setCpIndex(EMOJI_CP_INDEX)}>
            К эмодзи
          </button>
          <button
            type="button"
            className="vw-btn sm"
            onClick={() => setCpIndex(Math.min(EMOJI_CP_INDEX + 8, codepoints.length - 1))}
          >
            После эмодзи
          </button>
        </div>
      </Figure>
    </>
  )
}
