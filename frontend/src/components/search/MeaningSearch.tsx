import { Lock, Radar } from 'lucide-react'
import type { CSSProperties, ReactNode, RefObject } from 'react'

import type { LocalSemanticSearchHit, LocalSemanticSearchResponse, MessageItem } from '../../api/types'
import { countRu, dateRu, dateTimeRu, dayRu, intRu } from '../ui/formatRu'
import { Fold, MethodFigure, MethodSection } from '../ui/MethodFrame'
import { QuoteItem } from '../ui/ReadingKit'
import { ArchiveMatchRibbon } from './ArchiveMatchRibbon'
import { archiveTalks, markWordForms } from './archiveTalks'

const percent = (score: number) => Math.round(score * 100)

/** Scores of the local model only give the order of hits, so they are never shown as closeness. */
const rankedByModel = (result: LocalSemanticSearchResponse) =>
  result.method.startsWith('local_contextual_dense')

function Closeness({ score }: { score: number }) {
  return (
    <span className="sr-close">
      <span className="sr-close-bar" aria-hidden="true">
        <i style={{ width: `${percent(score)}%` }} />
      </span>
      <b>{percent(score)} %</b>
    </span>
  )
}

function MarkedForms({ text, lemmas }: { text: string; lemmas: string[] }) {
  return markWordForms(text, lemmas).map((part) =>
    part.marked ? <u key={part.key}>{part.text}</u> : part.text,
  )
}

