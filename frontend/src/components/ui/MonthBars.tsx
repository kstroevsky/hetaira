import { monthName } from './monthName'

type MonthValue = { month: string; value: number }

/** The server lists only months with messages; the silent ones between them are added as null. */
function withSilentMonths(
  data: MonthValue[],
): Array<{ month: string; value: number | null }> {
  const known = new Map(data.map((item) => [item.month, item.value]))
  const months = [...known.keys()].filter((month) => /^\d{4}-\d{2}$/.test(month)).sort()
  if (months.length === 0) return data
  const result: Array<{ month: string; value: number | null }> = []
  let [year, month] = months[0].split('-').map(Number)
  for (;;) {
    const key = `${year}-${String(month).padStart(2, '0')}`
    result.push({ month: key, value: known.get(key) ?? null })
    if (key >= months[months.length - 1]) return result
    month += 1
    if (month > 12) {
      month = 1
      year += 1
    }
  }
}

/** One bar per calendar month: hatched when the archive is silent, hollow when the value is zero. */
export function MonthBars({
  data,
  label,
  format,
  silentNote,
}: {
  data: MonthValue[]
  label: string
  format: (value: number) => string
  silentNote: string
}) {
  const months = withSilentMonths(data)
  const top = Math.max(...data.map((item) => item.value), 0) || 1
  const labelled = months.length <= 14
  const every = Math.ceil(months.length / 10)
  const describe = (value: number | null) => (value === null ? 'сообщений нет' : format(value))
  return (
    <>
      <div
        className={labelled ? 'ov-months' : 'ov-months dense'}
        style={{ gridTemplateColumns: `repeat(${months.length}, minmax(0, 1fr))` }}
        role="img"
        aria-label={`${label}: ${months
          .map((item) => `${monthName(item.month)} — ${describe(item.value)}`)
          .join(', ')}`}
      >
        {months.map(({ month, value }, index) => (
          <div key={month} title={`${monthName(month)}: ${describe(value)}`}>
            {labelled ? <b>{value === null ? '' : format(value)}</b> : null}
            <i
              className={
                value === null ? 'none' : value === 0 ? 'zero' : value === top ? 'top' : undefined
              }
              style={{ height: `${value === null ? 42 : Math.max((value / top) * 130, 6)}px` }}
            />
            <span>
              {labelled || index % every === 0 ? monthName(month, 'short') : ''}
              {(labelled && (index === 0 || month.endsWith('-01'))) ||
              (!labelled && index % every === 0) ? (
                <>
                  <br />
                  {month.slice(0, 4)}
                </>
              ) : null}
            </span>
          </div>
        ))}
      </div>
      {months.some((item) => item.value === null) ? <p className="ov-note">{silentNote}</p> : null}
    </>
  )
}
