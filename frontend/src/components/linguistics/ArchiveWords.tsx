import type { LinguisticCorpusSummary, MessageItem } from '../../api/types'
import { countRu, dayRu, intRu } from '../ui/formatRu'
import { MethodFigure, MethodSection, MethodTable, MoreButton } from '../ui/MethodFrame'
import { pluralRu } from '../ui/pluralRu'
import { useMore } from '../ui/useMore'
import { useRovingMarks } from '../ui/useRovingMarks'
import { guessBasisRu, posRu } from './tokens'
import { ScrollArea } from '../ui/ScrollArea'

const SESSION_GAP_MS = 8 * 60 * 60 * 1000
/** More bars than this are thinner than a pixel on a laptop. */
const MAX_BARS = 300

type Row = LinguisticCorpusSummary['messages'][number]
type Talk = { from: string; gapDays: number; rows: Row[] }

const sum = (rows: Row[], key: 'word_count' | 'guessed_count') =>
  rows.reduce((total, row) => total + row[key], 0)
const wordsRu = (count: number) => countRu(count, 'слово', 'слова', 'слов')

/** Null when a date is missing: the summary itself has none, they come from the loaded replies. */
function talksOf(summary: LinguisticCorpusSummary, messages: MessageItem[]): Talk[] | null {
  if (summary.messages.length > MAX_BARS) return null
  const dates = new Map(messages.map((message) => [message.id, message.sent_at]))
  if (!summary.messages.every((row) => dates.has(row.message_id))) return null
  const at = (row: Row) => dates.get(row.message_id) as string
  const rows = [...summary.messages].sort((a, b) => at(a).localeCompare(at(b)))
  const talks: Talk[] = []
  rows.forEach((row, index) => {
    const gap = index ? Date.parse(at(row)) - Date.parse(at(rows[index - 1])) : Infinity
    if (gap > SESSION_GAP_MS)
      talks.push({ from: at(row), gapDays: Math.max(1, Math.round(gap / 86_400_000)), rows: [] })
    talks[talks.length - 1].rows.push(row)
  })
  return talks
}

function WordBars({
  talks,
  selectedId,
  onSelect,
}: {
  talks: Talk[]
  selectedId: string
  onSelect: (messageId: string) => void
}) {
  const rows = talks.flatMap((talk) => talk.rows)
  const most = Math.max(1, ...rows.map((row) => row.word_count))
  const marks = useRovingMarks(
    rows.map((row) => row.message_id),
    onSelect,
  )
  return (
    <ScrollArea className="lg-scroll" label="Слова по репликам">
      <div
        className="lg-talks"
        role="group"
        aria-label="Слова по репликам"
        style={{
          gridTemplateColumns: talks
            .map((talk) => `minmax(${Math.max(80, talk.rows.length * 4)}px, ${Math.max(talk.rows.length, 4)}fr)`)
            .join(' 44px '),
        }}
      >
        {talks.map((talk, index) => {
          const guessed = sum(talk.rows, 'guessed_count')
          return [
            index ? (
              <span key={`gap-${talk.from}`} className="lg-gap">
                {talk.gapDays} дн.
              </span>
            ) : null,
            <div key={talk.from}>
              <div className="lg-bars">
                {talk.rows.map((row) => (
                  <button
                    key={row.message_id}
                    type="button"
                    className={`${row.word_count ? (row.guessed_count ? 'guess' : '') : 'none'}${row.message_id === selectedId ? ' on' : ''}`}
                    title={`№ ${row.external_id}: ${wordsRu(row.word_count)}, догадок ${row.guessed_count}`}
                    {...marks.markProps(
                      row.message_id,
                      `№ ${row.external_id}: ${wordsRu(row.word_count)}, догадок ${row.guessed_count}`,
                    )}
                  >
                    <i style={{ height: `${Math.max(6, (row.word_count / most) * 100)}%` }} />
                  </button>
                ))}
              </div>
              <b>{dayRu(talk.from)}</b>
              <span>{wordsRu(sum(talk.rows, 'word_count'))}</span>
              {guessed ? <strong>догадок: {guessed}</strong> : <span>догадок нет</span>}
            </div>,
          ]
        })}
      </div>
    </ScrollArea>
  )
}