export function MeaningSearch({
  modelStatus,
  inputRef,
  query,
  onQueryChange,
  onSubmit,
  pending,
  error,
  result,
  messages,
  participantName,
  onClearParticipant,
  onOpen,
  onPin,
  onSearchWords,
}: {
  modelStatus?: ReactNode
  inputRef: RefObject<HTMLInputElement | null>
  query: string
  onQueryChange: (query: string) => void
  onSubmit: () => void
  pending: boolean
  error: Error | null
  result: LocalSemanticSearchResponse | null
  /** Every message of the searched snapshot, or null when only a part is loaded. */
  messages: MessageItem[] | null
  participantName?: string
  onClearParticipant: () => void
  onOpen: (hit: LocalSemanticSearchHit) => void
  onPin?: (hit: LocalSemanticSearchHit) => void
  onSearchWords: () => void
}) {
  const hits = result?.hits ?? []
  const ribbon =
    result && messages ? (
      <ArchiveMatchRibbon
        messages={messages}
        matches={
          new Map(
            hits.map((hit) => [
              hit.message_id,
              Math.max(24, (hit.score / Math.max(hits[0].score, 0.01)) * 100),
            ]),
          )
        }
        onOpen={(id) => {
          const hit = hits.find((item) => item.message_id === id)
          if (hit) onOpen(hit)
        }}
      />
    ) : null
  const byModel = result !== null && rankedByModel(result)
  const compared = byModel
    ? `Модель сравнила ${countRu(result.indexed_messages, 'реплику', 'реплики', 'реплик')} из ${intRu(result.scanned_messages)}.`
    : result
      ? `Сравнили ${countRu(result.indexed_messages, 'реплику', 'реплики', 'реплик')} из ${intRu(result.scanned_messages)}.${
        result.indexed_messages < result.scanned_messages
          ? ' У остальных нет слов, которые можно сравнить.'
          : ''
      }${result.truncated ? ' Просмотрены только последние реплики: архив больше предела.' : ''}`
    : ''

  return (
    <>
      <form
        className="sr-form"
        role="search"
        aria-label="Поиск по смыслу"
        onSubmit={(event) => {
          event.preventDefault()
          if (query.trim() && !pending) onSubmit()
        }}
      >
        <label>
          <span>Тема или мысль</span>
          <input
            ref={inputRef}
            className="vw-in"
            type="search"
            maxLength={500}
            placeholder="Опишите тему или фразу по-русски…"
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
          />
        </label>
        <button type="submit" className="vw-btn primary" disabled={!query.trim() || pending}>
          <Radar aria-hidden="true" size={16} /> {pending ? 'Ищем…' : 'Искать по смыслу'}
        </button>
        {query.trim() ? null : <p className="ov-note">Введите хотя бы одно слово, до 500 знаков.</p>}
        <p className="sr-local">
          <Lock aria-hidden="true" size={15} />
          <span>
            <b>LOCAL ONLY.</b> Запрос и реплики остаются на компьютере, где запущена Hetaira, внешних
            API нет.
          </span>
        </p>
        {participantName ? (
          <p className="ov-note">
            Только реплики участника {participantName}.{' '}
            <button type="button" className="ov-link" onClick={onClearParticipant}>
              Искать у всех
            </button>
          </p>
        ) : null}
      </form>

      {modelStatus}

      {error ? (
        <p className="mt-error" role="alert">
          Поиск не выполнен: {error.message}
        </p>
      ) : null}

      {!result ? (
        <MethodFigure
          title="Программа сравнивает не буквы, а начальные формы слов"
          sub="Поэтому находит и другую форму слова, и реплику, где совпала только часть запроса."
          cap="Близость не означает согласия и не измеряет, верна ли мысль. Синонимы без общих слов программа находит плохо."
        >
          <ol className="sr-flow">
            <li>
              <b>Запрос</b>
              <p className="mt-serif">перенос релиза</p>
            </li>
            <li>
              <b>Начальные формы</b>
              <p className="sr-lemmas">
                <span>перенос</span> <span>релиз</span>
              </p>
            </li>
            <li>
              <b>Реплика, учебный пример</b>
              <p className="mt-serif">
                Снимаю возражение по <u>переносу</u>. Разделение <u>релизов</u> оказалось разумнее…
              </p>
            </li>
            <li>
              <b>Ответ программы</b>
              <p>
                Оба слова нашлись. Реплика попадёт в список с оценкой близости и ссылкой на источник.
              </p>
            </li>
          </ol>
        </MethodFigure>
      ) : hits.length === 0 ? (
        <>
          <div className="ov-sec">
            {ribbon}
            {result.query_lemmas.length ? <p className="ov-note">{compared}</p> : null}
          </div>
          <div className="vw-wide vw-rule">
            <div>
              <p className="vw-lead">
                {byModel
                  ? 'Модель не нашла реплик, близких к запросу.'
                  : result.query_lemmas.length
                  ? 'Ни одна из сравнённых реплик не набрала порог 6 %.'
                  : 'В запросе нет слов, которые программа может сравнить.'}
              </p>
              <div className="vw-acts">
                <button
                  type="button"
                  className="vw-btn primary"
                  onClick={() => {
                    inputRef.current?.focus()
                    inputRef.current?.select()
                  }}
                >
                  Изменить запрос
                </button>
                <button type="button" className="vw-btn" onClick={onSearchWords}>
                  Искать формы слов
                </button>
              </div>
            </div>
            <div className="sr-why">
              <h2>Почему могло не найтись</h2>
              <ul>
                {byModel ? null : (
                  <li>
                    В архиве пишут об этом другими словами: синонимы без общих слов программа находит
                    плохо
                  </li>
                )}
                <li>Запрос слишком короткий</li>
                <li>Реплика есть в другом снимке</li>
              </ul>
            </div>
          </div>
        </>
      ) : (
        <MeaningResults
          result={result}
          messages={messages}
          ribbon={ribbon}
          compared={compared}
          onOpen={onOpen}
          onPin={onPin}
        />
      )}

      {result?.fallback_reason ? (
        <p className="ov-note" role="status">
          Искали по начальным формам слов: {result.fallback_reason}.
        </p>
      ) : null}

      {result && byModel ? (
        <Fold title="Как выбран порядок">
          <dl className="ov-dl">
            <dt>Смысл</dt>
            <dd>Локальная модель сравнивает запрос с каждой прочитанной репликой</dd>
            <dt>Слова</dt>
            <dd>Реплики с совпавшими словами поднимаются выше</dd>
            {result.reranker_model ? (
              <>
                <dt>Уточнение</dt>
                <dd>Вторая локальная модель заново упорядочивает первые 50 реплик</dd>
              </>
            ) : null}
            <dt>Пределы</dt>
            <dd>25 результатов. Место в списке не показывает, насколько реплика близка</dd>
            <dt>Метод</dt>
            <dd>
              <code>{result.method}</code>
            </dd>
          </dl>
        </Fold>
      ) : result ? (
        <Fold title="Как считается близость">
          <dl className="ov-dl">
              <dt>Слова и буквы</dt>
              <dd>70 % оценки: общие начальные формы, TF-IDF по словам и частям слов</dd>
              <dt>Соседство слов</dt>
              <dd>
                30 % оценки: LSA, слова из похожих реплик считаются близкими. Включается от 40 реплик
              </dd>
              <dt>Порог</dt>
              <dd>6 %. Реплики ниже него не показаны</dd>
              <dt>Пределы</dt>
              <dd>25 результатов, 25 000 последних реплик</dd>
              <dt>Метод</dt>
              <dd>
                <code>{result.method}</code>
              </dd>
          </dl>
        </Fold>
      ) : null}
    </>
  )
}

