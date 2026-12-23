import type { QueryClient } from '@tanstack/react-query'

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
 * Safe cross-corpus `placeholderData` helper: retains previous data only inside the SAME corpus.
 */
export function keepSameCorpus<T extends { corpus_id?: string } | null>(
  previousData: T | undefined,
  corpusId: string,
): T | undefined {
  return previousData && previousData.corpus_id === corpusId ? previousData : undefined
}

/**
 * Strict placeholder guard for snapshot- and entity-scoped views.
 * Retains previous data ONLY while the query is enabled, belongs to the exact same corpus &
 * snapshot query-key slot (distinguishing `S1` vs `latest` vs `S2`), and matches any entity
 * predicate (e.g. same `participant.id`, `pair_key`, or `thread_key`).
 */
export function keepSameScopePlaceholder<T extends { corpus_id?: string } | null>(
  previousData: T | undefined,
  previousQuery: { queryKey: readonly unknown[] } | undefined,
  options: {
    corpusId: string
    enabled: boolean
    scopeKeyIndex: number
    scopeKey: unknown
    predicate?: (prev: NonNullable<T>) => boolean
  },
): T | undefined {
  if (!options.enabled || !previousData || previousData.corpus_id !== options.corpusId) {
    return undefined
  }
  if (!previousQuery || previousQuery.queryKey[options.scopeKeyIndex] !== options.scopeKey) {
    return undefined
  }
  if (options.predicate && !options.predicate(previousData as NonNullable<T>)) {
    return undefined
  }
  return previousData
}

const GUARDED_CLIENTS = new WeakSet<QueryClient>()

/**
 * Prevents hover/intent prefetches (inactive observers) from racing with concurrent mutations:
 * whenever ANY `invalidateQueries` fires on an inactive query whose fetch is still in flight,
 * cancel the stale fetch immediately so its pre-mutation response cannot resolve later and
 * overwrite/clear `isInvalidated` on `staleTime: Infinity` queries.
 *
 * Idempotent per `QueryClient` instance.
 */
export function attachPrefetchInvalidationGuard(queryClient: QueryClient): () => void {
  if (GUARDED_CLIENTS.has(queryClient)) {
    return () => {}
  }
  GUARDED_CLIENTS.add(queryClient)
  const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
    if (
      event.type === 'updated' &&
      event.action.type === 'invalidate' &&
      event.query.getObserversCount() === 0 &&
      event.query.state.fetchStatus === 'fetching'
    ) {
      // Cancel in-flight inactive prefetches cleanly (`revert: true` resets fetchStatus to 'idle'
      // without storing an error state), then preserve `isInvalidated: true` so existing cached
      // data cannot escape invalidation either.
      void event.query.cancel({ revert: true })
      event.query.setState({ isInvalidated: true })
    }
  })
  return () => {
    GUARDED_CLIENTS.delete(queryClient)
    unsubscribe()
  }
}

/** Invalidate all projections affected when a conversation-graph run or annotation review commits. */
export function invalidateAfterConversationGraphChange(
  queryClient: QueryClient,
  corpusId: string,
): Promise<void[]> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['conversation-graph', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['scoped-source', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['microscope'] }),
    queryClient.invalidateQueries({ queryKey: ['workspace', corpusId] }),
  ])
}

/** Invalidate all projections affected when a continuing thread is created, promoted, or reviewed. */
export function invalidateAfterThreadMutation(
  queryClient: QueryClient,
  corpusId: string,
): Promise<void[]> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['continuing-threads', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['idea-history', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['live-claims', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigations', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', corpusId] }),
  ])
}

/** Invalidate all projections affected when participant identity or unresolved senders change. */
export function invalidateAfterIdentityMutation(
  queryClient: QueryClient,
  corpusId: string,
  participantId?: string,
): Promise<void[]> {
  const tasks: Array<Promise<void>> = [
    queryClient.invalidateQueries({ queryKey: ['unresolved-senders', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['continuing-threads', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['idea-history', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['live-claims', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['archive-search-facets', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['scoped-source', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['microscope'] }),
    queryClient.invalidateQueries({ queryKey: ['conversation-graph', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['workspace', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['observatory', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigations', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', corpusId] }),
  ]
  if (participantId) {
    tasks.push(queryClient.invalidateQueries({ queryKey: ['participant-identity', participantId] }))
  }
  return Promise.all(tasks)
}
