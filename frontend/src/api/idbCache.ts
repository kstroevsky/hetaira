import type { QueryClient, QueryKey } from '@tanstack/react-query'

/**
 * Zero-dependency browser IndexedDB + BroadcastChannel cache persistence for Hetaira's
 * immutable snapshot projections.
 *
 * Scientific & isolation guarantees:
 * - Persists ONLY immutable snapshot read-model query families keyed by `(corpus_id, snapshot_id)`.
 * - Reconciles stored entries against `/api/bootstrap`'s database-verified `read_epochs`
 *   (`base_seq`, `discourse_seq`, `claims_seq`, `facets_seq`) on boot: if ANY epoch lane bumped
 *   while the browser was closed, all cached entries for that corpus are purged immediately from
 *   both IndexedDB and TanStack Query memory.
 * - Synchronizes corpus invalidations & deletions across open browser tabs via BroadcastChannel.
 * - Gracefully no-ops in environments without IndexedDB/BroadcastChannel (jsdom, SSR, private mode).
 */

const DB_NAME = 'hetaira-query-cache-v1'
// Raise this when the server computes cached projections differently; an upgrade empties both stores.
const DB_VERSION = 3
const ENTRIES_STORE = 'entries'
const EPOCHS_STORE = 'corpus_epochs'
const CHANNEL_NAME = 'hetaira-cache-sync-v1'
const MAX_PERSISTED_ENTRIES = 160
const MAX_ENTRY_BYTES = 1_500_000

const PERSISTABLE_ROOTS = new Set([
  'group-portrait',
  'participant-portrait',
  'participant-slice-compare',
  'corpus-participants',
  'relationship-pairs',
  'relationship-pair-atlas',
  'archive-search-facets',
])

type PersistedEntry = {
  keyHash: string
  queryKey: unknown[]
  corpusId: string
  updatedAt: number
  data: unknown
}

type CorpusEpochRecord = {
  corpusId: string
  fingerprint: string
  updatedAt: number
}

type SyncMessage =
  | { type: 'invalidate-corpus'; corpusId: string }
  | { type: 'delete-corpus'; corpusId: string }

let dbPromise: Promise<IDBDatabase | null> | null = null

function canUseIndexedDb(): boolean {
  return typeof indexedDB !== 'undefined' && indexedDB !== null
}

function openCacheDb(): Promise<IDBDatabase | null> {
  if (!canUseIndexedDb()) return Promise.resolve(null)
  if (dbPromise) return dbPromise
  dbPromise = new Promise((resolve) => {
    try {
      const req = indexedDB.open(DB_NAME, DB_VERSION)
      req.onupgradeneeded = () => {
        const db = req.result
        if (!db.objectStoreNames.contains(ENTRIES_STORE)) {
          const store = db.createObjectStore(ENTRIES_STORE, { keyPath: 'keyHash' })
          store.createIndex('by_corpus', 'corpusId', { unique: false })
          store.createIndex('by_updated', 'updatedAt', { unique: false })
        } else {
          req.transaction?.objectStore(ENTRIES_STORE).clear()
        }
        if (!db.objectStoreNames.contains(EPOCHS_STORE)) {
          db.createObjectStore(EPOCHS_STORE, { keyPath: 'corpusId' })
        } else {
          req.transaction?.objectStore(EPOCHS_STORE).clear()
        }
      }
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => resolve(null)
    } catch {
      resolve(null)
    }
  })
  return dbPromise
}

function isPersistableQueryKey(queryKey: QueryKey): queryKey is [string, string, ...unknown[]] {
  return (
    Array.isArray(queryKey) &&
    queryKey.length >= 2 &&
    typeof queryKey[0] === 'string' &&
    typeof queryKey[1] === 'string' &&
    queryKey[1].length > 0 &&
    PERSISTABLE_ROOTS.has(queryKey[0])
  )
}

function stableKeyHash(queryKey: readonly unknown[]): string {
  return JSON.stringify(queryKey)
}

async function writeEntry(entry: PersistedEntry): Promise<void> {
  const db = await openCacheDb()
  if (!db) return
  try {
    const serialized = JSON.stringify(entry.data)
    if (serialized.length > MAX_ENTRY_BYTES) return
  } catch {
    return
  }
  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(ENTRIES_STORE, 'readwrite')
      const store = tx.objectStore(ENTRIES_STORE)
      store.put(entry)
      const countReq = store.count()
      countReq.onsuccess = () => {
        const excess = countReq.result - MAX_PERSISTED_ENTRIES
        if (excess <= 0) return
        const idx = store.index('by_updated')
        let removed = 0
        idx.openCursor().onsuccess = (ev) => {
          const cursor = (ev.target as IDBRequest<IDBCursorWithValue | null>).result
          if (!cursor || removed >= excess) return
          cursor.delete()
          removed += 1
          cursor.continue()
        }
      }
      tx.oncomplete = () => resolve()
      tx.onerror = () => resolve()
      tx.onabort = () => resolve()
    } catch {
      resolve()
    }
  })
}

