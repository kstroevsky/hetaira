import { Image, Radar } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { MessageItem } from '../api/types'
import { MethodTip } from './MethodTip'
import { countRu, dayYearRu, intRu, timeRu } from './ui/formatRu'
import { MessageWords } from './ui/MessageAttachments'
import { SkeletonBox, SkeletonLines } from './ui/Skeleton'

type MessageTimelineProps = {
  messages: MessageItem[]
  selectedId: string
  onSelect: (id: string) => void
  totalMessageCount?: number
  onSearchByMeaning?: () => void
  loading?: boolean
  error?: unknown
  onRetry?: () => void
}

export function MessageTimeline({
  messages,
  selectedId,
  onSelect,
  totalMessageCount = messages.length,
  onSearchByMeaning,
  loading = false,
  error = null,
  onRetry,
}: MessageTimelineProps) {
  const [filesOnly, setFilesOnly] = useState(false)
  const selectedRef = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    selectedRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [selectedId])

  const withFiles = messages.filter((message) => message.attachments?.length)
  const files = withFiles.flatMap((message) => message.attachments ?? [])
  const shown = filesOnly ? withFiles : messages
  const hasLoadIssue = loading || Boolean(error)
  const partial = !hasLoadIssue && totalMessageCount > messages.length

  return (
    <section className="cs-col" aria-label="Лента переписки">
      <header className="cs-head">
        <h2>
          Лента переписки <MethodTip tip="messageTimeline" />
        </h2>
        <span className="cs-count">
          {loading
            ? 'Загружаем…'
            : error
              ? 'Ошибка загрузки'
              : partial
                ? `${intRu(messages.length)} из ${intRu(totalMessageCount)}`
                : countRu(messages.length, 'реплика', 'реплики', 'реплик')}
        </span>
      </header>
      {error ? (
        <div className="search-banner error" role="alert">
          Не удалось загрузить ленту переписки:{' '}
          {error instanceof Error ? error.message : String(error)}{' '}
          {onRetry ? (
            <button type="button" className="ov-link" onClick={onRetry}>
              Повторить
            </button>
          ) : null}
        </div>
      ) : null}
      {onSearchByMeaning || withFiles.length ? (
        <div className="vw-links">
          {onSearchByMeaning ? (
            <button type="button" className="ov-link" onClick={onSearchByMeaning}>
              <Radar aria-hidden="true" size={15} />
              Искать по смыслу
            </button>
          ) : null}
          {withFiles.length ? (
            <button
              type="button"
              className="ov-link"
              aria-pressed={filesOnly}
              onClick={() => setFilesOnly((value) => !value)}
            >
              <Image aria-hidden="true" size={15} />
              {filesOnly ? 'Показать все реплики' : 'Реплики с вложениями'}
            </button>
          ) : null}
        </div>
      ) : null}
      {filesOnly ? (
        <p className="ov-note">
          В экспорт попали {intRu(files.filter((file) => file.included).length)} из{' '}
          {countRu(files.length, 'вложения', 'вложений', 'вложений')}. Штриховка: о вложении
          известно, но файла нет.
        </p>
      ) : null}
      {loading && !error ? (
        <SkeletonBox label="Загружаем ленту переписки…">
          {Array.from({ length: 6 }, (_, i) => (
            <SkeletonLines key={i} rows={2 + (i % 2)} />
          ))}
        </SkeletonBox>
      ) : null}
      <div className="cs-feed">
        {shown.map((message, index) => {
          const day = dayYearRu(message.sent_at)
          const selected = message.id === selectedId
          return (
            <div key={message.id}>
              {index === 0 || day !== dayYearRu(shown[index - 1].sent_at) ? (
                <div className="cs-day">{day}</div>
              ) : null}
              <button
                ref={selected ? selectedRef : undefined}
                type="button"
                className="cs-msg"
                aria-current={selected || undefined}
                onClick={() => onSelect(message.id)}
              >
                <time dateTime={message.sent_at}>{timeRu(message.sent_at)}</time>
                <span className="cs-msg-body">
                  <span className="vw-by">
                    <b>{message.sender_name}</b>
                    {message.reply_count > 0 ? <span>ответов: {message.reply_count}</span> : null}
                  </span>
                  <MessageWords text={message.text} attachments={message.attachments} />
                </span>
              </button>
            </div>
          )
        })}
      </div>
      {partial ? (
        <p className="ov-note">
          Загружены {countRu(messages.length, 'реплика', 'реплики', 'реплик')}. Весь архив
          просматривает поиск (⌘K).
        </p>
      ) : null}
    </section>
  )
}
