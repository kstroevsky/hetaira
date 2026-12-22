import { EpistemicMark, ValiditySteps } from '../ui/EpistemicMarks'

type SignsExplainerProps = {
  onNavigate?: (nav: string) => void
}

const FOUR_MARKS = [
  {
    kind: 'solid' as const,
    title: 'Наблюдалось',
    desc: 'Это видно в тексте архива или зафиксировано явным полем экспорта.',
    swatchStyle: { background: 'var(--accent)' },
  },
  {
    kind: 'hollow' as const,
    title: 'Наблюдалось, что нет',
    desc: 'Мы проверяли — и отклика, совпадения или события действительно не было.',
    swatchStyle: { background: 'var(--hole)', border: '2px solid var(--ink-3)' },
  },
  {
    kind: 'hatched' as const,
    title: 'Неизвестно',
    desc: 'Данных нет: автор удалён, вложение не выгружено или месяц прошёл в тишине.',
    swatchStyle: { background: 'var(--hatch)', border: '1px solid var(--ink-3)' },
  },
  {
    kind: 'dashed' as const,
    title: 'Не подтверждено',
    desc: 'Есть гипотеза, догадка парсера или предварительная связь, но человек её не проверил.',
    swatchStyle: { background: 'var(--hole)', border: '2px dashed var(--ink-3)' },
  },
]

const VOICES = [
  {
    role: 'Программа',
    font: 'Golos Text',
    sample: 'Ответ пришёл за 5 минут',
    style: { fontFamily: 'var(--sans)', fontSize: '20px', fontWeight: 500, lineHeight: 1.35 },
  },
  {
    role: 'Участник',
    font: 'Literata',
    sample: '«Молчание не равно согласию»',
    style: { fontFamily: 'var(--serif)', fontSize: '20px', fontWeight: 400, lineHeight: 1.4 },
  },
  {
    role: 'Машина',
    font: 'IBM Plex Mono',
    sample: 'reasoning-graph@0.4.0',
    style: { fontFamily: 'var(--mono)', fontSize: '16px', fontWeight: 400, lineHeight: 1.45 },
  },
]

const MONTHS = ['Ноябрь', 'Январь', 'Март', 'Апрель', 'Май']

