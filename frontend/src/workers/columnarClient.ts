import { useEffect, useState } from 'react'

import type { ParticipantSliceDimension } from '../api/types'
import type { LocalGroupPeriodResult, LocalParticipantSliceResult } from './columnarMath'
import type { WorkerRequest, WorkerResponse } from './columnarSlicer.worker'

/**
 * Main-thread bridge for the Phase 3 Web Worker + OPFS columnar slicing engine.
 *
 * Gracefully degrades to `null` when `Worker` is unavailable (jsdom / SSR) or if the backend
 * endpoint is absent, so all views continue working seamlessly via server endpoints.
 */

type PendingCall = {
  resolve: (res: WorkerResponse) => void
  reject: (err: Error) => void
  timer: ReturnType<typeof setTimeout>
}

const DEFAULT_COMPUTE_TIMEOUT_MS = 4_000
const DEFAULT_LOAD_TIMEOUT_MS = 15_000

let workerInstance: Worker | null = null
let nextRequestId = 1
let computeTimeoutOverrideMs: number | null = null
const pendingCalls = new Map<number, PendingCall>()
const inflightLoads = new Map<string, Promise<LoadedFactsPackInfo | null>>()

/** Test hook to exercise worker timeout recovery deterministically without waiting 4s. */
export function setColumnarWorkerTimeoutMsForTests(timeoutMs: number | null): void {
  computeTimeoutOverrideMs = timeoutMs
}

export type LoadedFactsPackInfo = {
  packKey: string
  etag: string
  nMessages: number
  fromOpfs: boolean
  archiveMinSentAt: string | null
  archiveMaxSentAt: string | null
}

function resetWorkerWithError(targetWorker: Worker, error: Error): void {
  if (workerInstance === targetWorker) {
    workerInstance = null
  }
  try {
    targetWorker.terminate()
  } catch {
    // Ignore already-terminated worker
  }
  for (const [, pending] of pendingCalls) {
    clearTimeout(pending.timer)
    pending.reject(error)
  }
  pendingCalls.clear()
  inflightLoads.clear()
}

function getColumnarWorker(): Worker | null {
  if (typeof window === 'undefined' || typeof Worker === 'undefined') return null
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return null
  if (workerInstance) return workerInstance
  try {
    const worker = new Worker(new URL('./columnarSlicer.worker.ts', import.meta.url), {
      type: 'module',
    })
    worker.onmessage = (event: MessageEvent<WorkerResponse>) => {
      const msg = event.data
      const pending = pendingCalls.get(msg.id)
      if (!pending) return
      pendingCalls.delete(msg.id)
      clearTimeout(pending.timer)
      if (msg.ok) pending.resolve(msg)
      else pending.reject(new Error(msg.error))
    }
    const resetOnCrash = () => {
      resetWorkerWithError(worker, new Error('Columnar worker crashed'))
    }
    worker.onerror = resetOnCrash
    worker.onmessageerror = resetOnCrash
    workerInstance = worker
    return worker
  } catch {
    return null
  }
}

type DistributiveOmit<T, K extends PropertyKey> = T extends unknown ? Omit<T, K> : never

function sendWorkerRequest(
  req: DistributiveOmit<WorkerRequest, 'id'>,
): Promise<WorkerResponse | null> {
  const worker = getColumnarWorker()
  if (!worker) return Promise.resolve(null)
  const id = nextRequestId++
  const timeoutMs =
    computeTimeoutOverrideMs !== null
      ? computeTimeoutOverrideMs
      : req.type === 'LOAD_PACK'
        ? DEFAULT_LOAD_TIMEOUT_MS
        : DEFAULT_COMPUTE_TIMEOUT_MS
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      if (!pendingCalls.has(id)) return
      resetWorkerWithError(worker, new Error('Columnar worker timed out'))
    }, timeoutMs)
    pendingCalls.set(id, { resolve, reject, timer })
    worker.postMessage({ ...req, id } as WorkerRequest)
  })
}

export async function loadSnapshotFactsPack(
  corpusId: string,
  snapshotId: string,
): Promise<LoadedFactsPackInfo | null> {
  if (!corpusId || !snapshotId) return null
  const key = `${corpusId}:${snapshotId}`
  const existing = inflightLoads.get(key)
  if (existing) return existing

  const promise = (async () => {
    try {
      const res = await sendWorkerRequest({
        type: 'LOAD_PACK',
        corpusId,
        snapshotId,
      })
      if (!res || !res.ok || res.type !== 'LOAD_PACK') return null
      return {
        packKey: res.packKey,
        etag: res.etag,
        nMessages: res.nMessages,
        fromOpfs: res.fromOpfs,
        archiveMinSentAt: res.archiveMinSentAt,
        archiveMaxSentAt: res.archiveMaxSentAt,
      }
    } catch {
      return null
    } finally {
      inflightLoads.delete(key)
    }
  })()

  inflightLoads.set(key, promise)
  return promise
}

export async function runLocalGroupPeriodCompare(
  packKey: string,
  splitAtIso: string | null,
  censorWindowHours = 24.0,
): Promise<LocalGroupPeriodResult | null> {
  try {
    const res = await sendWorkerRequest({
      type: 'GROUP_PERIOD_COMPARE',
      packKey,
      splitAtIso,
      censorWindowHours,
    })
    if (!res || !res.ok || res.type !== 'GROUP_PERIOD_COMPARE') return null
    return res.data
  } catch {
    return null
  }
}

export async function runLocalParticipantSliceCompare(
  packKey: string,
  params: {
    participantId: string
    dimension: ParticipantSliceDimension
    sliceA?: string | null
    sliceB?: string | null
    censorWindowHours?: number
    includeLinkedAccounts?: boolean
  },
): Promise<LocalParticipantSliceResult | null> {
  try {
    const res = await sendWorkerRequest({
      type: 'PARTICIPANT_SLICE_COMPARE',
      packKey,
      participantId: params.participantId,
      dimension: params.dimension,
      sliceA: params.sliceA ?? null,
      sliceB: params.sliceB ?? null,
      censorWindowHours: params.censorWindowHours ?? 24.0,
      includeLinkedAccounts: Boolean(params.includeLinkedAccounts),
    })
    if (!res || !res.ok || res.type !== 'PARTICIPANT_SLICE_COMPARE') return null
    return res.data
  } catch {
    return null
  }
}

export async function evictFactsPackForCorpus(corpusId: string): Promise<void> {
  if (!corpusId) return
  try {
    await sendWorkerRequest({ type: 'EVICT_CORPUS', corpusId })
  } catch {
    // Best-effort cleanup
  }
}

export function useSnapshotFactsPack(
  corpusId: string,
  snapshotId: string,
  enabled: boolean,
  refreshVersion = 0,
  /** Called with `corpus:snapshot` once loading has ended, with or without a pack. */
  onSettled?: (key: string) => void,
): LoadedFactsPackInfo | null {
  const [packInfo, setPackInfo] = useState<LoadedFactsPackInfo | null>(null)
  const expectedKey = corpusId && snapshotId ? `${corpusId}:${snapshotId}` : ''

  useEffect(() => {
    if (!enabled || !corpusId || !snapshotId) return
    let cancelled = false
    void loadSnapshotFactsPack(corpusId, snapshotId).then((info) => {
      if (cancelled) return
      setPackInfo(info)
      onSettled?.(`${corpusId}:${snapshotId}`)
    })
    return () => {
      cancelled = true
    }
  }, [corpusId, snapshotId, enabled, refreshVersion, onSettled])

  return packInfo && packInfo.packKey === expectedKey ? packInfo : null
}
