import type { ReplyActivityDay } from '../../api/types'

export type FlowUnit = 'day' | 'week' | 'month'

/** One bar. `startDay`/`endDay` are UTC epoch days, `endDay` exclusive. */
export type FlowBucket = {
  startDay: number
  endDay: number
  answered: number
  unanswered: number
  outcomeUnknown: number
  unresolvedSender: number
  firstMessageId: string | null
}

/** Visible part of the archive in UTC epoch days, `to` exclusive. */
export type FlowWindow = { from: number; to: number }

export const MIN_BAR_PITCH_PX = 4
export const MIN_WINDOW_DAYS = 14
const DAY_MS = 86_400_000

export function toEpochDay(iso: string): number {
  return Date.parse(`${iso.slice(0, 10)}T00:00:00Z`) / DAY_MS
}

/** Exact moment as a fractional epoch day; a period boundary may fall inside a day. */
export function toEpochPosition(iso: string): number {
  return Date.parse(iso) / DAY_MS
}

export function fromEpochDay(day: number): Date {
  return new Date(day * DAY_MS)
}

export function archiveWindow(days: ReplyActivityDay[]): FlowWindow {
  if (days.length === 0) return { from: 0, to: 0 }
  return { from: toEpochDay(days[0].date), to: toEpochDay(days[days.length - 1].date) + 1 }
}

/** Coarsest unit is chosen only when finer bars would be thinner than MIN_BAR_PITCH_PX. */
export function chooseUnit(spanDays: number, plotWidthPx: number): FlowUnit {
  const maxBars = Math.max(1, Math.floor(plotWidthPx / MIN_BAR_PITCH_PX))
  if (spanDays <= maxBars) return 'day'
  return Math.ceil(spanDays / 7) + 1 <= maxBars ? 'week' : 'month'
}

function unitStart(day: number, unit: FlowUnit): number {
  if (unit === 'day') return day
  if (unit === 'week') return day - ((((day + 3) % 7) + 7) % 7) // Monday
  const date = fromEpochDay(day)
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), 1) / DAY_MS
}

function nextUnitStart(start: number, unit: FlowUnit): number {
  if (unit === 'day') return start + 1
  if (unit === 'week') return start + 7
  const date = fromEpochDay(start)
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1) / DAY_MS
}

/** Continuous bars over the whole archive: periods without messages stay in, with zero counts. */
export function buildBuckets(days: ReplyActivityDay[], unit: FlowUnit): FlowBucket[] {
  if (days.length === 0) return []
  const { from, to } = archiveWindow(days)
  const buckets: FlowBucket[] = []
  const byStart = new Map<number, FlowBucket>()
  for (let start = unitStart(from, unit); start < to; start = nextUnitStart(start, unit)) {
    const bucket: FlowBucket = {
      startDay: start,
      endDay: nextUnitStart(start, unit),
      answered: 0,
      unanswered: 0,
      outcomeUnknown: 0,
      unresolvedSender: 0,
      firstMessageId: null,
    }
    byStart.set(start, bucket)
    buckets.push(bucket)
  }
  for (const day of days) {
    const bucket = byStart.get(unitStart(toEpochDay(day.date), unit))
    if (!bucket) continue
    bucket.answered += day.answered
    bucket.unanswered += day.unanswered
    bucket.outcomeUnknown += day.outcome_unknown
    bucket.unresolvedSender += day.unresolved_sender
    bucket.firstMessageId ??= day.first_message_id
  }
  return buckets
}

export function bucketTotal(bucket: FlowBucket): number {
  return (
    bucket.answered + bucket.unanswered + bucket.outcomeUnknown + bucket.unresolvedSender
  )
}

/** Where the period boundary cuts the bars: bar index and share of its width, or null. */
export function locateSplit(
  buckets: FlowBucket[],
  split: number | null,
): { index: number; share: number } | null {
  if (split === null) return null
  const index = buckets.findIndex((b) => split >= b.startDay && split < b.endDay)
  if (index < 0) return null
  const { startDay, endDay } = buckets[index]
  return { index, share: (split - startDay) / (endDay - startDay) }
}

/** Move or resize the window; the result always lies inside the archive. */
export function placeWindow(archive: FlowWindow, from: number, span: number): FlowWindow {
  const total = archive.to - archive.from
  const size = Math.min(total, Math.max(Math.min(MIN_WINDOW_DAYS, total), Math.round(span)))
  const start = Math.min(archive.to - size, Math.max(archive.from, Math.round(from)))
  return { from: start, to: start + size }
}

/** Zoom so that `anchorDay` keeps its relative place on screen. */
export function zoomWindow(
  archive: FlowWindow,
  view: FlowWindow,
  factor: number,
  anchorDay: number,
): FlowWindow {
  const span = view.to - view.from
  const ratio = span > 0 ? Math.min(1, Math.max(0, (anchorDay - view.from) / span)) : 0
  return placeWindow(archive, anchorDay - span * factor * ratio, span * factor)
}

/** Shift the window by the least amount that shows the whole bucket. */
export function revealBucket(
  archive: FlowWindow,
  view: FlowWindow,
  bucket: FlowBucket,
): FlowWindow {
  const span = view.to - view.from
  if (bucket.startDay < view.from) return placeWindow(archive, bucket.startDay, span)
  if (bucket.endDay > view.to) return placeWindow(archive, bucket.endDay - span, span)
  return view
}

const utcFormat = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat('ru-RU', { timeZone: 'UTC', ...options })
const dayLong = utcFormat({ day: 'numeric', month: 'long', year: 'numeric' })
const dayShort = utcFormat({ day: 'numeric', month: 'short' })
const monthLong = utcFormat({ month: 'long', year: 'numeric' })
const monthShort = utcFormat({ month: 'short' })

export function formatDay(day: number): string {
  return dayLong.format(fromEpochDay(day))
}

export function bucketLabel(bucket: FlowBucket, unit: FlowUnit): string {
  if (unit === 'day') return formatDay(bucket.startDay)
  if (unit === 'month') return monthLong.format(fromEpochDay(bucket.startDay))
  return `${formatDay(bucket.startDay)} — ${formatDay(bucket.endDay - 1)}`
}

export function axisLabel(bucket: FlowBucket, unit: FlowUnit): string {
  return (unit === 'month' ? monthShort : dayShort).format(fromEpochDay(bucket.startDay))
}

export function bucketSummary(bucket: FlowBucket): string {
  const count = (value: number) => value.toLocaleString('ru-RU')
  const total = bucketTotal(bucket)
  if (total === 0) return 'в архиве нет сообщений'
  const parts = [
    `сообщений ${count(total)}`,
    `ответ есть у ${count(bucket.answered)}`,
    `ответа нет у ${count(bucket.unanswered)}`,
  ]
  if (bucket.outcomeUnknown > 0) parts.push(`неизвестно ${count(bucket.outcomeUnknown)}`)
  if (bucket.unresolvedSender > 0) {
    parts.push(`автор не установлен у ${count(bucket.unresolvedSender)}`)
  }
  return parts.join(', ')
}