export function SignsExplainer({ onNavigate }: SignsExplainerProps) {
  return (
    <div style={{ display: 'grid', gap: '24px' }}>
      <section className="hx-fig hx-hero" aria-label="Четыре знака полноты данных">
        <header>
          <h2>Четыре знака на всех экранах</h2>
          <p>
            Цвет несёт смысл, а форма и штриховка повторяют его для тех, кто смотрит в чёрно-белом
            режиме или не различает оттенки.
          </p>
        </header>
        <div className="hx-grid-4">
          {FOUR_MARKS.map((item) => (
            <div key={item.title} style={{ display: 'grid', gap: '10px', alignContent: 'start' }}>
              <span
                aria-hidden="true"
                style={{
                  width: '64px',
                  height: '64px',
                  borderRadius: '8px',
                  display: 'block',
                  ...item.swatchStyle,
                }}
              />
              <div>
                <h3 style={{ margin: '0 0 4px', fontSize: '16px', fontWeight: 600 }}>
                  {item.title}
                </h3>
                <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)', lineHeight: 1.45 }}>
                  {item.desc}
                </p>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="hx-fig" aria-label="Последняя позиция не переносится в будущее">
        <header>
          <h2>Последняя позиция не переносится в будущее</h2>
          <p>
            Если участник не высказывался в апреле и мае, Hetaira оставляет заштрихованный пропуск,
            а не додумывает продолжение мартовской позиции.
          </p>
        </header>
        <div style={{ overflowX: 'auto' }}>
          <svg
            viewBox="0 0 920 156"
            role="img"
            aria-label="Сравнение: перенос последней позиции в пустые месяцы и честный пропуск"
            style={{ width: '100%', minWidth: '620px', height: 'auto', display: 'block' }}
          >
            <defs>
              <pattern
                id="hx-signs-hatch"
                width="8"
                height="8"
                patternUnits="userSpaceOnUse"
                patternTransform="rotate(-45)"
              >
                <line x1="0" y1="0" x2="0" y2="8" stroke="var(--line-2)" strokeWidth="3" />
              </pattern>
            </defs>
            {MONTHS.map((month, i) => (
              <text
                key={month}
                x={148 + i * 154 + 70}
                y={18}
                textAnchor="middle"
                fill="var(--ink-2)"
                fontSize="13"
              >
                {month}
              </text>
            ))}

            <text x={0} y={64} fill="var(--con)" fontSize="14" fontWeight="600">
              Так нельзя
            </text>
            {MONTHS.map((month, i) => {
              const x = 148 + i * 154
              const isObserved = i < 3
              const fill = i < 2 ? 'var(--con)' : 'var(--pro)'
              return (
                <g key={`bad-${month}`}>
                  <rect
                    x={x}
                    y={38}
                    width={140}
                    height={40}
                    rx={6}
                    fill={fill}
                    opacity={isObserved ? 1 : 0.35}
                  />
                  {!isObserved ? (
                    <text
                      x={x + 70}
                      y={63}
                      textAnchor="middle"
                      fill="var(--ink)"
                      fontSize="13"
                      fontWeight="600"
                    >
                      додумано
                    </text>
                  ) : null}
                </g>
              )
            })}

            <text x={0} y={128} fill="var(--accent)" fontSize="14" fontWeight="600">
              Так показываем
            </text>
            {MONTHS.map((month, i) => {
              const x = 148 + i * 154
              const isObserved = i < 3
              const fill = i < 2 ? 'var(--con)' : 'var(--pro)'
              return isObserved ? (
                <rect key={`ok-${month}`} x={x} y={102} width={140} height={40} rx={6} fill={fill} />
              ) : (
                <g key={`ok-${month}`}>
                  <rect
                    x={x}
                    y={102}
                    width={140}
                    height={40}
                    rx={6}
                    fill="url(#hx-signs-hatch)"
                    stroke="var(--line-2)"
                  />
                  <rect x={x + 22} y={112} width={96} height={20} rx={3} fill="var(--hole)" />
                  <text
                    x={x + 70}
                    y={126}
                    textAnchor="middle"
                    fill="var(--ink-2)"
                    fontSize="12.5"
                  >
                    не говорил
                  </text>
                </g>
              )
            })}
          </svg>
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 18px', alignItems: 'center' }}>
          <span className="hx-key-item">
            <i className="hx-mk con" aria-hidden="true" /> Возражает
          </span>
          <span className="hx-key-item">
            <i className="hx-mk pro" aria-hidden="true" /> Согласен
          </span>
          <EpistemicMark kind="hatched" showLabel={true} label="Нет наблюдения" />
          {onNavigate ? (
            <button
              type="button"
              className="link-inline"
              style={{ marginLeft: 'auto' }}
              onClick={() => onNavigate('Позиции')}
            >
              Открыть «Позиции» →
            </button>
          ) : null}
        </div>
      </section>

      <section className="hx-fig" aria-label="Три шрифтовых голоса">
        <header>
          <h2>Кто говорит, видно по шрифту</h2>
          <p>Слова людей и комментарии программы никогда не смешиваются в один голос.</p>
        </header>
        <div className="hx-grid-3">
          {VOICES.map((voice) => (
            <div key={voice.role} style={{ display: 'grid', gap: '8px', alignContent: 'end' }}>
              <p style={{ margin: 0, minHeight: '54px', display: 'flex', alignItems: 'flex-end', ...voice.style }}>
                {voice.sample}
              </p>
              <div style={{ borderTop: '1px solid var(--line-2)', paddingTop: '8px', fontSize: '13.5px' }}>
                <strong>{voice.role}</strong>
                <div style={{ color: 'var(--ink-3)', fontSize: '12.5px' }}>{voice.font}</div>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="hx-fig" aria-label="Три ступени проверки">
        <header>
          <h2>Готово, сверено и доказано — три разных слова</h2>
          <p>Большинство автоматических методов сейчас прошли только первый шаг.</p>
        </header>
        <ValiditySteps
          steps={[
            { label: 'Расчёт', detail: 'Программа закончила считать', state: 'done' },
            { label: 'Проверка источника', detail: 'Человек сверил вывод с текстом', state: 'provisional' },
            { label: 'Научная валидность', detail: 'Метод прошёл независимую проверку', state: 'pending' },
          ]}
        />
      </section>

      <section className="hx-fig" aria-label="Словарь терминов">
        <header>
          <h2>Восемь слов, которые встретятся рядом с числами</h2>
          <p>Рисунки упрощены, числа в примерах учебные.</p>
        </header>
        <ul className="hx-gloss-grid">
          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Было закрашено 5 из 10, стало 8 из 10">
              <text x="4" y="20" fill="var(--ink)" fontSize="13" fontWeight="600">50 %</text>
              <text x="124" y="20" fill="var(--ink)" fontSize="13" fontWeight="600">80 %</text>
              {Array.from({ length: 10 }, (_, i) => (
                <rect
                  key={`a-${i}`}
                  x={4 + (i % 5) * 15}
                  y={30 + Math.floor(i / 5) * 15}
                  width={12}
                  height={12}
                  rx={2}
                  fill={i < 5 ? 'var(--early)' : 'var(--hole)'}
                  stroke={i < 5 ? 'none' : 'var(--ink-3)'}
                  strokeWidth={1.3}
                />
              ))}
              <line x1="88" y1="44" x2="108" y2="44" stroke="var(--ink-3)" strokeWidth="1.6" />
              <path d="M112 44l-8-5v10Z" fill="var(--ink-3)" />
              {Array.from({ length: 10 }, (_, i) => (
                <rect
                  key={`b-${i}`}
                  x={124 + (i % 5) * 15}
                  y={30 + Math.floor(i / 5) * 15}
                  width={12}
                  height={12}
                  rx={2}
                  fill={i < 8 ? 'var(--accent)' : 'var(--hole)'}
                  stroke={i < 8 ? 'none' : 'var(--ink-3)'}
                  strokeWidth={1.3}
                />
              ))}
            </svg>
            <div>
              <h3>Процентный пункт</h3>
              <p>Разница двух долей. Было 50 %, стало 80 % — это плюс 30 п.п.</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Семь точек по порядку, средняя выделена">
              <line x1="4" y1="62" x2="216" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="100" y1="24" x2="100" y2="34" stroke="var(--ink-3)" strokeWidth="1.5" />
              <text x="100" y="18" textAnchor="middle" fill="var(--ink-2)" fontSize="12">
                три слева, три справа
              </text>
              {[14, 42, 62, 100, 146, 176, 206].map((x, idx) => (
                <circle
                  key={x}
                  cx={x}
                  cy={46}
                  r={idx === 3 ? 9 : 6}
                  fill={idx === 3 ? 'var(--accent)' : 'var(--early)'}
                />
              ))}
            </svg>
            <div>
              <h3>Медиана</h3>
              <p>Значение ровно посередине. Одна очень долгая пауза её почти не сдвинет.</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Сплошная полоса и её заштрихованное продолжение">
              <defs>
                <pattern
                  id="hx-gloss-hatch"
                  width="6"
                  height="6"
                  patternUnits="userSpaceOnUse"
                  patternTransform="rotate(-45)"
                >
                  <line x1="0" y1="0" x2="0" y2="6" stroke="var(--ink-3)" strokeWidth="2" />
                </pattern>
              </defs>
              <line x1="4" y1="62" x2="216" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <rect x="4" y="34" width="120" height="20" rx="2" fill="var(--accent)" />
              <rect
                x="124"
                y="34"
                width="52"
                height="20"
                rx="2"
                fill="url(#hx-gloss-hatch)"
                stroke="var(--ink-3)"
              />
              <text x="4" y="24" fill="var(--ink-2)" fontSize="12">точно</text>
              <text x="124" y="24" fill="var(--ink-2)" fontSize="12">может быть</text>
            </svg>
            <div>
              <h3>Границы пропусков</h3>
              <p>Худший и лучший случай, если неизвестное однажды выяснится.</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Две точки с коротким и длинным интервалами">
              <line
                x1="110"
                y1="14"
                x2="110"
                y2="72"
                stroke="var(--ink-3)"
                strokeWidth="1.5"
                strokeDasharray="3 4"
              />
              <rect x="70" y="32" width="80" height="4" fill="var(--ink-2)" />
              <circle cx="110" cy="34" r="6.5" fill="var(--ink-2)" />
              <rect x="20" y="58" width="186" height="4" fill="var(--ink-2)" />
              <circle cx="113" cy="60" r="6.5" fill="var(--ink-2)" />
              <text x="4" y="18" fill="var(--ink-2)" fontSize="12">данных много</text>
              <text x="4" y="80" fill="var(--ink-2)" fontSize="12">данных мало</text>
            </svg>
            <div>
              <h3>Интервал 95 %</h3>
              <p>Насколько точна оценка. Чем длиннее полоса, тем меньше уверенности.</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Смена состава групп между периодами">
              <text x="4" y="20" fill="var(--ink-2)" fontSize="12">раньше</text>
              <text x="124" y="20" fill="var(--ink-2)" fontSize="12">позже</text>
              {Array.from({ length: 10 }, (_, j) =>
                j < 8 ? (
                  <rect
                    key={`m1-${j}`}
                    x={4 + (j % 5) * 16}
                    y={32 + Math.floor(j / 5) * 18}
                    width={12}
                    height={12}
                    rx={2}
                    fill="var(--early)"
                  />
                ) : (
                  <circle
                    key={`m1-${j}`}
                    cx={10 + (j % 5) * 16}
                    cy={38 + Math.floor(j / 5) * 18}
                    r={6.2}
                    fill="var(--accent)"
                  />
                ),
              )}
              {Array.from({ length: 10 }, (_, j) =>
                j < 3 ? (
                  <rect
                    key={`m2-${j}`}
                    x={124 + (j % 5) * 16}
                    y={32 + Math.floor(j / 5) * 18}
                    width={12}
                    height={12}
                    rx={2}
                    fill="var(--early)"
                  />
                ) : (
                  <circle
                    key={`m2-${j}`}
                    cx={130 + (j % 5) * 16}
                    cy={38 + Math.floor(j / 5) * 18}
                    r={6.2}
                    fill="var(--accent)"
                  />
                ),
              )}
            </svg>
            <div>
              <h3>Состав</h3>
              <p>Меняется состав задач или авторов — меняется и среднее, даже если поведение прежнее.</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Равные столбцы против одного высокого">
              {[26, 26, 26, 26, 26].map((h, i) => (
                <rect key={`g1-${i}`} x={4 + i * 17} y={62 - h} width={12} height={h} fill="var(--early)" />
              ))}
              {[4, 5, 6, 8, 48].map((h, i) => (
                <rect
                  key={`g2-${i}`}
                  x={124 + i * 17}
                  y={62 - h}
                  width={12}
                  height={h}
                  fill={i === 4 ? 'var(--accent)' : 'var(--early)'}
                />
              ))}
              <line x1="4" y1="62" x2="88" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="124" y1="62" x2="208" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <text x="4" y="80" fill="var(--ink-2)" fontSize="12">около 0</text>
              <text x="124" y="80" fill="var(--ink-2)" fontSize="12">ближе к 1</text>
            </svg>
            <div>
              <h3>Коэффициент Джини</h3>
              <p>0 — все пишут поровну, ближе к 1 — пишет в основном кто-то один.</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Две группы, соединённые через одного участника">
              <line x1="24" y1="24" x2="20" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="24" y1="24" x2="58" y2="44" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="20" y1="62" x2="58" y2="44" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="58" y1="44" x2="110" y2="44" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="110" y1="44" x2="162" y2="44" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="162" y1="44" x2="200" y2="22" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="162" y1="44" x2="202" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <line x1="200" y1="22" x2="202" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              {[
                [24, 24],
                [20, 62],
                [58, 44],
                [162, 44],
                [200, 22],
                [202, 62],
              ].map(([cx, cy]) => (
                <circle key={`${cx}-${cy}`} cx={cx} cy={cy} r="7" fill="var(--early)" />
              ))}
              <circle cx="110" cy="44" r="10" fill="var(--accent)" />
            </svg>
            <div>
              <h3>Посредничество</h3>
              <p>Через этого участника идёт путь между другими. Это место в сети, а не «власть».</p>
            </div>
          </li>

          <li>
            <svg viewBox="0 0 220 84" role="img" aria-label="Распределение случайных значений и отметка архива">
              {[8, 14, 22, 30, 34, 30, 22, 14, 8].map((h, i) => (
                <rect key={i} x={20 + i * 16} y={62 - h} width={13} height={h} fill="var(--mute)" />
              ))}
              <line x1="4" y1="62" x2="216" y2="62" stroke="var(--ink-3)" strokeWidth="1.5" />
              <path d="M196 58l-6-11h12Z" fill="var(--accent)" />
              <line x1="196" y1="22" x2="196" y2="46" stroke="var(--ink-3)" strokeWidth="1.5" />
              <text x="214" y="16" textAnchor="end" fill="var(--ink)" fontSize="12" fontWeight="600">
                наш архив
              </text>
              <text x="20" y="80" fill="var(--ink-2)" fontSize="12">если выбирать наугад</text>
            </svg>
            <div>
              <h3>Сравнение со случайным</h3>
              <p>Что вышло бы при случайной перестановке адресатов. Далеко от горки — вряд ли совпадение.</p>
            </div>
          </li>
        </ul>
      </section>
    </div>
  )
}
