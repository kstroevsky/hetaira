import { useEffect, useState } from 'react'

import type { ArchiveSearchHit, ArchiveSearchMatchSpan, ArchiveSearchResponse } from '../../api/types'
import { buildUtf16HighlightSegments } from '../../archiveSearchState'
import { countRu, dayYearRu, intRu } from '../ui/formatRu'
import { Skel, SkeletonBox } from '../ui/Skeleton'

/** Shorter words match half of the archive and cannot use its index. */
export const PREVIEW_MIN_CHARS = 3
export const PREVIEW_LIMIT = 5
const DEBOUNCE_MS = 250
const LEAD_CHARS = 32
const SNIPPET_CHARS = 150

export type SearchPreviewState = {
  /** The text these results belong to. */
  query: string
  response: ArchiveSearchResponse | null
  loading: boolean
  failed: boolean
}

const EMPTY: SearchPreviewState = { query: '', response: null, loading: false, failed: false }

/**
 * Results for the text being typed. They stay in this component's memory only: the server does not
 * store an unfinished query, and it must not reach the query cache, the address or the history.
 */
export function useSearchPreview(
  text: string,
  active: boolean,
  load: ((query: string, signal: AbortSignal) => Promise<ArchiveSearchResponse>) | undefined,
  /** Changes with the archive, the snapshot and the filters. */
  scopeKey: string,
): SearchPreviewState {
  const query = text.trim()
  const enabled = active && Boolean(load) && query.length >= PREVIEW_MIN_CHARS
  const [state, setState] = useState<SearchPreviewState & { scopeKey: string }>({
    ...EMPTY,
    scopeKey: '',
  })

  useEffect(() => {
    if (!enabled || !load) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      load(query, controller.signal)
        .then((response) => {
          if (controller.signal.aborted) return
          setState({
            query,
            response,
            loading: false,
            failed: response.status === 'unavailable',
            scopeKey,
          })
        })
        .catch(() => {
          if (controller.signal.aborted) return
          setState({ query, response: null, loading: false, failed: true, scopeKey })
        })
    }, DEBOUNCE_MS)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
    // `load` is rebuilt on every render of the page; `scopeKey` says when it really changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, query, scopeKey])

  if (!enabled) return EMPTY
  const sameScope = state.scopeKey === scopeKey
  if (sameScope && state.query === query) return state
  // Results of the previous letters stay until the new ones arrive, so the list does not blink.
  return {
    query,
    response: sameScope ? state.response : null,
    loading: true,
    failed: false,
  }
}

/** The part of a message around its first match, on whole words. */
export function previewSnippet(
  text: string,
  spans: ArchiveSearchMatchSpan[],
): { text: string; spans: ArchiveSearchMatchSpan[] } {
  const first = spans.length ? Math.min(...spans.map((span) => span.start_utf16)) : 0
  let from = Math.max(0, first - LEAD_CHARS)
  if (from > 0) {
    const space = text.slice(from, first).search(/\s/)
    from = space >= 0 ? from + space + 1 : first
  }
  let to = Math.min(text.length, from + SNIPPET_CHARS)
  // Never cut an emoji in half.
  if (to < text.length && /[\uD800-\uDBFF]/.test(text[to - 1])) to -= 1
  const lead = from > 0 ? '…' : ''
  const shift = from - lead.length
  return {
    text: `${lead}${text.slice(from, to)}${to < text.length ? '…' : ''}`,
    spans: spans
      .filter((span) => span.start_utf16 >= from && span.end_utf16 <= to)
      .map((span) => ({
        ...span,
        start_utf16: span.start_utf16 - shift,
        end_utf16: span.end_utf16 - shift,
      })),
  }
}

export const previewOptionId = (index: number) => `search-preview-${index}`

/** The window under the search field. The field keeps the focus; arrows move `activeIndex`. */
export function SearchPreview({
  state,
  activeIndex,
  onActiveIndex,
  onOpenHit,
  onShowAll,
}: {
  state: SearchPreviewState
  activeIndex: number
  onActiveIndex: (index: number) => void
  onOpenHit: (hit: ArchiveSearchHit, response: ArchiveSearchResponse) => void
  onShowAll: () => void
}) {
  const { response, loading, failed } = state
  const hits = response?.hits ?? []
  const total = response?.candidate_count ?? 0
  const more = response ? !response.candidate_set_complete : false
  const status = failed
    ? 'Подсказки не загрузились. Нажмите Enter, чтобы искать как обычно.'
    : loading
      ? ''
      : hits.length === 0
        ? more
          ? 'В просмотренной части архива совпадений нет.'
          : 'Ничего не нашлось.'
        : ''

  return (
    // Pressing the mouse must not take the focus from the field and close the window.
    <div className="sp-pop" aria-busy={loading || undefined} onMouseDown={(e) => e.preventDefault()}>
      <p className="sr-only" role="status">
        {!loading && hits.length ? `Подсказок: ${hits.length}` : ''}
      </p>
      {status ? (
        <p className="sp-note" role="status">
          {status}
        </p>
      ) : null}
      {loading && hits.length === 0 ? (
        <SkeletonBox label="Ищем…" className="sp-wait">
          {[70, 88, 62].map((w) => (
            <span className="sk-lines" key={w}>
              <Skel w={120} h={12} />
              <Skel w={`${w}%`} />
            </span>
          ))}
        </SkeletonBox>
      ) : null}
      <div id="search-preview" role="listbox" aria-label="Подсказки поиска">
        {response
          ? hits.map((hit, index) => {
              const part = previewSnippet(hit.text, hit.match_spans)
              return (
                <div
                  key={`${hit.message_id}:${hit.revision_id}`}
                  id={previewOptionId(index)}
                  role="option"
                  aria-selected={index === activeIndex}
                  className="sp-hit"
                  onMouseMove={() => index !== activeIndex && onActiveIndex(index)}
                  onClick={() => onOpenHit(hit, response)}
                >
                  <span className="sp-who">
                    <b>{hit.sender_name}</b>
                    <time dateTime={hit.sent_at}>{dayYearRu(hit.sent_at)}</time>
                  </span>
                  <span className="sp-text">
                    {buildUtf16HighlightSegments(part.text, part.spans).map((segment) =>
                      segment.highlighted ? (
                        <mark key={segment.key}>{segment.text}</mark>
                      ) : (
                        <span key={segment.key}>{segment.text}</span>
                      ),
                    )}
                  </span>
                </div>
              )
            })
          : null}
        {hits.length ? (
          <div
            id={previewOptionId(hits.length)}
            role="option"
            aria-selected={activeIndex === hits.length}
            className="sp-all"
            onMouseMove={() => activeIndex !== hits.length && onActiveIndex(hits.length)}
            onClick={onShowAll}
          >
            <span>
              {total > hits.length
                ? `Показать все: ${more ? `больше ${intRu(total)}` : countRu(total, 'результат', 'результата', 'результатов')}`
                : 'Открыть в полном поиске'}
            </span>
            {activeIndex < 0 || activeIndex === hits.length ? (
              <kbd aria-hidden="true">Enter</kbd>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  )
}
