export type SourceDeepLink = {
  corpusId: string
  snapshotId: string
  messageId: string
  revisionId?: string
  startCodepoint?: number
  endCodepoint?: number
  spanHash?: string
  invalidSpanReason?: string
}

function parseNonNegativeInt(raw: string | null): number | undefined {
  if (raw === null || !/^\d+$/.test(raw)) return undefined
  const value = Number.parseInt(raw, 10)
  return Number.isSafeInteger(value) && value >= 0 ? value : undefined
}

const SHA256_HEX_RE = /^[0-9a-f]{64}$/

export function readSourceDeepLinkFromLocation(): SourceDeepLink | null {
  try {
    const params = new URLSearchParams(window.location.search)
    const corpusId = params.get('corpus')?.trim() ?? ''
    const snapshotId = params.get('snapshot')?.trim() ?? ''
    const messageId = params.get('message')?.trim() ?? ''
    if (!corpusId || !snapshotId || !messageId) return null

    const revisionId = params.get('revision')?.trim() || undefined
    const rawStart = params.get('start')
    const rawEnd = params.get('end')
    const rawSpanHash = params.get('span_hash')
    const hasAnySpanParam = rawStart !== null || rawEnd !== null || rawSpanHash !== null

    if (!hasAnySpanParam) {
      return { corpusId, snapshotId, messageId, revisionId }
    }

    const startCodepoint = parseNonNegativeInt(rawStart)
    const endCodepoint = parseNonNegativeInt(rawEnd)
    const spanHash = rawSpanHash?.trim() || undefined

    // Refuse malformed, partial, inverted, or orphan-hash span links instead of stripping them.
    if (rawStart === null || rawEnd === null) {
      return {
        corpusId,
        snapshotId,
        messageId,
        revisionId,
        invalidSpanReason:
          'В точной ссылке указан неполный диапазон фрагмента (требуются start и end).',
      }
    }
    if (
      startCodepoint === undefined ||
      endCodepoint === undefined ||
      endCodepoint <= startCodepoint
    ) {
      return {
        corpusId,
        snapshotId,
        messageId,
        revisionId,
        invalidSpanReason:
          'В точной ссылке указаны некорректные координаты фрагмента (start/end).',
      }
    }
    if (rawSpanHash !== null && (!spanHash || !SHA256_HEX_RE.test(spanHash))) {
      return {
        corpusId,
        snapshotId,
        messageId,
        revisionId,
        startCodepoint,
        endCodepoint,
        invalidSpanReason:
          'В точной ссылке указан некорректный SHA-256 хэш фрагмента (span_hash).',
      }
    }

    return {
      corpusId,
      snapshotId,
      messageId,
      revisionId,
      startCodepoint,
      endCodepoint,
      ...(spanHash ? { spanHash } : {}),
    }
  } catch {
    return null
  }
}

export function buildSourceDeepLinkHref(
  link: SourceDeepLink,
  options?: { includeSearchRef?: boolean },
): string {
  const url = new URL(window.location.href)
  url.searchParams.delete('q')
  url.searchParams.delete('query')
  if (!options?.includeSearchRef) {
    // Shareable links must never leak session-local search_ref parameters.
    url.searchParams.delete('search_ref')
  }
  url.searchParams.set('corpus', link.corpusId)
  url.searchParams.set('snapshot', link.snapshotId)
  url.searchParams.set('message', link.messageId)
  if (link.revisionId) {
    url.searchParams.set('revision', link.revisionId)
  } else {
    url.searchParams.delete('revision')
  }
  if (
    link.startCodepoint !== undefined &&
    link.endCodepoint !== undefined &&
    link.endCodepoint > link.startCodepoint
  ) {
    url.searchParams.set('start', String(link.startCodepoint))
    url.searchParams.set('end', String(link.endCodepoint))
    if (link.spanHash) {
      url.searchParams.set('span_hash', link.spanHash)
    } else {
      url.searchParams.delete('span_hash')
    }
  } else {
    url.searchParams.delete('start')
    url.searchParams.delete('end')
    url.searchParams.delete('span_hash')
  }
  return `${url.pathname}${url.search}${url.hash}`
}

export function writeSourceDeepLinkToHistory(
  link: SourceDeepLink | null,
  replace = false,
): void {
  try {
    let nextUrl: string
    if (link) {
      nextUrl = buildSourceDeepLinkHref(link, { includeSearchRef: true })
    } else {
      const url = new URL(window.location.href)
      url.searchParams.delete('q')
      url.searchParams.delete('query')
      url.searchParams.delete('corpus')
      url.searchParams.delete('snapshot')
      url.searchParams.delete('message')
      url.searchParams.delete('revision')
      url.searchParams.delete('start')
      url.searchParams.delete('end')
      url.searchParams.delete('span_hash')
      nextUrl = `${url.pathname}${url.search}${url.hash}`
    }
    if (replace) {
      window.history.replaceState({ sourceLink: link }, '', nextUrl)
    } else {
      window.history.pushState({ sourceLink: link }, '', nextUrl)
    }
  } catch {
    // Ignore history API restrictions in non-browser environments.
  }
}

export function pushSearchRefClearingDeepLink(refId: string, replace = false): void {
  try {
    const url = new URL(window.location.href)
    url.searchParams.delete('q')
    url.searchParams.delete('query')
    url.searchParams.delete('corpus')
    url.searchParams.delete('snapshot')
    url.searchParams.delete('message')
    url.searchParams.delete('revision')
    url.searchParams.delete('start')
    url.searchParams.delete('end')
    url.searchParams.delete('span_hash')
    url.searchParams.set('search_ref', refId)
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
