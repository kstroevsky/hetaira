import { gapRu, latencyRu } from './formatRu'
import { pluralRu } from './pluralRu'

export type WaitPoint = { minutes: number; replies: number }

const waitRu = (minutes: number) =>
  minutes >= 2880 ? gapRu(minutes / 60) : latencyRu(minutes * 60)

/** «3–5 минут»: the shortest span that holds at least nine replies out of ten. */
export function mostRepliesSpan(points: WaitPoint[]) {
  const total = points.reduce((sum, point) => sum + point.replies, 0)
  if (!total) return null
  let best: { from: number; to: number; count: number } | null = null
  for (let start = 0; start < points.length; start += 1) {
    let count = 0
    for (let end = start; end < points.length; end += 1) {
      count += points[end].replies
      if (count < total * 0.9) continue
      const width = points[end].minutes - points[start].minutes
      if (!best || width < best.to - best.from) {
        best = { from: points[start].minutes, to: points[end].minutes, count }
      }
      break
    }
  }
  if (!best) return null
  const whole = Number.isInteger(best.from) && Number.isInteger(best.to) && best.to < 60
  const text =
    best.from === best.to
      ? waitRu(best.from)
      : whole
        ? `${best.from}–${best.to} ${pluralRu(best.to, 'минуту', 'минуты', 'минут')}`
        : `время от ${waitRu(best.from)} до ${waitRu(best.to)}`
  return { text, count: best.count, total }
}
