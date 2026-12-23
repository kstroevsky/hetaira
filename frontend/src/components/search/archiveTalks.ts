import type { MessageItem } from '../../api/types'

const TALK_GAP_MS = 8 * 60 * 60 * 1000

export type ArchiveTalk<T = MessageItem> = { from: string; gapDays: number; messages: T[] }

/** Splits messages into conversations at pauses longer than eight hours. */
export function archiveTalks<T extends { sent_at: string }>(messages: T[]): ArchiveTalk<T>[] {
  const talks: ArchiveTalk<T>[] = []
  let last = Number.NaN
  for (const message of messages) {
    const time = new Date(message.sent_at).getTime()
    if (!talks.length || time - last > TALK_GAP_MS) {
      talks.push({
        from: message.sent_at,
        gapDays: talks.length ? Math.max(1, Math.round((time - last) / 86_400_000)) : 0,
        messages: [],
      })
    }
    talks[talks.length - 1].messages.push(message)
    last = time
  }
  return talks
}

/** The backend returns matched base forms, not positions, so a form is found by its stem. */
export function markWordForms(text: string, lemmas: string[]) {
  const stems = lemmas.map((lemma) =>
    lemma.length >= 6 ? lemma.slice(0, -2) : lemma.length >= 4 ? lemma.slice(0, -1) : lemma,
  )
  return text.split(/([\p{L}\p{N}]+)/u).map((part, index) => {
    const word = part.toLowerCase()
    return {
      key: index,
      text: part,
      marked:
        index % 2 === 1 &&
        stems.some((stem) => (stem.length < 3 ? word === stem : word.startsWith(stem))),
    }
  })
}
