import type { QueryClient } from '@tanstack/react-query'

import { notifyCorpusDeleted, notifyCorpusInvalidated } from './idbCache'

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
 * Prevents in-flight fetches and hover/intent prefetches from resolving pre-mutation data over a
 * concurrent invalidation on `staleTime: Infinity` queries:
 * - Cancels ANY matching query whose `fetchStatus === 'fetching'` (active OR inactive, with OR
 *   without prior `data`, and even when `isInvalidated` was already `true` so `query.invalidate()`
 *   alone would emit no event) BEFORE delegating to TanStack Query's `invalidateQueries`.
 * - For active observers, resetting `fetchStatus` to `'idle'` via `cancel({ revert: true })`
 *   causes `originalInvalidate` to immediately launch a fresh post-mutation request instead of
 *   reusing the stale initial promise.
 * - For inactive prefetches, `cancel({ revert: true })` aborts the stale request and
 *   `originalInvalidate` guarantees `isInvalidated: true`.
 *
 * Idempotent per `QueryClient` instance.
 */
export function attachPrefetchInvalidationGuard(queryClient: QueryClient): () => void {
  if (GUARDED_CLIENTS.has(queryClient)) {
    return () => {}
  }
  GUARDED_CLIENTS.add(queryClient)
  const originalInvalidate = queryClient.invalidateQueries.bind(queryClient)
  queryClient.invalidateQueries = ((filters, options) => {
    const matching = queryClient.getQueryCache().findAll(filters)
    for (const query of matching) {
      if (query.state.fetchStatus === 'fetching') {
        void query.cancel({ revert: true })
      }
    }
    return originalInvalidate(filters, options)
  }) as typeof queryClient.invalidateQueries

  return () => {
    if (GUARDED_CLIENTS.has(queryClient)) {
      queryClient.invalidateQueries = originalInvalidate
      GUARDED_CLIENTS.delete(queryClient)
    }
  }
}

/** Invalidate all projections affected when a conversation-graph run or annotation review commits. */
export function invalidateAfterConversationGraphChange(
  queryClient: QueryClient,
  corpusId: string,
): Promise<void[]> {
  notifyCorpusInvalidated(queryClient, corpusId)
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
  notifyCorpusInvalidated(queryClient, corpusId)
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

const WORKBENCH_QUERY_PREFIXES = [
  'linguistic-analysis',
  'corpus-linguistics-summary',
  'reasoning-graph',
  'stance-trajectories',
  'outcomes',
  'outcome-runs',
  'knowledge-flow',
  'knowledge-flow-runs',
  'interaction-dynamics',
  'semantic-state',
  'network-sequence',
  'statistical-synthesis',
  'experimental-dynamics',
  'semantic-identity',
  'semantic-identity-runs',
  'recovery-lab-reports',
  'recovery-lab-preflights',
  'specification-families',
] as const

/** Person-projection prefixes already invalidated by `invalidateAfterIdentityMutation`. */
const IDENTITY_PERSON_PROJECTION_PREFIXES = [
  'unresolved-senders',
  'participant-account-links',
  'corpus-participants',
  'group-portrait',
  'participant-portrait',
  'participant-slice-compare',
  'relationship-pairs',
  'relationship-pair-atlas',
  'continuing-threads',
  'idea-history',
  'live-claims',
  'archive-search-facets',
  'scoped-source',
  'microscope',
  'conversation-graph',
  'workspace',
  'corpus-messages',
  'bootstrap',
  'observatory',
  'recalculation-status',
  'saved-investigations',
  'saved-investigation',
  'saved-investigation-diff',
  'participant-identity',
] as const

/** IndexedDB persistable snapshot roots whose corpus id sits in queryKey[1]. */
const PERSISTABLE_CORPUS_ROOTS = new Set([
  'group-portrait',
  'participant-portrait',
  'participant-slice-compare',
  'corpus-participants',
  'relationship-pairs',
  'relationship-pair-atlas',
  'archive-search-facets',
])

/** Wave 4/6 prefixes that must drop a newly excluded or restored person. */
export const EXCLUSION_QUERY_PREFIXES = [
  'profile-settings',
  'person-profile',
  'profile-runs',
  'visibility-policy',
  'community-attributes',
  'person-facts',
  'fact-review-queue',
  'person-stories',
  'narrative-portrait',
  'recognition-trials',
  'participant-portrait',
  'participant-slice-compare',
  'corpus-participants',
  'psych-settings',
  'psych-tier1',
  'psych-tier2',
  'psych-lore',
  'psych-questionnaires',
  'psych-consents',
  'psych-idio',
  'psych-coping',
  'psych-framing',
  'psych-johari',
  'psych-narrative',
  'psych-ipc-turns',
  'tone-compute-status',
  'tone-overview',
  'tone-census-shares',
  'tone-census-sets',
  'tone-signs',
  'tone-dictionary',
  'tone-phrases',
  'tone-reactions',
  'tone-arcs',
  'tone-follow-ups',
  'tone-lsm',
  'tone-voices',
  'tone-irony-pairs',
  'tone-frames',
  'tone-chills',
  'tone-shapes',
  'tone-shifts',
  'tone-stickers',
  'tone-cascades',
  'tone-stance',
  'tone-challenge-packet',
  'tone-change',
  'cpie-queue',
  'cpie-aliases',
  'cpie-merges',
  'cpie-nil',
  'multiplex-edges',
  'multiplex-signatures',
  'culture-lineages',
  'culture-lore',
  'culture-its',
  'experimental-lab-settings',
  'experimental-lab',
  'experimental-dynamics',
  ...IDENTITY_PERSON_PROJECTION_PREFIXES.filter(
    (prefix) =>
      prefix !== 'corpus-participants' &&
      prefix !== 'participant-portrait' &&
      prefix !== 'participant-slice-compare',
  ),
] as const

function collectExclusionCorpusIds(
  queryClient: QueryClient,
  corpusIds: readonly string[],
): string[] {
  const ids = new Set(corpusIds.filter(Boolean))
  for (const query of queryClient.getQueryCache().getAll()) {
    const key = query.queryKey
    if (
      Array.isArray(key) &&
      typeof key[0] === 'string' &&
      PERSISTABLE_CORPUS_ROOTS.has(key[0]) &&
      typeof key[1] === 'string' &&
      key[1]
    ) {
      ids.add(key[1])
    }
  }
  return [...ids]
}

/** Invalidate profile/tone/frontier/lab panels after an excluded person is added or removed. */
export function invalidateAfterExclusionMutation(
  queryClient: QueryClient,
  corpusIds: readonly string[] = [],
): Promise<void[]> {
  for (const corpusId of collectExclusionCorpusIds(queryClient, corpusIds)) {
    notifyCorpusInvalidated(queryClient, corpusId)
  }
  const prefixes = [...new Set(EXCLUSION_QUERY_PREFIXES)]
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['excluded-people'] }),
    ...prefixes.map((prefix) => queryClient.invalidateQueries({ queryKey: [prefix] })),
  ])
}