export async function clearIdbEntriesForCorpus(
  corpusId: string,
  options?: { removeEpoch?: boolean },
): Promise<void> {
  const db = await openCacheDb()
  if (!db || !corpusId) return
  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction([ENTRIES_STORE, EPOCHS_STORE], 'readwrite')
      const store = tx.objectStore(ENTRIES_STORE)
      const idx = store.index('by_corpus')
      idx.openCursor(IDBKeyRange.only(corpusId)).onsuccess = (ev) => {
        const cursor = (ev.target as IDBRequest<IDBCursorWithValue | null>).result
        if (!cursor) return
        cursor.delete()
        cursor.continue()
      }
      if (options?.removeEpoch) {
        tx.objectStore(EPOCHS_STORE).delete(corpusId)
      }
      tx.oncomplete = () => resolve()
      tx.onerror = () => resolve()
      tx.onabort = () => resolve()
    } catch {
      resolve()
    }
  })
}

export async function hydrateQueryCacheFromIdb(queryClient: QueryClient): Promise<number> {
  const db = await openCacheDb()
  if (!db) return 0
  return new Promise<number>((resolve) => {
    try {
      const tx = db.transaction(ENTRIES_STORE, 'readonly')
      const req = tx.objectStore(ENTRIES_STORE).getAll()
      req.onsuccess = () => {
        const rows = (req.result ?? []) as PersistedEntry[]
        let hydrated = 0
        for (const row of rows) {
          if (!isPersistableQueryKey(row.queryKey)) continue
          // Never overwrite fresher live data already in memory.
          const existing = queryClient.getQueryState(row.queryKey)
          if (existing?.data !== undefined) continue
          queryClient.setQueryData(row.queryKey, row.data, { updatedAt: row.updatedAt })
          hydrated += 1
        }
        resolve(hydrated)
      }
      req.onerror = () => resolve(0)
    } catch {
      resolve(0)
    }
  })
}

function epochFingerprint(epochs: Record<string, number>): string {
  const keys = Object.keys(epochs).sort()
  return keys.map((k) => `${k}:${epochs[k]}`).join('|')
}

/**
 * Reconciles IndexedDB + in-memory snapshot caches against `/api/bootstrap`'s authoritative
 * `read_epochs`. If any epoch lane changed since this browser last saw `corpusId`, every
 * cached read-model entry for `corpusId` is purged and invalidated immediately.
 */
export async function reconcileCorpusReadEpochs(
  queryClient: QueryClient,
  corpusId: string,
  readEpochs: Record<string, number> | undefined,
): Promise<boolean> {
  if (!corpusId || !readEpochs || Object.keys(readEpochs).length === 0) return false
  const db = await openCacheDb()
  if (!db) return false
  const nextFp = epochFingerprint(readEpochs)
  const prevFp = await new Promise<string | null>((resolve) => {
    try {
      const tx = db.transaction(EPOCHS_STORE, 'readonly')
      const req = tx.objectStore(EPOCHS_STORE).get(corpusId)
      req.onsuccess = () => {
        const rec = req.result as CorpusEpochRecord | undefined
        resolve(rec?.fingerprint ?? null)
      }
      req.onerror = () => resolve(null)
    } catch {
      resolve(null)
    }
  })
  const changed = prevFp !== null && prevFp !== nextFp
  if (changed) {
    await clearIdbEntriesForCorpus(corpusId)
    for (const root of PERSISTABLE_ROOTS) {
      void queryClient.invalidateQueries({ queryKey: [root, corpusId] })
    }
  }
  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(EPOCHS_STORE, 'readwrite')
      tx.objectStore(EPOCHS_STORE).put({
        corpusId,
        fingerprint: nextFp,
        updatedAt: Date.now(),
      } satisfies CorpusEpochRecord)
      tx.oncomplete = () => resolve()
      tx.onerror = () => resolve()
      tx.onabort = () => resolve()
    } catch {
      resolve()
    }
  })
  return changed
}

type AttachmentState = {
  channel: BroadcastChannel | null
  remoteSyncDepth: number
  pendingInvalidations: Set<string>
  flushScheduled: boolean
}

const ATTACHED_STATES = new WeakMap<QueryClient, AttachmentState>()

function scheduleCorpusInvalidation(state: AttachmentState, corpusId: string): void {
  if (!corpusId || state.remoteSyncDepth > 0) return
  void clearIdbEntriesForCorpus(corpusId)
  if (!state.channel) return
  state.pendingInvalidations.add(corpusId)
  if (!state.flushScheduled) {
    state.flushScheduled = true
    queueMicrotask(() => {
      state.flushScheduled = false
      const corpora = Array.from(state.pendingInvalidations)
      state.pendingInvalidations.clear()
      for (const cid of corpora) {
        try {
          state.channel?.postMessage({
            type: 'invalidate-corpus',
            corpusId: cid,
          } satisfies SyncMessage)
        } catch {
          // Ignore closed channel
        }
      }
    })
  }
}

