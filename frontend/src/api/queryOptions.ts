/**
 * Shared TanStack Query caching policies aligned with Hetaira's L0-L3 ontology:
 * - Immutable snapshot projections (`corpus_id`, `snapshot_id`) never go stale on window focus
 *   or tab revisits; explicit mutations invalidate their scoped corpus keys.
 * - Live coordination lists (`corpora`, `snapshots`, `recalculation-status`, `live-claims`,
 *   `saved-investigations`) use a calm 60s freshness window with focus refetch disabled.
 */

export const IMMUTABLE_SNAPSHOT_QUERY = {
  staleTime: Number.POSITIVE_INFINITY,
  gcTime: 60 * 60_000,
  refetchOnWindowFocus: false,
  refetchOnReconnect: false,
} as const

export const LIVE_COORDINATION_QUERY = {
  staleTime: 60_000,
  gcTime: 30 * 60_000,
  refetchOnWindowFocus: false,
} as const

/**
 * Safe cross-corpus `placeholderData` helper: retains previous data while switching subjects,
 * pairs, slices, or filters inside the SAME corpus, and clears immediately on corpus switch.
 */
export function keepSameCorpus<T extends { corpus_id?: string } | null>(
  previousData: T | undefined,
  corpusId: string,
): T | undefined {
  return previousData && previousData.corpus_id === corpusId ? previousData : undefined
}
