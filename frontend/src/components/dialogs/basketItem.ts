import type { EvidenceBasketItem, MessageItem } from '../../api/types'

export function basketItemKey(
  item: Pick<EvidenceBasketItem, 'snapshot_id' | 'message_id' | 'revision_id'>,
): string {
  return `${item.snapshot_id}:${item.message_id}:${item.revision_id}`
}

/** «№ 30» when the message is loaded, otherwise its internal id. */
export function basketItemName(
  item: Pick<EvidenceBasketItem, 'message_id'>,
  messages: MessageItem[] | undefined,
): string {
  const found = messages?.find((message) => message.id === item.message_id)
  return found ? `№ ${found.external_id}` : item.message_id
}