/**
 * Explicit corpus-invalidation signal so repeated mutations from a tab with inactive or
 * already-invalidated queries still clear IndexedDB and notify sibling tabs (N2).
 */
export function notifyCorpusInvalidated(queryClient: QueryClient, corpusId: string): void {
  if (!corpusId) return
  const state = ATTACHED_STATES.get(queryClient)
  if (state) {
    scheduleCorpusInvalidation(state, corpusId)
  } else {
    void clearIdbEntriesForCorpus(corpusId)
  }
}

/**
 * Explicit corpus-deletion signal called ONLY by `removeDeletedCorpusQueries` when a user
 * deletes a corpus. Routine TanStack Query `gcTime` removals NEVER trigger this, preventing
 * garbage collection from wiping persisted IndexedDB entries or evicting other open tabs.
 */
export function notifyCorpusDeleted(queryClient: QueryClient, corpusId: string): void {
  if (!corpusId) return
  void clearIdbEntriesForCorpus(corpusId, { removeEpoch: true })
  const state = ATTACHED_STATES.get(queryClient)
  if (!state?.channel || state.remoteSyncDepth > 0) return
  try {
    state.channel.postMessage({ type: 'delete-corpus', corpusId } satisfies SyncMessage)
  } catch {
    // Ignore closed channel
  }
}

export function attachIdbQueryCachePersistence(queryClient: QueryClient): () => void {
  if (ATTACHED_STATES.has(queryClient)) return () => {}

  const channel =
    typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel(CHANNEL_NAME) : null
  const state: AttachmentState = {
    channel,
    remoteSyncDepth: 0,
    pendingInvalidations: new Set(),
    flushScheduled: false,
  }
  ATTACHED_STATES.set(queryClient, state)

  // Wrap `invalidateQueries` so repeated corpus invalidations from tabs whose matching queries
  // are inactive or already invalidated (where TanStack emits no second `invalidate` cache event)
  // still clear IDB and coalesce into 1 BroadcastChannel notification for sibling tabs.
  const prevInvalidate = queryClient.invalidateQueries.bind(queryClient)
  const wrappedInvalidate = ((filters, options) => {
    if (
      state.remoteSyncDepth === 0 &&
      filters?.queryKey &&
      isPersistableQueryKey(filters.queryKey)
    ) {
      scheduleCorpusInvalidation(state, filters.queryKey[1])
    }
    return prevInvalidate(filters, options)
  }) as typeof queryClient.invalidateQueries
  queryClient.invalidateQueries = wrappedInvalidate

  if (channel) {
    channel.onmessage = (event: MessageEvent<SyncMessage>) => {
      const msg = event.data
      if (!msg || typeof msg.corpusId !== 'string') return
      state.remoteSyncDepth += 1
      try {
        if (msg.type === 'delete-corpus') {
          for (const root of PERSISTABLE_ROOTS) {
            queryClient.removeQueries({ queryKey: [root, msg.corpusId] })
          }
          void queryClient.invalidateQueries({ queryKey: ['bootstrap'] })
        } else if (msg.type === 'invalidate-corpus') {
          for (const root of PERSISTABLE_ROOTS) {
            void queryClient.invalidateQueries({ queryKey: [root, msg.corpusId] })
          }
        }
      } finally {
        state.remoteSyncDepth -= 1
      }
    }
  }

  const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
    // Ignore `event.type === 'removed'`: routine TanStack Query garbage collection removes
    // inactive entries after `gcTime`, which must NEVER wipe IndexedDB or evict sibling tabs.
    if (event.type !== 'updated') return
    const query = event.query
    if (!query || !isPersistableQueryKey(query.queryKey)) return
    const corpusId = query.queryKey[1]
    if (event.action.type === 'success' && query.state.data !== undefined) {
      void writeEntry({
        keyHash: stableKeyHash(query.queryKey),
        queryKey: [...query.queryKey],
        corpusId,
        updatedAt: query.state.dataUpdatedAt || Date.now(),
        data: query.state.data,
      })
    } else if (event.action.type === 'invalidate') {
      // Fallback for predicate/prefix invalidations; coalesces with `wrappedInvalidate` via
      // `state.pendingInvalidations` and suppresses echoes while `state.remoteSyncDepth > 0`.
      scheduleCorpusInvalidation(state, corpusId)
    }
  })

  return () => {
    unsubscribe()
    channel?.close()
    if (queryClient.invalidateQueries === wrappedInvalidate) {
      queryClient.invalidateQueries = prevInvalidate
    }
    ATTACHED_STATES.delete(queryClient)
  }
}
