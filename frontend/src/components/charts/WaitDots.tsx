import { countRu } from '../ui/formatRu'
import type { WaitPoint } from '../ui/waitSpan'

const BY_MINUTE_LIMIT = 12
/** Two dots in a row, four in the unanswered column: no column is taller than this. */
const ROWS = 15
/** Wider waits than a dozen minutes share a column. The last bound is open. */
const BINS: Array<[number, string]> = [
  [1, 'до 1 мин'],
  [5, '1–5 мин'],
  [15, '5–15 мин'],
  [60, '15–60 мин'],
  [360, '1–6 ч'],
  [1440, '6–24 ч'],
  [Infinity, 'дольше'],
]

function niceUnit(raw: number) {
  if (raw <= 1) return 1
  const power = 10 ** Math.floor(Math.log10(raw))
  return [1, 2, 5, 10].map((step) => step * power).find((step) => step >= raw) ?? raw
}

/** One dot is one message (or a stated round number of them): filled = answered, hollow = not. */
export function WaitDots({ points, unanswered }: { points: WaitPoint[]; unanswered: number }) {
  const last = Math.max(0, ...points.map((point) => point.minutes))
  const byMinute = last <= BY_MINUTE_LIMIT
  const columns = byMinute
    ? Array.from({ length: Math.round(last) + 1 }, (_, minute) => ({
        name: String(minute),
        count: points
          .filter((point) => Math.round(point.minutes) === minute)
          .reduce((sum, point) => sum + point.replies, 0),
      }))
    : BINS.map(([upTo, name], index) => ({
        name,
        count: points
          .filter((p) => p.minutes < upTo && p.minutes >= (index ? BINS[index - 1][0] : 0))
          .reduce((sum, point) => sum + point.replies, 0),
      }))
  const unit = niceUnit(
    Math.max(...columns.map((column) => column.count / (ROWS * 2)), unanswered / (ROWS * 4)),
  )
  const dots = (count: number) =>
    Array.from({ length: Math.ceil(count / unit) }, (_, i) => <i key={i} />)
  const told = columns
    .filter((column) => column.count)
    .map((column) => `${column.name}${byMinute ? ' мин' : ''}: ${column.count}`)
  return (
    <div>
      <div
        className={`wd${byMinute ? '' : ' wide'}`}
        role="img"
        aria-label={`Через сколько пришёл первый ответ. ${told.join(', ')}. Без ответа: ${unanswered}`}
      >
        {columns.map((column) => (
          <div key={column.name}>
            <b>{column.count || ''}</b>
            <div>{dots(column.count)}</div>
            <span>{column.name}</span>
          </div>
        ))}
        <div className="none">
          <b>{unanswered}</b>
          <div>{dots(unanswered)}</div>
          <span>ответа нет</span>
        </div>
      </div>
      <p className="ov-note wd-axis">
        {byMinute ? 'Минут до первого ответа' : 'Сколько ждали первого ответа'}
        {unit > 1 ? `. Кружок — ${countRu(unit, 'реплика', 'реплики', 'реплик')}` : ''}
      </p>
    </div>
  )
}
