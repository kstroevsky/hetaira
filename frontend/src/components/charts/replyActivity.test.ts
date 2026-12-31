import { describe, expect, it } from 'vitest'

import type { ReplyActivityDay } from '../../api/types'
import {
  archiveWindow,
  bucketLabel,
  bucketSummary,
  bucketTotal,
  buildBuckets,
  chooseUnit,
  fromEpochDay,
  locateSplit,
  placeWindow,
  revealBucket,
  toEpochPosition,
  zoomWindow,
  type FlowUnit,
} from './replyActivity'

const day = (date: string, answered = 1, unanswered = 0): ReplyActivityDay => ({
  date,
  answered,
  unanswered,
  outcome_unknown: 0,
  unresolved_sender: 0,
  first_message_id: `m-${date}`,
})
const iso = (epochDay: number) => fromEpochDay(epochDay).toISOString().slice(0, 10)
const DAYS = [day('2024-02-27'), day('2024-03-01', 2, 3), day('2024-12-31'), day('2025-01-01')]

describe('reply activity buckets', () => {
  it('keeps silent days, including the leap day, as empty bars', () => {
    const buckets = buildBuckets(DAYS, 'day')
    expect(buckets).toHaveLength(310)
    expect(buckets.slice(0, 4).map(bucketTotal)).toEqual([1, 0, 0, 5])
    expect(iso(buckets[2].startDay)).toBe('2024-02-29')
    expect(buckets[1].firstMessageId).toBeNull()
    expect(bucketSummary(buckets[1])).toBe('в архиве нет сообщений')
  })

  it.each<FlowUnit>(['day', 'week', 'month'])('neither loses nor doubles messages by %s', (unit) => {
    const buckets = buildBuckets(DAYS, unit)
    expect(buckets.reduce((sum, b) => sum + bucketTotal(b), 0)).toBe(8)
    buckets.slice(1).forEach((b, i) => expect(b.startDay).toBe(buckets[i].endDay))
  })

  it('starts weeks on Monday and joins the turn of the year into one week', () => {
    const buckets = buildBuckets(DAYS, 'week')
    expect(buckets.every((b) => fromEpochDay(b.startDay).getUTCDay() === 1)).toBe(true)
    expect(bucketTotal(buckets[buckets.length - 1])).toBe(2)
    expect(buckets[buckets.length - 1].firstMessageId).toBe('m-2024-12-31')
    expect(iso(buildBuckets([day('1969-12-28')], 'week')[0].startDay)).toBe('1969-12-22')
  })

  it('picks a coarser unit only when bars would get too thin', () => {
    expect(chooseUnit(266, 1066)).toBe('day')
    expect(chooseUnit(267, 1066)).toBe('week')
    expect(chooseUnit(3650, 1066)).toBe('month')
  })

  it('reaches both ends of the archive and returns to the whole of it', () => {
    const archive = archiveWindow(DAYS)
    let view = archive
    for (let i = 0; i < 20; i += 1) view = zoomWindow(archive, view, 0.6, archive.from)
    expect([view.from, view.to - view.from]).toEqual([archive.from, 14])
    view = archive
    for (let i = 0; i < 20; i += 1) view = zoomWindow(archive, view, 0.6, archive.to - 1)
    expect(view.to).toBe(archive.to)
    for (let i = 0; i < 20; i += 1) view = zoomWindow(archive, view, 1 / 0.6, view.from + 3)
    expect(view).toEqual(archive)
  })

  it('moves the window only as far as needed to show a bar', () => {
    const archive = archiveWindow(DAYS)
    const buckets = buildBuckets(DAYS, 'day')
    let view = placeWindow(archive, archive.from, 14)
    expect(revealBucket(archive, view, buckets[5])).toBe(view)
    view = revealBucket(archive, view, buckets[100])
    expect(view.to).toBe(buckets[100].endDay)
    view = revealBucket(archive, view, buckets[50])
    expect(view.from).toBe(buckets[50].startDay)
  })

  it('places the period boundary inside its day, week or nowhere', () => {
    const at = (iso: string, unit: FlowUnit) =>
      locateSplit(buildBuckets(DAYS, unit), toEpochPosition(iso))
    expect(at('2024-02-28T00:00:00+00:00', 'day')).toEqual({ index: 1, share: 0 })
    expect(at('2024-02-28T12:00:00+00:00', 'day')).toEqual({ index: 1, share: 0.5 })
    expect(at('2024-02-29T12:00:00+00:00', 'week')).toEqual({ index: 0, share: 0.5 })
    expect(at('2023-01-01T00:00:00+00:00', 'day')).toBeNull()
    expect(locateSplit(buildBuckets(DAYS, 'day'), null)).toBeNull()
  })

  it('handles an empty archive and a single day', () => {
    expect(buildBuckets([], 'day')).toEqual([])
    const one = [day('2024-05-05')]
    const archive = archiveWindow(one)
    expect(zoomWindow(archive, archive, 0.6, archive.from)).toEqual(archive)
    expect(bucketLabel(buildBuckets(one, 'day')[0], 'day')).toBe('5 мая 2024 г.')
  })
})
