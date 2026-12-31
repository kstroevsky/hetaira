import { File, Image, Mic } from 'lucide-react'

import type { MessageAttachmentSummary } from '../../api/types'

const iconOf = (type?: string | null) =>
  type?.startsWith('image') || type === 'photo' ? Image : type?.startsWith('audio') || type?.startsWith('voice') ? Mic : File

/** Solid: the file is in the export. Hatched: only its name is known. */
export function MessageAttachments({ items }: { items?: MessageAttachmentSummary[] }) {
  if (!items?.length) return null
  return (
    <span className="cs-atts">
      {items.map((item, index) => {
        const Icon = iconOf(item.media_type)
        return (
          <span key={`${item.label}:${index}`} className={item.included ? 'cs-att' : 'cs-att missing'}>
            <Icon aria-hidden="true" size={15} />
            <span>{item.label}</span>
            {item.included || /не включ/i.test(item.label) ? null : (
              <small>файла нет в экспорте</small>
            )}
          </span>
        )
      })}
    </span>
  )
}

export function MessageWords({
  text,
  attachments,
}: {
  text: string
  attachments?: MessageAttachmentSummary[]
}) {
  return (
    <>
      {text.trim() ? (
        <span className="cs-words">{text}</span>
      ) : (
        <span className="cs-notext">
          {attachments?.length ? 'Реплика без текста' : '(сообщение без текста)'}
        </span>
      )}
      <MessageAttachments items={attachments} />
    </>
  )
}
