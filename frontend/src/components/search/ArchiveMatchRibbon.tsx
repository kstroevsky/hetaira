import type { MessageItem } from '../../api/types'
import { countRu, dayRu } from '../ui/formatRu'
import { useRovingMarks } from '../ui/useRovingMarks'
import { archiveTalks } from './archiveTalks'
import { ScrollArea } from '../ui/ScrollArea'

/** Every message of the snapshot in order, one bar each, with the found ones coloured. */
export function ArchiveMatchRibbon({
  messages,
  matches,
  tall = false,
  label = 'Найденные реплики',
  onOpen,
}: {
  messages: MessageItem[]
  /** Bar height in percent for each found message. */
  matches: Map<string, number>
  /** Other messages stand almost as high: for matches that have no degree. */
  tall?: boolean
  label?: string
  /** Left out in a preview: the bars are then only a picture. */
  onOpen?: (messageId: string) => void
}) {
  const talks = archiveTalks(messages)
  const marks = useRovingMarks(
    messages.filter((message) => matches.has(message.id)).map((message) => message.id),
    onOpen ?? (() => {}),
  )
  return (
    <ScrollArea className="lg-scroll" label={label}>
      <div
        className={tall ? 'lg-talks sr-ribbon tall' : 'lg-talks sr-ribbon'}
        role={onOpen ? 'group' : 'img'}
        aria-label={`${label} на ленте архива: ${matches.size} из ${messages.length}`}
        style={{
          gridTemplateColumns: talks
            .map(
              ({ messages: { length } }) =>
                `minmax(${Math.max(80, length * 4)}px, ${Math.max(length, 4)}fr)`,
            )
            .join(' 52px '),
        }}
      >
        {talks.map((talk, index) => [
          index ? (
            <span key={`gap-${talk.from}`} className="lg-gap">
              {talk.gapDays} дн.
            </span>
          ) : null,
          <div key={talk.from}>
            <div className="lg-bars">
              {talk.messages.map((message) => {
                const height = matches.get(message.id)
                const name = `№ ${message.external_id}, ${message.sender_name}`
                return height === undefined ? (
                  <span key={message.id} aria-hidden="true">
                    <i className={message.text ? '' : 'empty'} />
                  </span>
                ) : !onOpen ? (
                  <span key={message.id} className="guess" title={name}>
                    <i style={{ height: `${height}%` }} />
                  </span>
                ) : (
                  <button
                    key={message.id}
                    type="button"
                    className="guess"
                    title={name}
                    {...marks.markProps(message.id, name)}
                  >
                    <i style={{ height: `${height}%` }} />
                  </button>
                )
              })}
            </div>
            <b>{dayRu(talk.from)}</b>
            <span>{countRu(talk.messages.length, 'реплика', 'реплики', 'реплик')}</span>
          </div>,
        ])}
      </div>
    </ScrollArea>
  )
}
