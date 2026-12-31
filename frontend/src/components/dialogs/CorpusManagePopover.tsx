import { Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'

import type { Corpus, MessageItem } from '../../api/types'
import { archiveTalks } from '../search/archiveTalks'
import { countRu } from '../ui/formatRu'
import { CheckField, Field } from './Dialog'

/** Rename or delete the open archive. Opens under the pencil and does not cover the page. */
export function CorpusManagePopover({
  corpus,
  isOnly,
  messages,
  onRename,
  onDelete,
  onClose,
}: {
  corpus: Corpus
  /** The last archive cannot be deleted: there would be nothing left to open. */
  isOnly: boolean
  messages?: MessageItem[]
  onRename?: (id: string, name: string) => Promise<void>
  onDelete?: (id: string, confirm: boolean) => Promise<void>
  onClose: () => void
}) {
  const isSlice = Boolean(corpus.is_date_slice)
  const [name, setName] = useState(corpus.name)
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const boxRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = busy ? () => {} : onClose

  useEffect(() => {
    const opener = document.activeElement
    const box = boxRef.current
    box?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeRef.current()
    }
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node
      /* The pencil closes the window by itself. */
      if (!box?.contains(target) && !opener?.contains(target)) closeRef.current()
    }
    window.addEventListener('keydown', onKeyDown)
    document.addEventListener('mousedown', onPointerDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      document.removeEventListener('mousedown', onPointerDown)
      const active = document.activeElement
      if (
        opener instanceof HTMLElement &&
        opener.isConnected &&
        (active === document.body || box?.contains(active))
      ) {
        opener.focus()
      }
    }
  }, [])

  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    setError('')
    try {
      await action()
      onClose()
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      setBusy(false)
    }
  }

  const rename = (event: FormEvent) => {
    event.preventDefault()
    const trimmed = name.trim()
    if (trimmed && onRename) void run(() => onRename(corpus.id, trimmed))
  }

  const count = corpus.message_count ?? 0
  const title = isSlice ? 'Управление срезом' : 'Управление корпусом'

  return (
    <div ref={boxRef} className="dl-pop" role="dialog" aria-label={title} tabIndex={-1}>
      <header>
        <h2>{title}</h2>
        <button
          type="button"
          className="dl-icon"
          aria-label="Закрыть управление корпусом"
          disabled={busy}
          onClick={onClose}
        >
          <X aria-hidden="true" size={18} />
        </button>
      </header>

      {onRename ? (
        <>
          <form onSubmit={rename}>
            <Field label="Название">
              <input
                type="text"
                value={name}
                disabled={busy}
                onChange={(event) => setName(event.target.value)}
              />
            </Field>
            <button
              type="submit"
              className="vw-btn"
              disabled={busy || !name.trim() || name.trim() === corpus.name}
            >
              Сохранить
            </button>
          </form>
          <p>Меняется только подпись. Снимки, номера реплик и ссылки остаются прежними.</p>
        </>
      ) : null}

      {onDelete ? (
        <section>
          <h3>{isSlice ? 'Удалить срез' : 'Удалить корпус'}</h3>
          {messages?.length ? <ArchiveStrip messages={messages} /> : null}
          {isOnly ? (
            <p>Это единственный корпус. Чтобы удалить его, сначала импортируйте другой.</p>
          ) : isSlice ? (
            <p>
              <b>
                {count
                  ? `Удалится всё, что скопировано в срез: ${countRu(count, 'реплика', 'реплики', 'реплик')}.`
                  : 'Удалится только срез.'}
              </b>{' '}
              Исходный корпус и его файлы останутся: срез хранится отдельно от них.
            </p>
          ) : (
            <p>
              <b>
                {count
                  ? `Удалится весь корпус: ${countRu(count, 'реплика', 'реплики', 'реплик')}`
                  : 'Удалится весь корпус'}
              </b>
              , все снимки, расчёты, ветки и исследования, а ещё неиспользуемые копии экспортов из
              локального хранилища. Срезы останутся: это отдельные копии.
            </p>
          )}
          {!isOnly && !isSlice ? (
            <div className={confirmed ? 'dl-guard on' : 'dl-guard'}>
              <CheckField
                label="Подтвердить удаление основного корпуса"
                checked={confirmed}
                disabled={busy}
                onChange={setConfirmed}
              />
            </div>
          ) : null}
          {isOnly ? null : (
            <div className="dl-row start">
              <button
                type="button"
                className={confirmed ? 'vw-btn danger solid' : 'vw-btn danger'}
                disabled={busy || (!isSlice && !confirmed)}
                onClick={() => void run(() => onDelete(corpus.id, isSlice ? false : confirmed))}
              >
                <Trash2 aria-hidden="true" size={16} />
                {isSlice ? 'Удалить срез' : 'Удалить корпус'}
              </button>
              <span>
                {isSlice || confirmed
                  ? 'Отменить удаление нельзя.'
                  : 'Сначала отметьте подтверждение.'}
              </span>
            </div>
          )}
        </section>
      ) : null}

      {error ? (
        <p className="dl-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  )
}

const STRIP_MARKS = 120

/** What goes away: the conversations of the archive, wide as they are long. */
function ArchiveStrip({ messages }: { messages: MessageItem[] }) {
  const talks = archiveTalks(messages)
  const lengths = talks.length > 24 ? [messages.length] : talks.map((talk) => talk.messages.length)
  return (
    <span className="dl-strip" aria-hidden="true">
      {lengths.map((length, index) => {
        const marks = Math.max(
          1,
          Math.round(length * Math.min(1, STRIP_MARKS / messages.length)),
        )
        return (
          <i
            key={index}
            style={{ flexGrow: length, backgroundSize: `${100 / marks}% 100%` }}
          />
        )
      })}
    </span>
  )
}
