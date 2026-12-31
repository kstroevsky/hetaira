import type { ReactNode } from 'react'

import type { EvidenceBasketItem } from '../../api/types'
import { dateTimeRu } from '../ui/formatRu'

/** A picked message: who, when, the words, and the control that takes it out. */
export function BasketQuote({
  item,
  number,
  showSnapshot,
  action,
}: {
  item: EvidenceBasketItem
  /** Empty when the message is not among the loaded ones. */
  number: string
  /** Shown when the basket mixes snapshots, to tell the copies apart. */
  showSnapshot: boolean
  action?: ReactNode
}) {
  return (
    <div className="dl-quote">
      <div>
        <p className="vw-by">
          <b>{item.sender_name}</b>
          {number ? <span>{number}</span> : null}
          {item.sent_at ? <span>{dateTimeRu(item.sent_at)}</span> : null}
          {showSnapshot ? <span>снимок {item.snapshot_id.slice(0, 8)}</span> : null}
        </p>
        <blockquote>{item.excerpt || '(сообщение без текста)'}</blockquote>
      </div>
      {action}
    </div>
  )
}

export function BasketHead({
  label,
  count,
  snapshotId,
  disabled,
  onClear,
}: {
  label: string
  count: number
  snapshotId: string
  disabled: boolean
  onClear: () => void
}) {
  return (
    <div className="dl-row">
      <h3>
        {label}: {count}
        {snapshotId ? (
          <small>
            снимок <code>{snapshotId.slice(0, 8)}</code>
          </small>
        ) : null}
      </h3>
      <button type="button" className="ov-link" disabled={disabled} onClick={onClear}>
        Очистить
      </button>
    </div>
  )
}
