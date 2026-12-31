/** Horizontal placement of a reply score: one column per message, a wider step between sessions. */

export const SESSION_GAP_MS = 8 * 60 * 60 * 1000
const BREAK_WIDTH = 14
/** Breaks never take more than this share of the plot, however many sessions there are. */
const BREAK_SHARE = 0.25
const LABEL_WIDTH = 96

const MONTHS_GEN = [
  'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
  'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
]

export type SessionBreak = {
  /** Where the dividing line goes. */
  x: number
  labelX: number
  /** Empty when the date would run into the previous one. */
  label: string
}

export function scoreDate(ts: number, withYear = false): string {
  const d = new Date(ts)
  const month = MONTHS_GEN[d.getUTCMonth()]
  return withYear
    ? `${d.getUTCDate()} ${month.slice(0, 3)} ${d.getUTCFullYear()}`
    : `${d.getUTCDate()} ${month}`
}

/** `times` must be in ascending order. */
export function layoutScore(times: number[], left: number, right: number) {
  const starts = times.map((ts, i) => i === 0 || ts - times[i - 1] > SESSION_GAP_MS)
  const sessions = starts.filter(Boolean).length
  const gap =
    sessions > 1 ? Math.min(BREAK_WIDTH, ((right - left) * BREAK_SHARE) / (sessions - 1)) : 0
  const step = (right - left - gap * Math.max(0, sessions - 1)) / Math.max(1, times.length)
  const withYear =
    times.length > 0 &&
    new Date(times[0]).getUTCFullYear() !== new Date(times[times.length - 1]).getUTCFullYear()

  const x: number[] = []
  const breaks: SessionBreak[] = []
  let cursor = left
  let labelEnd = left
  let lastDate = ''
  times.forEach((ts, i) => {
    if (starts[i]) {
      if (i > 0) cursor += gap
      const labelX = Math.min(cursor, right - LABEL_WIDTH)
      const date = scoreDate(ts, withYear)
      // Two sessions of one day share the first label.
      const fits = labelX >= labelEnd && date !== lastDate
      if (fits) {
        labelEnd = labelX + LABEL_WIDTH
        lastDate = date
      }
      breaks.push({ x: cursor, labelX, label: fits ? date : '' })
    }
    x.push(cursor + step / 2)
    cursor += step
  })
  return { x, breaks }
}
