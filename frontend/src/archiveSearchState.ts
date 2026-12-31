import type {
  ArchiveSearchHit,
  ArchiveSearchMatchSpan,
  ArchiveSearchMode,
  ArchiveSearchResponse,
} from './api/types'

export type ArchiveSearchFilterDraft = {
  mode: ArchiveSearchMode
  participantId: string
  conversationId: string
  dateFrom: string
  dateToExclusive: string
}

export const DEFAULT_ARCHIVE_SEARCH_FILTERS: ArchiveSearchFilterDraft = {
  mode: 'lexical',
  participantId: '',
  conversationId: '',
  dateFrom: '',
  dateToExclusive: '',
}

export type ArchiveSearchSessionRecord = {
  refId: string
  corpusId: string
  snapshotId: string | null
  query: string
  filters: ArchiveSearchFilterDraft
  hits: ArchiveSearchHit[]
  response: ArchiveSearchResponse | null
  pageCount: number
  selectedMessageId: string
  selectedRevisionId: string
}

const STORAGE_PREFIX = 'hetaira:archive-search-ref:'
const MAX_STORED_REFS = 32
const memoryStore = new Map<string, ArchiveSearchSessionRecord>()
const refOrder: string[] = []
let refSequence = 0

export function createOpaqueSearchRef(): string {
  refSequence += 1
  const randomPart = Math.random().toString(36).slice(2, 8)
  return `sr-${refSequence}-${randomPart}`
}

export function saveSearchSessionRecord(record: ArchiveSearchSessionRecord): void {
  memoryStore.set(record.refId, record)
  const existingIdx = refOrder.indexOf(record.refId)
  if (existingIdx !== -1) refOrder.splice(existingIdx, 1)
  refOrder.push(record.refId)
  while (refOrder.length > MAX_STORED_REFS) {
    const oldest = refOrder.shift()
    if (oldest) {
      memoryStore.delete(oldest)
      try {
        window.sessionStorage.removeItem(`${STORAGE_PREFIX}${oldest}`)
      } catch {
        // Ignore unavailable sessionStorage.
      }
    }
  }
  try {
    window.sessionStorage.setItem(`${STORAGE_PREFIX}${record.refId}`, JSON.stringify(record))
  } catch {
    // Keep memory fallback when sessionStorage quota is unavailable.
  }
}

export function loadSearchSessionRecord(refId: string): ArchiveSearchSessionRecord | null {
  const cached = memoryStore.get(refId)
  if (cached) return cached
  try {
    const raw = window.sessionStorage.getItem(`${STORAGE_PREFIX}${refId}`)
    if (!raw) return null
    const parsed = JSON.parse(raw) as ArchiveSearchSessionRecord
    if (parsed && typeof parsed.refId === 'string') {
      memoryStore.set(refId, parsed)
      return parsed
    }
  } catch {
    return null
  }
  return null
}

export function clearSearchSessionRecords(): void {
  for (const key of refOrder) {
    try {
      window.sessionStorage.removeItem(`${STORAGE_PREFIX}${key}`)
    } catch {
      // Ignore unavailable sessionStorage.
    }
  }
  refOrder.length = 0
  memoryStore.clear()
}

export function readSearchRefFromLocation(): string | null {
  try {
    const params = new URLSearchParams(window.location.search)
    return params.get('search_ref')
  } catch {
    return null
  }
}

export function pushOpaqueSearchRef(refId: string | null, replace = false): void {
  try {
    const url = new URL(window.location.href)
    // Never retain any raw query parameter in browser history or URLs.
    url.searchParams.delete('q')
    url.searchParams.delete('query')
    if (refId) {
      url.searchParams.set('search_ref', refId)
    } else {
      url.searchParams.delete('search_ref')
    }
    const nextUrl = `${url.pathname}${url.search}${url.hash}`
    if (replace) {
      window.history.replaceState({ searchRef: refId }, '', nextUrl)
    } else {
      window.history.pushState({ searchRef: refId }, '', nextUrl)
    }
  } catch {
    // Ignore history API restrictions in non-browser environments.
  }
}

export function countActiveFilters(filters: ArchiveSearchFilterDraft): number {
  let count = 0
  if (filters.mode !== 'lexical') count += 1
  if (filters.participantId) count += 1
  if (filters.conversationId) count += 1
  if (filters.dateFrom) count += 1
  if (filters.dateToExclusive) count += 1
  return count
}

export function dateInputToUtcIso(value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) {
    return `${trimmed}T00:00:00Z`
  }
  const parsed = new Date(trimmed)
  if (Number.isNaN(parsed.getTime())) return null
  return parsed.toISOString()
}

export type HighlightSegment = {
  text: string
  highlighted: boolean
  key: string
}

export function buildUtf16HighlightSegments(
  text: string,
  spans: ArchiveSearchMatchSpan[],
): HighlightSegment[] {
  if (!spans.length) {
    return [{ text, highlighted: false, key: '0-plain' }]
  }
  const ordered = [...spans]
    .filter(
      (span) =>
        span.start_utf16 >= 0 &&
        span.end_utf16 > span.start_utf16 &&
        span.end_utf16 <= text.length,
    )
    .sort((a, b) => a.start_utf16 - b.start_utf16 || b.end_utf16 - a.end_utf16)

  const segments: HighlightSegment[] = []
  let cursor = 0
  for (const span of ordered) {
    if (span.start_utf16 < cursor) continue
    if (span.start_utf16 > cursor) {
      segments.push({
        text: text.slice(cursor, span.start_utf16),
        highlighted: false,
        key: `${cursor}-plain`,
      })
    }
    segments.push({
      text: text.slice(span.start_utf16, span.end_utf16),
      highlighted: true,
      key: `${span.start_utf16}-${span.end_utf16}-mark`,
    })
    cursor = span.end_utf16
  }
  if (cursor < text.length) {
    segments.push({
      text: text.slice(cursor),
      highlighted: false,
      key: `${cursor}-tail`,
    })
  }
  return segments.length ? segments : [{ text, highlighted: false, key: '0-plain' }]
}

export function deduplicateMergeHits(
  existing: ArchiveSearchHit[],
  incoming: ArchiveSearchHit[],
): ArchiveSearchHit[] {
  const seen = new Set(existing.map((hit) => `${hit.message_id}:${hit.revision_id}`))
  const merged = [...existing]
  for (const hit of incoming) {
    const key = `${hit.message_id}:${hit.revision_id}`
    if (!seen.has(key)) {
      seen.add(key)
      merged.push(hit)
    }
  }
  return merged
}
