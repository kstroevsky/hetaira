import { Link2, Unlink, X } from 'lucide-react'

export function SnapshotsExplainer() {
  return (
    <div style={{ display: 'grid', gap: '24px' }}>
      <section className="hx-fig" aria-label="Новый импорт создаёт второй снимок">
        <header>
          <h2>Новый импорт ложится рядом, а не поверх</h2>
          <p>
            Архив может расти и пополняться, но сохранённое исследование закрепляется за конкретным
            снимком и остаётся воспроизводимым в день проверки.
          </p>
        </header>
        <div style={{ overflowX: 'auto' }}>
          <svg
            viewBox="0 0 980 206"
            role="img"
            aria-label="Снимок S1 с 76 репликами и снимок S2 с 89 репликами; исследование закреплено за S1"
            style={{ width: '100%', minWidth: '680px', height: 'auto', display: 'block' }}
          >
            <text x="0" y="34" fill="var(--ink)" fontSize="15" fontWeight="600">Снимок S1</text>
            <text x="0" y="54" fill="var(--ink-3)" fontSize="12.5" fontFamily="var(--mono)">5ce81561</text>
            <rect x="132" y="10" width="490" height="56" rx="8" fill="var(--past-w)" stroke="var(--past)" strokeWidth="1.5" />
            <text x="150" y="43" fill="var(--ink)" fontSize="14.5" fontWeight="600">76 реплик, 4 сессии</text>

            <path d="M380 70 V126" stroke="var(--ink-3)" strokeWidth="2" />
            <path d="M380 132 l-6-10 h12 Z" fill="var(--ink-3)" />
            <text x="396" y="96" fill="var(--ink-2)" fontSize="13.5">Новый импорт создаёт новый снимок,</text>
            <text x="396" y="114" fill="var(--ink-2)" fontSize="13.5">прежний никто не перезаписывает</text>

            <text x="0" y="162" fill="var(--ink)" fontSize="15" fontWeight="600">Снимок S2</text>
            <text x="0" y="182" fill="var(--ink-3)" fontSize="12.5" fontFamily="var(--mono)">f737fec1</text>
            <rect x="132" y="138" width="490" height="56" rx="8" fill="var(--wash)" stroke="var(--accent)" strokeWidth="1.5" />
            <text x="150" y="171" fill="var(--ink)" fontSize="14.5" fontWeight="600">
              76 прежних реплик (изменения — новой ревизией)
            </text>
            <rect x="628" y="138" width="144" height="56" rx="8" fill="var(--accent)" />
            <text x="700" y="171" textAnchor="middle" fill="var(--on)" fontSize="14" fontWeight="600">
              +13 новых
            </text>

            <path d="M622 38 H796" stroke="var(--past)" strokeWidth="2" />
            <circle cx="622" cy="38" r="5" fill="var(--past)" />
            <text x="806" y="34" fill="var(--ink)" fontSize="14" fontWeight="600">Исследование</text>
            <text x="806" y="52" fill="var(--ink-2)" fontSize="13">закреплено здесь</text>

            <path d="M772 166 H796" stroke="var(--accent)" strokeWidth="2" />
            <text x="806" y="162" fill="var(--ink)" fontSize="14" fontWeight="600">Обзор и портреты</text>
            <text x="806" y="180" fill="var(--ink-2)" fontSize="13">читают текущий</text>
          </svg>
        </div>
        <p className="hx-cap" style={{ margin: 0 }}>
          Снимок определяется отпечатком manifest всего содержимого. Изменится хоть одна реплика —
          отпечаток станет другим, а тихий переход вперёд к новому снимку запрещён.
        </p>
      </section>

      <section className="hx-fig" aria-label="Что меняется при действиях оператора">
        <header>
          <h2>Что меняется, а что остаётся прежним</h2>
        </header>
        <div style={{ overflowX: 'auto' }}>
          <table className="hx-clean-table">
            <thead>
              <tr>
                <th>Когда вы…</th>
                <th>Реплики</th>
                <th>Закреплённое исследование</th>
                <th>Расчёты</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>импортируете продолжение</td>
                <td>Новый снимок</td>
                <td>Не меняется</td>
                <td>Строятся для нового снимка</td>
              </tr>
              <tr>
                <td>правите авторство</td>
                <td>Не меняются</td>
                <td>Не меняется</td>
                <td>Помечены устаревшими</td>
              </tr>
              <tr>
                <td>связываете аккаунты</td>
                <td>Не меняются</td>
                <td>Не меняется</td>
                <td>Помечены устаревшими</td>
              </tr>
              <tr>
                <td>оспариваете вывод</td>
                <td>Не меняются</td>
                <td>Добавляется новая версия</td>
                <td>Не меняются</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}

export function AuthorsExplainer() {
  return (
    <div style={{ display: 'grid', gap: '24px' }}>
      <section className="hx-fig" aria-label="Реплики без автора">
        <header>
          <h2>Реплики без автора остаются в тексте и выходят из рейтингов</h2>
          <p>
            Когда мессенджер стирает имя удалённого аккаунта, Hetaira оставляет его реплики
            читаемыми в контексте и поиске, но исключает их из личных метрик и парных графов.
          </p>
        </header>
        <div className="hx-grid-2">
          <div style={{ borderTop: '4px solid var(--accent)', paddingTop: '12px' }}>
            <strong style={{ fontSize: '18px' }}>Установленный автор</strong>
            <p style={{ margin: '6px 0 0', fontSize: '14px', color: 'var(--ink-2)' }}>
              Входит в долю отклика, портреты, пары отношений и расчёт динамики по периодам.
            </p>
          </div>
          <div
            style={{
              borderTop: '4px solid var(--ink-3)',
              background: 'var(--hatch-soft)',
              padding: '12px 14px',
              borderRadius: '0 0 8px 8px',
            }}
          >
            <strong style={{ fontSize: '18px' }}>Без автора (Deleted Account)</strong>
            <p style={{ margin: '6px 0 0', fontSize: '14px', color: 'var(--ink-2)' }}>
              Читается в ленте и поиске, доступно для цитирования. Никому автоматически не
              приписывается.
            </p>
          </div>
        </div>
      </section>

      <section className="hx-fig" aria-label="Связь аккаунтов обратима">
        <header>
          <h2>Связь аккаунтов — это записка в журнале, а не склейка</h2>
          <p>
            Число реплик под исходным аккаунтом не переписывается. Любую гипотезу объединения
            можно подтвердить или снять с сохранением причины.
          </p>
        </header>
        <ol className="hx-grid-3" style={{ listStyle: 'none', margin: 0, padding: 0 }}>
          <li style={{ border: '1px solid var(--line)', borderRadius: '10px', padding: '16px', display: 'grid', gap: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--ink-3)' }}>
              <span className="hx-chip">1. Два аккаунта</span>
            </div>
            <strong>Раздельно по умолчанию</strong>
            <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Пока нет основания из текста, аккаунты считаются независимыми.
            </p>
          </li>
          <li style={{ border: '1px solid var(--accent)', borderRadius: '10px', padding: '16px', display: 'grid', gap: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--accent)' }}>
              <Link2 aria-hidden="true" size={16} />
              <span className="hx-chip acc">2. Связь записана</span>
            </div>
            <strong>С основанием и статусом</strong>
            <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Фиксируется уровень уверенности: предположение или подтверждение со ссылкой на реплику.
            </p>
          </li>
          <li style={{ border: '1px dashed var(--line-2)', borderRadius: '10px', padding: '16px', display: 'grid', gap: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--ink-3)' }}>
              <Unlink aria-hidden="true" size={16} />
              <span className="hx-chip">3. Связь снята</span>
            </div>
            <strong>Причина остаётся в журнале</strong>
            <p style={{ margin: 0, fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Снятая гипотеза не исчезает бесследно: будущий читатель видит, почему её отвергли.
            </p>
          </li>
        </ol>
      </section>

      <section className="hx-fig" aria-label="Чего программа не делает">
        <header>
          <h2>Чего программа никогда не делает</h2>
        </header>
        <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: '10px', fontSize: '14.5px' }}>
          {[
            'Не склеивает аккаунты автоматически по похожему имени.',
            'Не угадывает автора удалённого аккаунта по стилю письма.',
            'Не прячет реплики без автора: на них всегда можно сослаться.',
            'Не пересчитывает устаревшие метрики молча без видимого статуса.',
          ].map((rule) => (
            <li key={rule} style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
              <X aria-hidden="true" size={15} style={{ color: 'var(--ink-3)', flexShrink: 0 }} />
              <span>{rule}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

type ProtocolsExplainerProps = {
  onOpenAnnotations?: () => void
}

export function ProtocolsExplainer({ onOpenAnnotations }: ProtocolsExplainerProps) {
  return (
    <div style={{ display: 'grid', gap: '24px' }}>
      <section className="hx-fig" aria-label="Разбиение по сессиям">
        <header>
          <h2>1. Сессия целиком попадает только в один набор</h2>
          <p>
            Соседние реплики одного разговора не могут оказаться одновременно в обучении и в
            проверке — иначе оценка искусственно завышается за счёт утечки контекста.
          </p>
        </header>
        <div className="hx-grid-3">
          <div style={{ padding: '14px', borderRadius: '8px', background: 'var(--sunk)' }}>
            <strong>Обучение (train)</strong>
            <p style={{ margin: '4px 0 0', fontSize: '13.5px', color: 'var(--ink-2)' }}>
              По этим сессиям правят правила и модели.
            </p>
          </div>
          <div style={{ padding: '14px', borderRadius: '8px', background: 'var(--sunk)' }}>
            <strong>Настройка (development)</strong>
            <p style={{ margin: '4px 0 0', fontSize: '13.5px', color: 'var(--ink-2)' }}>
              По этим сессиям подбирают пороги и сравнивают варианты.
            </p>
          </div>
          <div style={{ padding: '14px', borderRadius: '8px', background: 'var(--wash)' }}>
            <strong style={{ color: 'var(--accent-2)' }}>Проверка (test)</strong>
            <p style={{ margin: '4px 0 0', fontSize: '13.5px', color: 'var(--ink-2)' }}>
              Открывается в самом конце один раз для честного итога.
            </p>
          </div>
        </div>
      </section>

      <section className="hx-fig" aria-label="Заморозка контрольной выборки">
        <header>
          <h2>2. Контрольную выборку замораживают до подсказок</h2>
          <p>
            Активный отбор трудных случаев запускается только после фиксации независимой
            контрольной выборки; слепая очередь скрывает от аннотатора причину показа реплики.
          </p>
        </header>
      </section>

      <section className="hx-fig" aria-label="Контроль дрейфа аннотатора">
        <header>
          <h2>3. Человек сравнивается с самим собой неделю спустя</h2>
          <p>
            Контрольные реплики после перерыва (24 ч) и шагов повтора (+7 суток) незаметно
            возвращаются в очередь. Расхождение выявляет дрейф кодбука или усталость аннотатора.
          </p>
        </header>
      </section>

      <section className="hx-fig" aria-label="Хронологические срезы">
        <header>
          <h2>4. Хронологическая оценка смотрит только вперёд</h2>
          <p>
            Модель видит лишь реплики до начала среза. Всё, что сказано позже конца среза, закрыто
            от обучения и настройки.
          </p>
        </header>
        {onOpenAnnotations ? (
          <div>
            <button type="button" className="primary-btn" onClick={onOpenAnnotations}>
              Открыть рабочее место разметки
            </button>
          </div>
        ) : null}
      </section>
    </div>
  )
}
