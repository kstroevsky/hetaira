import { BookMarked, GitBranch, Layers } from 'lucide-react'

import type { EvidenceBasketItem } from '../api/types'

type EvidenceBasketTrayProps = {
  items: EvidenceBasketItem[]
  onOpenComposer: () => void
  onOpenThreadComposer: () => void
}

function pluralizeReplies(count: number): string {
  const mod10 = count % 10
  const mod100 = count % 100
  if (mod10 === 1 && mod100 !== 11) return `${count} реплика`
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} реплики`
  return `${count} реплик`
}

export function EvidenceBasketTray({
  items,
  onOpenComposer,
  onOpenThreadComposer,
}: EvidenceBasketTrayProps) {
  if (items.length === 0) return null

  const previewItems = items.slice(0, 2)
  const hiddenCount = Math.max(items.length - previewItems.length, 0)

  return (
    <div className="evidence-tray" role="region" aria-label="Корзина доказательств">
      <div className="evidence-tray-count">
        <Layers aria-hidden="true" size={16} />
        <strong>{pluralizeReplies(items.length)}</strong>
      </div>
      <div className="evidence-tray-excerpts">
        {previewItems.map((item) => (
          <span
            key={`${item.snapshot_id}:${item.message_id}:${item.revision_id}`}
            title={item.excerpt}
          >
            {item.sender_name ? `${item.sender_name}: ` : ''}
            {item.excerpt}
          </span>
        ))}
        {hiddenCount > 0 ? <span>+{hiddenCount} ещё</span> : null}
      </div>
      <div className="evidence-tray-actions">
        <button
          type="button"
          className="evidence-tray-btn"
          onClick={onOpenThreadComposer}
        >
          <GitBranch aria-hidden="true" size={13} /> Собрать ветку спора
        </button>
        <button
          type="button"
          className="evidence-tray-btn primary"
          aria-label={`Корзина доказательств (${items.length}) · Собрать исследование`}
          onClick={onOpenComposer}
        >
          <BookMarked aria-hidden="true" size={13} /> Собрать исследование
        </button>
      </div>
    </div>
  )
}
