/** «2025-04» → «апрель 2025». */
export function monthName(month: string, style: 'long' | 'short' = 'long'): string {
  const date = new Date(`${month}-01T00:00:00Z`)
  if (Number.isNaN(date.getTime())) return month
  const name = new Intl.DateTimeFormat('ru-RU', { month: style, timeZone: 'UTC' }).format(date)
  return style === 'long' ? `${name} ${date.getUTCFullYear()}` : name
}
