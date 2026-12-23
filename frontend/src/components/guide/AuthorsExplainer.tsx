import { Link2, Unlink, X } from 'lucide-react'
import type { ReactNode } from 'react'

import { ExampleRibbon, Figure, GoTo, Units } from './parts'

const NEVER = [
  'Не склеивает аккаунты по похожему имени.',
  'Не определяет автора удалённого аккаунта по стилю.',
  'Не прячет реплики без автора: на них можно сослаться.',
  'Не пересчитывает результаты молча.',
]

function Accounts({ title, text, link }: { title: string; text: string; link: ReactNode }) {
  const account = (initials: string, count: number, word: string) => (
    <div>
      <span className="vw-av" aria-hidden="true">
        {initials}
      </span>
      <Units full={count} />
      <small>
        {count} {word}
      </small>
    </div>
  )
  return (
    <li>
      <div className="gd-pair">
        {account('АК', 10, 'реплик')}
        <span>{link}</span>
        {account('АТ', 4, 'реплики')}
      </div>
      <h3>{title}</h3>
      <p>{text}</p>
    </li>
  )
}

export function AuthorsExplainer({ onNavigate }: { onNavigate: (nav: string) => void }) {
  return (
    <>
      <Figure
        title="Четыре реплики без автора остаются в тексте и выходят из подсчётов"
        aside={<GoTo onClick={() => onNavigate('Обзор')}>Разобрать в «Обзоре»</GoTo>}
        caption="Telegram стёр имена удалённых аккаунтов. Hetaira не угадывает их по стилю письма."
      >
        <ExampleRibbon
          label="Лента из 89 реплик, четыре реплики без автора заштрихованы"
          bar={() => ''}
        />
        <div className="gd-split">
          <div>
            <p>
              <strong className="gd-big">85</strong> реплик с установленным автором
            </p>
            <p>Входят в отклик, пары, портреты и динамику.</p>
          </div>
          <div className="unknown">
            <p>
              <strong className="gd-big">4</strong> без автора
            </p>
            <p>Читаются в переписке и поиске. Никому не приписаны.</p>
          </div>
        </div>
      </Figure>

      <Figure
        title="Связь аккаунтов — это записка, а не склейка"
        lead="Число реплик под каждым аккаунтом одинаково на всех трёх шагах."
        caption="Каждый шаг помечает расчёты устаревшими. Пересчёт запускаете вы."
      >
        <ol className="gd-three gd-links">
          <Accounts
            title="Два аккаунта"
            text="В одной из реплик участник пишет: «Пишу с телефона»."
            link={<small>нет связи</small>}
          />
          <Accounts
            title="Связь записана"
            text="Нужны основание и уверенность: предположение или подтверждение."
            link={
              <>
                <Link2 aria-hidden="true" size={18} />
                <i />
              </>
            }
          />
          <Accounts
            title="Связь снята"
            text="Причина остаётся в журнале навсегда."
            link={
              <>
                <Unlink aria-hidden="true" size={18} />
                <i className="off" />
              </>
            }
          />
        </ol>
      </Figure>

      <div className="gd-two wide">
        <section className="ov-sec" aria-labelledby="guide-revoked">
          <header>
            <h2 id="guide-revoked">Гипотезу проверили и отвергли</h2>
            <p>Дмитрий О. и Никита В. казались одним человеком.</p>
          </header>
          <ol className="gd-chain">
            <li className="open">
              <span aria-hidden="true">
                <Link2 size={14} />
              </span>
              <div>
                <b>Предположение</b>
                <p>Один человек с двух аккаунтов?</p>
              </div>
            </li>
            <li>
              <span aria-hidden="true">
                <Unlink size={14} />
              </span>
              <div>
                <b>Опровергнуто</b>
                <p>Участники ведут параллельный диалог и ссылаются друг на друга.</p>
              </div>
            </li>
          </ol>
          <div>
            <GoTo onClick={() => onNavigate('Участники')}>Журнал связей — в «Участниках»</GoTo>
          </div>
        </section>
        <section className="ov-sec" aria-labelledby="guide-never">
          <h2 id="guide-never">Чего программа не делает</h2>
          <ul className="gd-never">
            {NEVER.map((rule) => (
              <li key={rule}>
                <X aria-hidden="true" size={15} />
                {rule}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </>
  )
}