/** The same reading summed over the archive, and the list of every guess. */
export function ArchiveWords({
  summary,
  messages,
  selectedId,
  onSelect,
}: {
  summary: LinguisticCorpusSummary
  messages: MessageItem[]
  selectedId: string
  onSelect: (messageId: string) => void
}) {
  const { totals } = summary
  const talks = talksOf(summary, messages)
  const top = talks
    ?.map((talk) => ({ from: talk.from, count: sum(talk.rows, 'guessed_count') }))
    .sort((a, b) => b.count - a.count)[0]
  const list = useMore(summary.guesses, 20)
  const facts: Array<[string, string, string]> = [
    [
      intRu(totals.dict_count),
      `${pluralRu(totals.dict_count, 'слово нашлось', 'слова нашлись', 'слов нашлось')} в словаре`,
      '',
    ],
    [intRu(totals.guessed_count), 'прочитано по догадке', 'догадка ещё не ошибка'],
    [intRu(totals.unparsed_count), 'не разобрано', 'чаще всего это цифры и латиница'],
  ]
  return (
    <>
      <MethodFigure
        title={
          totals.guessed_count
            ? `Во всём архиве по догадке прочитано ${wordsRu(totals.guessed_count)} из ${intRu(totals.total_words)}${
                talks && talks.length > 1 && top?.count
                  ? `, из них ${intRu(top.count)} в разговоре ${dayRu(top.from)}`
                  : ''
              }`
            : `Во всём архиве ${wordsRu(totals.total_words)}, по догадке не прочитано ни одного`
        }
        sub={talks ? 'Столбик — реплика: чем выше, тем больше в ней слов.' : undefined}
        cap="Слово из словаря тоже бывает прочитано неверно: у него может быть другой смысл в этом чате. Поэтому доли ошибок здесь нет, её даст только ручная проверка."
      >
        {talks ? (
          <>
            <WordBars talks={talks} selectedId={selectedId} onSelect={onSelect} />
            <div className="hx-key">
              <span className="hx-key-item">
                <i className="hx-mk" aria-hidden="true" /> Есть догадки
              </span>
              <span className="hx-key-item">
                <i className="hx-mk mute" aria-hidden="true" /> Догадок нет
              </span>
              <span className="hx-key-item">
                <i className="hx-mk absent" aria-hidden="true" /> Без слов
              </span>
              <span className="hx-key-item">Нажмите на столбик, чтобы открыть разбор реплики</span>
            </div>
          </>
        ) : null}
        <dl className="lg-facts">
          {facts.map(([value, name, note]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
              {note ? <dd className="note">{note}</dd> : null}
            </div>
          ))}
          <div className="unknown">
            <dt>прочитано неверно</dt>
            <dd>неизвестно</dd>
            <dd className="note">вручную никто не проверял</dd>
          </div>
        </dl>
      </MethodFigure>

      {summary.guesses.length ? (
        <MethodSection
          title={totals.guessed_count > 1 ? `Все догадки: ${intRu(totals.guessed_count)}` : 'Единственная догадка'}
          sub="Этих слов нет в словаре. Верна ли догадка, может сказать только человек."
        >
          <MethodTable
            head={['Слово', 'Прочитано как', 'Откуда догадка', 'Где']}
            minWidth={620}
            rows={list.shown.map((guess) => ({
              key: `${guess.surface}-${guess.lemma}-${guess.upos}`,
              cells: [
                <span key="word" className="lg-word">
                  {guess.surface}
                </span>,
                <span key="read">
                  <b>{guess.lemma}</b>, {posRu(guess.upos)}
                </span>,
                guessBasisRu(guess.methods),
                <span key="where" className="lg-where">
                  {guess.message_ids.slice(0, 6).map((id, index) => (
                    <button key={id} type="button" className="ov-link" onClick={() => onSelect(id)}>
                      № {guess.external_ids[index] ?? index + 1}
                    </button>
                  ))}
                  {guess.message_ids.length > 6 ? `и ещё ${guess.message_ids.length - 6}` : ''}
                </span>,
              ],
            }))}
          />
          <MoreButton list={list} />
        </MethodSection>
      ) : null}
    </>
  )
}
