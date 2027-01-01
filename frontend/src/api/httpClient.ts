/** Shared JSON HTTP helpers for tone, profile, and lab clients.
 *
 * Reads the response body once, then parses FastAPI `detail` payloads.
 * Callers keep their own Russian error mappers and request guards.
 */

export type FastApiDetailFormatOptions = {
  /** When true, blank/whitespace-only strings are treated as missing. */
  trimStrings?: boolean
}

export function formatFastApiDetail(
  detail: unknown,
  options?: FastApiDetailFormatOptions,
): string | null {
  const trimStrings = options?.trimStrings ?? false
  if (typeof detail === 'string') {
    if (trimStrings ? detail.trim() : detail) return detail
    return null
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const formatted = detail
      .map((item) => {
        if (!item || typeof item !== 'object') return ''
        const row = item as { loc?: Array<string | number>; msg?: string }
        const loc = Array.isArray(row.loc) ? row.loc.join('.') : ''
        const msg = typeof row.msg === 'string' ? row.msg : ''
        return loc && msg ? `${loc}: ${msg}` : msg || loc
      })
      .filter(Boolean)
      .join('; ')
    return formatted || null
  }
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const message = (detail as { message?: unknown }).message
    if (typeof message === 'string' && (trimStrings ? message.trim() : message)) {
      return message
    }
  }
  return null
}

export async function readErrorMessage(
  response: Response,
  options?: FastApiDetailFormatOptions,
): Promise<string> {
  const fallback = `HTTP ${response.status}`
  const text = await response.text()
  if (!text) return fallback
  try {
    const parsed = JSON.parse(text) as { detail?: unknown }
    return formatFastApiDetail(parsed.detail, options) ?? text
  } catch {
    return text
  }
}

export async function requestJson<T>(
  url: string,
  init?: RequestInit,
  options?: FastApiDetailFormatOptions,
): Promise<T> {
  const headers = new Headers(init?.headers)
  if (typeof init?.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(url, init ? { ...init, headers } : undefined)
  const text = await response.text()
  if (!response.ok) {
    const fallback = `HTTP ${response.status}`
    if (!text) throw new Error(fallback)
    try {
      const parsed = JSON.parse(text) as { detail?: unknown }
      throw new Error(formatFastApiDetail(parsed.detail, options) ?? text)
    } catch (error) {
      if (error instanceof SyntaxError) throw new Error(text)
      throw error
    }
  }
  if (!text) {
    throw new Error(`HTTP ${response.status}`)
  }
  return JSON.parse(text) as T
}