function MeaningResults({
  result,
  messages,
  ribbon,
  compared,
  onOpen,
  onPin,
}: {
  result: LocalSemanticSearchResponse
  messages: MessageItem[] | null
  ribbon: ReactNode
  compared: string
  onOpen: (hit: LocalSemanticSearchHit) => void
  onPin?: (hit: LocalSemanticSearchHit) => void
}) {
  const { hits, query_lemmas: lemmas } = result
  const byModel = rankedByModel(result)
  const found = new Set(hits.map((hit) => hit.message_id))
  const busiest = messages
    ? archiveTalks(messages)
        .map((talk) => ({
          from: talk.from,
          count: talk.messages.filter((message) => found.has(message.id)).length,
        }))
        .sort((a, b) => b.count - a.count)[0]
    : undefined
  const missing = lemmas.filter((lemma) => !hits.some((hit) => hit.matched_lemmas.includes(lemma)))
  const wide = lemmas.length > 0 && lemmas.length <= 5

  return (
    <>
      {lemmas.length ? (
        <p className="sr-lemmas sr-query">
          Искали начальные формы:{' '}
          {lemmas.map((lemma) => (
            <span key={lemma}>{lemma}</span>
          ))}
        </p>
      ) : null}
      {ribbon ? (
        <div className="sr-ribbon-block">
          <MethodFigure
            title={
              busiest && busiest.count * 2 > hits.length && hits.length > 2
                ? `${intRu(busiest.count)} из ${countRu(hits.length, 'близкой реплики', 'близких реплик', 'близких реплик')} — из разговора ${dayRu(busiest.from)}`
                : 'Где в архиве близкие реплики'
            }
            sub={
              byModel
                ? 'Чем выше черта, тем выше реплика в списке.'
                : `Чем выше черта, тем ближе реплика к запросу. Самая высокая — ${percent(hits[0].score)} %.`
            }
            cap={compared}
          >
            {ribbon}
            <div className="sr-keys">
              <span className="mt-key">
                <i /> Близка к запросу
              </span>
              <span className="mt-key sr-key-rest">
                <i /> Не вошла в список
              </span>
              <span className="mt-key sr-key-empty">
                <i /> Не сравнивалась: нет текста
              </span>
            </div>
          </MethodFigure>
        </div>
      ) : (
        <p className="ov-note">{compared}</p>
      )}

      <MethodSection
        title={hits.length > 3 ? 'Три самые близкие реплики' : 'Самые близкие реплики'}
        sub={
          byModel
            ? 'Модель видит общую тему, а не позицию. Общих слов с запросом может не быть.'
            : 'Подчёркнуты слова, общие с запросом. Программа видит общую тему, а не позицию.'
        }
      >
        <ul className="vw-quotes">
          {hits.slice(0, 3).map((hit) => (
            <QuoteItem
              key={`${hit.message_id}:${hit.revision_id}`}
              name={hit.sender_name}
              meta={`№ ${hit.external_id}, ${dateTimeRu(hit.sent_at)}`}
              tag={byModel ? null : <Closeness score={hit.score} />}
              text={<MarkedForms text={hit.text} lemmas={hit.matched_lemmas} />}
              onOpen={() => onOpen(hit)}
              pins={onPin ? [{ label: 'В доказательства', onPin: () => onPin(hit) }] : []}
            />
          ))}
        </ul>
      </MethodSection>

      <MethodFigure
        title={
          missing.length === 1
            ? `Слово «${missing[0]}» не нашлось ни в одной из близких реплик`
            : missing.length > 1
              ? `Не нашлись ни в одной из близких реплик: ${missing.map((word) => `«${word}»`).join(', ')}`
              : 'Какие слова запроса совпали'
        }
        sub="Реплика попадает в список, даже если совпала только часть запроса."
        cap={
          byModel
            ? 'Порядок строк задала модель. Он не показывает, отвечает ли реплика на запрос.'
            : 'Близость показывает долю общего, а не вероятность, что реплика отвечает на запрос.'
        }
      >
        <div
          className={wide ? 'sr-table wide' : 'sr-table'}
          role="table"
          aria-label="Близкие реплики и совпавшие слова"
          style={
            {
              '--sr-cols': `minmax(0, 1fr)${byModel ? '' : ' 176px'}${lemmas.map((lemma) => ` ${Math.min(130, Math.max(56, lemma.length * 8.5))}px`).join('')}`,
            } as CSSProperties
          }
        >
          <div role="row" className="sr-thead">
            <span role="columnheader">Реплика</span>
            {byModel ? null : <span role="columnheader">Близость, от 0 до 100 %</span>}
            {lemmas.map((lemma) => (
              <span key={lemma} role="columnheader" className="sr-lemma">
                {lemma}
              </span>
            ))}
          </div>
          {hits.map((hit) => (
            <div key={`${hit.message_id}:${hit.revision_id}`} role="row" className="sr-row">
              <span role="rowheader">
                <button type="button" onClick={() => onOpen(hit)}>
                  <b>{hit.sender_name}</b> № {hit.external_id}, {dateRu(hit.sent_at)}
                </button>
                <span className="sr-line">{hit.text}</span>
              </span>
              {byModel ? null : (
                <span role="cell">
                  <Closeness score={hit.score} />
                </span>
              )}
              {lemmas.map((lemma) => {
                const has = hit.matched_lemmas.includes(lemma)
                return (
                  <span key={lemma} role="cell" className={has ? 'sr-word has' : 'sr-word'}>
                    <i aria-hidden="true" />
                    <span className="sr-word-name">{lemma}</span>
                    <span className="sr-only">{has ? 'есть' : 'нет'}</span>
                  </span>
                )
              })}
            </div>
          ))}
        </div>
        <div className="sr-keys">
          <span className="mt-key">
            <i /> Слово есть в реплике
          </span>
          <span className="mt-key sr-key-none">
            <i /> Искали, но его нет
          </span>
          {byModel ? null : (
            <span className="mt-key sr-key-limit">
              <i /> Порог 6 %
            </span>
          )}
        </div>
      </MethodFigure>
    </>
  )
}
