import { Paperclip, Reply } from 'lucide-react'

import type { MessageItem } from '../api/types'
import { MethodTip } from './MethodTip'

type MessageTimelineProps = {
  messages: MessageItem[]
  selectedId: string
  onSelect: (id: string) => void
  corpusName?: string
  sourceType?: string
  totalMessageCount?: number
}

const dayFormatter = new Intl.DateTimeFormat('ru-RU', {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
})
const timeFormatter = new Intl.DateTimeFormat('ru-RU', {
  hour: '2-digit',
  minute: '2-digit',
})

const SOURCE_LABELS: Record<string, string> = {
  telegram: 'Telegram',
  telegram_html: 'Telegram HTML',
  whatsapp: 'WhatsApp',
}

export function MessageTimeline({
  messages,
  selectedId,
  onSelect,
  corpusName,
  sourceType,
  totalMessageCount,
}: MessageTimelineProps) {
  let previousDay = ''
  const sourceLabel = sourceType ? (SOURCE_LABELS[sourceType] ?? sourceType) : 'Архив'
  const totalLabel =
    typeof totalMessageCount === 'number' && totalMessageCount > messages.length
      ? `${messages.length.toLocaleString('ru-RU')} из ${totalMessageCount.toLocaleString('ru-RU')}`
      : `${messages.length.toLocaleString('ru-RU')} сообщ.`

  return (
    <section className="timeline-pane" aria-label="Лента переписки">
      <div className="pane-heading">
        <h2 className="method-heading">Лента переписки <MethodTip tip="messageTimeline" /></h2>
      </div>
      <div className="timeline-meta">
        <span className="timeline-source-name">
          {sourceLabel}
          {corpusName ? ` · ${corpusName}` : ''}
        </span>
        <span>{totalLabel}</span>
      </div>
      <div className="message-scroll hx-editorial-stream">
        {messages.map((message) => {
          const date = new Date(message.sent_at)
          const day = dayFormatter.format(date)
          const showDay = day !== previousDay
          previousDay = day
          return (
            <div key={message.id}>
              {showDay ? (
                <div className="date-divider hx-stream-day">
                  <span>{day}</span>
                </div>
              ) : null}
              <button
                type="button"
                className={
                  message.id === selectedId
                    ? 'message-row hx-stream-row selected'
                    : 'message-row hx-stream-row'
                }
                onClick={() => onSelect(message.id)}
              >
                <time className="hx-stream-time">{timeFormatter.format(date)}</time>
                <div className="message-body hx-stream-body">
                  <div className="message-author hx-stream-author">
                    <strong>{message.sender_name}</strong>
                    {message.reply_count > 0 ? (
                      <span className="hx-stream-replies">
                        <Reply aria-hidden="true" size={12} />
                        ответов: {message.reply_count}
                      </span>
                    ) : null}
                  </div>
                  {message.text.trim() ? (
                    <p className="hx-stream-text">{message.text}</p>
                  ) : !message.attachments?.length ? (
                    <p className="empty-media-note">(сообщение без текста)</p>
                  ) : null}
                  {message.attachments && message.attachments.length > 0 ? (
                    <div className="attachment-pill-row">
                      {message.attachments.map((att, attIdx) => (
                        <span
                          key={`${att.label}:${attIdx}`}
                          className={att.included ? 'attachment-pill' : 'attachment-pill missing'}
                        >
                          <Paperclip aria-hidden="true" size={11} />
                          {att.label}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
              </button>
            </div>
          )
        })}
      </div>
      <div className="timeline-footer-hint">
        {typeof totalMessageCount === 'number' && totalMessageCount > messages.length
          ? `Показано окно из ${messages.length.toLocaleString('ru-RU')} реплик · для всего архива используйте поиск (⌘K)`
          : `Показаны все ${messages.length.toLocaleString('ru-RU')} реплик снимка`}
      </div>
    </section>
  )
}
