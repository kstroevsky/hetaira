import { pluralRu } from './pluralRu'

const whole = new Intl.NumberFormat('ru-RU')
const upToOne = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 })
const exactlyOne = new Intl.NumberFormat('ru-RU', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})

const missing = (value: number | null | undefined): value is null | undefined =>
  value === null || value === undefined || Number.isNaN(value)

export function intRu(value: number): string {
  return whole.format(value)
}

/** «4 реплики» */
export function countRu(n: number, one: string, few: string, many: string): string {
  return `${whole.format(n)} ${pluralRu(n, one, few, many)}`
}

/** «340 Б», «12,4 КБ», «3 МБ» */
export function sizeRu(bytes: number): string {
  const units = ['Б', 'КБ', 'МБ', 'ГБ']
  const step = bytes > 0 ? Math.min(3, Math.floor(Math.log(bytes) / Math.log(1024))) : 0
  return `${upToOne.format(bytes / 1024 ** step)}\u00a0${units[step]}`
}

/** 0..100 → «86,7 %» */
export function pctRu(value: number | null | undefined): string {
  return missing(value) ? '—' : `${upToOne.format(value)}\u00a0%`
}

/** 0..100 → «50,0 %»: for pairs of numbers that are compared with each other. */
export function pctFixedRu(value: number | null | undefined): string {
  return missing(value) ? '—' : `${exactlyOne.format(value)}\u00a0%`
}

/** 0..1 → «86,7 %» */
export function shareRu(value: number | null | undefined): string {
  return missing(value) ? '—' : pctRu(value * 100)
}

/** 0..100 bounds → «85,7–92,9 %», one number when both print the same. */
export function pctRangeRu(low: number | null, high: number | null): string {
  if (missing(low)) return '—'
  if (missing(high) || upToOne.format(low) === upToOne.format(high)) return pctRu(low)
  return `${upToOne.format(low)}–${upToOne.format(high)}\u00a0%`
}

/** «−14,3 п.п.» */
export function ppRu(value: number | null | undefined, unit = true): string {
  if (missing(value)) return '—'
  const sign = Math.abs(value) < 0.05 ? '' : value < 0 ? '−' : '+'
  return `${sign}${exactlyOne.format(Math.abs(value))}${unit ? '\u00a0п.п.' : ''}`
}

/** «3 мин», «2,5 ч»; a dash when nothing was measured. */
export function latencyRu(seconds: number | null): string {
  if (missing(seconds)) return '—'
  if (seconds < 60) return `${Math.round(seconds)} с`
  if (seconds < 3600) return `${Math.round(seconds / 60)} мин`
  return `${upToOne.format(seconds / 3600)} ч`
}

/** «69 дн.», «5 ч» */
export function gapRu(hours: number | null): string {
  if (missing(hours)) return ''
  return hours >= 48 ? `${Math.round(hours / 24)} дн.` : `${upToOne.format(hours)} ч`
}

/** «через 69 дней», «через 8 минут» */
export function afterGapRu(hours: number | null): string {
  if (missing(hours)) return ''
  if (hours < 1) {
    return `через ${countRu(Math.max(1, Math.round(hours * 60)), 'минуту', 'минуты', 'минут')}`
  }
  if (hours < 48) return `через ${countRu(Math.round(hours), 'час', 'часа', 'часов')}`
  return `через ${countRu(Math.round(hours / 24), 'день', 'дня', 'дней')}`
}

function formatDate(iso: string | null | undefined, options: Intl.DateTimeFormatOptions): string {
  if (!iso) return '—'
  /* The API sends UTC times without a zone; a browser would read those as local time. */
  const date = new Date(/T[\d:.]+$/.test(iso) ? `${iso}Z` : iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat('ru-RU', { ...options, timeZone: 'UTC' }).format(date)
}

const DATE: Intl.DateTimeFormatOptions = { day: '2-digit', month: '2-digit', year: 'numeric' }
const TIME: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit' }

/** Dates are UTC, like every other date of a snapshot. */
export const dateRu = (iso: string | null | undefined) => formatDate(iso, DATE)
export const timeRu = (iso: string | null | undefined) => formatDate(iso, TIME)
export const dateTimeRu = (iso: string | null | undefined) => formatDate(iso, { ...DATE, ...TIME })
/** «10 ноября» */
export const dayRu = (iso: string | null | undefined) =>
  formatDate(iso, { day: 'numeric', month: 'long' })
/** «10 нояб.» */
export const dayShortRu = (iso: string | null | undefined) =>
  formatDate(iso, { day: 'numeric', month: 'short' })
/** «10 ноября 2024» */
export const dayYearRu = (iso: string | null | undefined) =>
  formatDate(iso, { day: 'numeric', month: 'long', year: 'numeric' }).replace(/\s*г\.$/, '')

/** « с ноября 2024 по май 2025», « за май 2025» */
export function monthSpanRu(from: string | null, to: string | null): string {
  if (!from || !to) return ''
  const start = new Date(from)
  const end = new Date(to)
  const month = (date: Date, genitive: boolean) =>
    new Intl.DateTimeFormat('ru-RU', {
      ...(genitive ? { day: 'numeric' } : {}),
      month: 'long',
      timeZone: 'UTC',
    })
      .format(date)
      .replace(/^\d+\s/, '')
  const last = `${month(end, false)} ${end.getUTCFullYear()}`
  return from.slice(0, 7) === to.slice(0, 7)
    ? ` за ${last}`
    : ` с ${month(start, true)} ${start.getUTCFullYear()} по ${last}`
}

/** Cuts at a word boundary. */
export function excerptRu(text: string, limit: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  if (flat.length <= limit) return flat
  const cut = flat.slice(0, limit)
  const space = cut.lastIndexOf(' ')
  return `${cut.slice(0, space > limit / 2 ? space : limit).replace(/[\s,.;:–—-]+$/, '')}…`
}