/** Invalidate all projections affected when participant identity, unresolved senders, or account links change. */
export function invalidateAfterIdentityMutation(
  queryClient: QueryClient,
  corpusId: string,
  participantId?: string,
): Promise<void[]> {
  notifyCorpusInvalidated(queryClient, corpusId)
  const tasks: Array<Promise<void>> = [
    queryClient.invalidateQueries({ queryKey: ['unresolved-senders', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-account-links', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['corpus-participants', corpusId] }),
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
    queryClient.invalidateQueries({ queryKey: ['corpus-messages', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
    queryClient.invalidateQueries({ queryKey: ['observatory', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigations', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', corpusId] }),
  ]
  if (participantId) {
    tasks.push(queryClient.invalidateQueries({ queryKey: ['participant-identity', participantId] }))
  } else {
    tasks.push(queryClient.invalidateQueries({ queryKey: ['participant-identity'] }))
  }
  return Promise.all(tasks)
}

/** Invalidate all projections affected when a new snapshot is imported or merged into a corpus. */
export function invalidateAfterImport(
  queryClient: QueryClient,
  corpusId: string,
): Promise<void[]> {
  notifyCorpusInvalidated(queryClient, corpusId)
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['corpora'] }),
    queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
    queryClient.invalidateQueries({ queryKey: ['workspace', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['corpus-messages', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['corpus-snapshots', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['corpus-participants', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['observatory', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['recalculation-status', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['unresolved-senders', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-account-links', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-identity'] }),
    queryClient.invalidateQueries({ queryKey: ['archive-search-facets', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['continuing-threads', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['idea-history', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['live-claims', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigations', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['scoped-source', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['microscope'] }),
    queryClient.invalidateQueries({ queryKey: ['conversation-graph', corpusId] }),
    ...WORKBENCH_QUERY_PREFIXES.map((prefix) =>
      queryClient.invalidateQueries({ queryKey: [prefix, corpusId] }),
    ),
  ])
}

/** Invalidate all projections and L2 analytical workbenches after recalculation completes. */
export function invalidateAfterRecalculation(
  queryClient: QueryClient,
  corpusId: string,
): Promise<void[]> {
  notifyCorpusInvalidated(queryClient, corpusId)
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['observatory', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['group-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-slice-compare', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pairs', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['continuing-threads', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['idea-history', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['archive-search-facets', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['corpus-participants', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['unresolved-senders', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['participant-account-links', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['live-claims', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigations', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['scoped-source', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['microscope'] }),
    queryClient.invalidateQueries({ queryKey: ['conversation-graph', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['workspace', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['corpus-messages', corpusId] }),
    queryClient.invalidateQueries({ queryKey: ['bootstrap'] }),
    ...WORKBENCH_QUERY_PREFIXES.map((prefix) =>
      queryClient.invalidateQueries({ queryKey: [prefix, corpusId] }),
    ),
  ])
}

/** Evict all cached queries belonging to a deleted corpus so stale Infinity entries do not linger. */
export function removeDeletedCorpusQueries(queryClient: QueryClient, corpusId: string): void {
  queryClient.removeQueries({
    predicate: (query) =>
      Array.isArray(query.queryKey) && query.queryKey.includes(corpusId),
  })
  queryClient.removeQueries({ queryKey: ['microscope'] })
  queryClient.removeQueries({ queryKey: ['participant-identity'] })
  notifyCorpusDeleted(queryClient, corpusId)
}
