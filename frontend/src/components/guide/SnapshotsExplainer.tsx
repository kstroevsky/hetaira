import { DotCiForestChart } from '../charts/D3ScientificCharts'
import { ExampleRibbon, Figure, Key } from './parts'
import { ScrollArea } from '../ui/ScrollArea'

const CHANGES = [
  ['импортируете продолжение', 'Новый снимок', 'Не меняется', 'Нужны для нового снимка'],
  ['правите авторство', 'Не меняются', 'Не меняется', 'Помечены устаревшими'],
  ['связываете аккаунты', 'Не меняются', 'Не меняется', 'Помечены устаревшими'],
  ['оспариваете вывод', 'Не меняются', 'Остаётся своя версия', 'Не меняются'],
]

export function SnapshotsExplainer() {
  return (
    <>
      <Figure
        title="Новый импорт ложится рядом, а не поверх"
        caption="Снимок определяется отпечатком всего содержимого. Изменится хоть одна реплика — отпечаток станет другим."
      >
        <ScrollArea className="gd-scroll" label="Как новый импорт ложится рядом">
          <svg
            className="gd-svg wide"
            viewBox="0 0 1080 218"
            role="img"
            aria-label="Снимок S1 с 76 репликами и снимок S2 с 89 репликами; исследование закреплено за S1"
          >
            <text x="0" y="34" className="b">Снимок S1</text>
            <text x="0" y="54" className="mono">5ce81561</text>
            <rect x="150" y="8" width="560" height="60" rx="8" className="past" />
            <text x="166" y="43" className="b">76 реплик, 4 разговора</text>
            <path d="M430 72V138" className="arrow" />
            <path d="M430 144l-6-11h12Z" className="head" />
            <text x="444" y="104">Новый импорт создаёт второй снимок,</text>
            <text x="444" y="123">первый никто не трогает</text>
            <text x="0" y="174" className="b">Снимок S2</text>
            <text x="0" y="194" className="mono">f737fec1</text>
            <rect x="150" y="148" width="560" height="60" rx="8" className="now" />
            <text x="166" y="183" className="b">76 прежних реплик, две в новой ревизии</text>
            <rect x="716" y="148" width="150" height="60" rx="8" className="new" />
            <text x="791" y="183" textAnchor="middle" className="b on">+13 майских</text>
            <path d="M710 38H892" className="arrow past-line" />
            <circle cx="710" cy="38" r="5" className="past-dot" />
            <text x="902" y="32" className="b">Исследование</text>
            <text x="902" y="52">закреплено здесь</text>
            <path d="M866 178H892" className="arrow now-line" />
            <text x="902" y="172" className="b">Обзор и портреты</text>
            <text x="902" y="192">читают текущий</text>
          </svg>
        </ScrollArea>
      </Figure>

      <Figure
        title="Что добавилось после закреплённого снимка"
        lead="Старый снимок не переписан: новый лежит рядом."
      >
        <div>
          <div className="st-snap">
            <b>5ce81561</b>
            <span className="vw-chip past">закреплён</span>
            <span>76 реплик</span>
          </div>
          <ExampleRibbon
            label="Закреплённый снимок: 76 реплик в четырёх разговорах, майского разговора ещё нет"
            bar={(_reply, talk) => (talk === 5 ? 'absent' : '')}
            note={(talk, size) => (talk === 5 ? 'ещё не было' : `${size} реплик`)}
          />
        </div>
        <div>
          <div className="st-snap">
            <b>f737fec1</b>
            <span className="vw-chip acc">текущий</span>
            <span>89 реплик</span>
          </div>
          <ExampleRibbon
            label="Текущий снимок: 89 реплик, 13 добавлены в мае, у № 5 и № 30 новая ревизия"
            bar={(reply, talk) =>
              talk === 5 ? 'added' : reply === 5 || reply === 30 ? 'edited' : ''
            }
          />
        </div>
        <Key
          items={[
            ['', 'Добавлено: 13'],
            ['ink', 'Новая ревизия: № 5 и № 30'],
            ['unknown', 'Автор неизвестен'],
            ['provisional', 'Ещё не было'],
          ]}
        />
      </Figure>

      <Figure
        title="Вывод держится, но числа сдвинулись"
        lead="Доля реплик с откликом: насколько она выросла от первой половины архива ко второй."
        caption="Половины архива в двух снимках разные, поэтому это не «падение эффекта», а другой вопрос к другим данным. Полоса — границы из-за неизвестных откликов."
      >
        <DotCiForestChart
          ariaLabel="Сдвиг доли откликов в двух снимках, процентные пункты"
          minValue={-4}
          maxValue={34}
          rows={[
            {
              id: 's1',
              label: 'Снимок S1',
              sublabel: '67 → 89 %, по 36 реплик',
              value: 22.2,
              low: 19.4,
              high: 27.8,
              valueText: '+22,2 п.п.',
              tone: 'muted',
            },
            {
              id: 's2',
              label: 'Снимок S2',
              sublabel: '71 → 88 %, 42 и 43 реплики',
              value: 16.9,
              low: 14.6,
              high: 21.6,
              valueText: '+16,9 п.п.',
              tone: 'accent',
            },
          ]}
        />
      </Figure>

      <section className="ov-sec vw-rule" aria-labelledby="guide-changes">
        <h2 id="guide-changes">Что меняется, а что нет</h2>
        <ScrollArea className="gd-scroll" label="Что меняется, а что нет">
          <table className="gd-table">
            <thead>
              <tr>
                <th>Когда вы…</th>
                <th>Реплики</th>
                <th>Закреплённое исследование</th>
                <th>Расчёты</th>
              </tr>
            </thead>
            <tbody>
              {CHANGES.map(([action, ...cells]) => (
                <tr key={action}>
                  <th scope="row">{action}</th>
                  {cells.map((cell, index) => (
                    <td key={index}>{cell}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollArea>
      </section>
    </>
  )
}
