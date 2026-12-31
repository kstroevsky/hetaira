/// <reference lib="webworker" />

import type { ParticipantSliceDimension } from '../api/types'
import {
  type LocalGroupPeriodResult,
  type LocalParticipantSliceResult,
  type ParsedFactsPack,
  computeGroupPeriodComparisonLocal,
  computeParticipantSliceLocal,
  parseFactsPack,
} from './columnarMath'

/**
 * Phase 3 off-main-thread columnar snapshot worker backed by OPFS persistent binary cache.
 *
 * Fetches compact `HFP1` binary snapshot packs once per `(corpusId, snapshotId, etag)`, stores
 * them in OPFS (`hetaira-facts-packs/`) so hard browser reloads load in <10ms via conditional
 * `304 Not Modified`, and computes exact BigInt Kitagawa / Manski slices in ~1-3ms off the UI
 * thread.
 */

export type WorkerRequest =
  | {
      id: number
      type: 'LOAD_PACK'
      corpusId: string
      snapshotId: string
    }
  | {
      id: number
      type: 'GROUP_PERIOD_COMPARE'
      packKey: string
      splitAtIso: string | null
      censorWindowHours: number
    }
  | {
      id: number
      type: 'PARTICIPANT_SLICE_COMPARE'
      packKey: string
      participantId: string
      dimension: ParticipantSliceDimension
      sliceA: string | null
      sliceB: string | null
      censorWindowHours: number
      includeLinkedAccounts: boolean
    }
  | {
      id: number
      type: 'EVICT_CORPUS'
      corpusId: string
    }

export type WorkerResponse =
  | {
      id: number
      ok: true
      type: 'LOAD_PACK'
      packKey: string
      etag: string
      nMessages: number
      fromOpfs: boolean
      archiveMinSentAt: string | null
      archiveMaxSentAt: string | null
    }
  | {
      id: number
      ok: true
      type: 'GROUP_PERIOD_COMPARE'
      data: LocalGroupPeriodResult
    }
  | {
      id: number
      ok: true
      type: 'PARTICIPANT_SLICE_COMPARE'
      data: LocalParticipantSliceResult
    }
  | {
      id: number
      ok: true
      type: 'EVICT_CORPUS'
    }
  | {
      id: number
      ok: false
      error: string
    }

const OPFS_DIR_NAME = 'hetaira-facts-packs-v1'
const MAX_IN_MEMORY_PACKS = 4

type LoadedEntry = {
  packKey: string
  corpusId: string
  snapshotId: string
  etag: string
  pack: ParsedFactsPack
}

const loadedPacks = new Map<string, LoadedEntry>()

function makePackKey(corpusId: string, snapshotId: string): string {
  return `${corpusId}:${snapshotId}`
}

function sanitizeFileStem(value: string): string {
  return value.replace(/[^a-zA-Z0-9_-]/g, '_').slice(0, 96)
}

async function getOpfsDir(): Promise<FileSystemDirectoryHandle | null> {
  try {
    if (!self.navigator?.storage?.getDirectory) return null
    const root = await self.navigator.storage.getDirectory()
    return await root.getDirectoryHandle(OPFS_DIR_NAME, { create: true })
  } catch {
    return null
  }
}

async function readOpfsPack(
  corpusId: string,
  snapshotId: string,
): Promise<{ etag: string; buffer: ArrayBuffer } | null> {
  const dir = await getOpfsDir()
  if (!dir) return null
  const stem = `${sanitizeFileStem(corpusId)}__${sanitizeFileStem(snapshotId)}`
  try {
    const metaHandle = await dir.getFileHandle(`${stem}.meta.json`)
    const metaText = await (await metaHandle.getFile()).text()
    const meta = JSON.parse(metaText) as { etag?: string }
    if (!meta?.etag) return null
    const binHandle = await dir.getFileHandle(`${stem}.hfp1`)
    const buffer = await (await binHandle.getFile()).arrayBuffer()
    if (buffer.byteLength < 32) return null
    return { etag: meta.etag, buffer }
  } catch {
    return null
  }
}

async function writeOpfsPack(
  corpusId: string,
  snapshotId: string,
  etag: string,
  buffer: ArrayBuffer,
): Promise<void> {
  const dir = await getOpfsDir()
  if (!dir) return
  const stem = `${sanitizeFileStem(corpusId)}__${sanitizeFileStem(snapshotId)}`
  try {
    const binHandle = await dir.getFileHandle(`${stem}.hfp1`, { create: true })
    const writableBin = await binHandle.createWritable()
    await writableBin.write(buffer)
    await writableBin.close()

    const metaHandle = await dir.getFileHandle(`${stem}.meta.json`, { create: true })
    const writableMeta = await metaHandle.createWritable()
    await writableMeta.write(JSON.stringify({ etag, corpusId, snapshotId, savedAt: Date.now() }))
    await writableMeta.close()
  } catch {
    // OPFS persistence is best-effort; in-memory pack still serves 60fps local slicing.
  }
}

async function evictOpfsCorpus(corpusId: string): Promise<void> {
  const dir = await getOpfsDir()
  if (!dir) return
  const prefix = `${sanitizeFileStem(corpusId)}__`
  try {
    // FileSystemDirectoryHandle async iterator is standard in Chromium/WebKit/Firefox workers.
    const iter = (dir as unknown as { keys?: () => AsyncIterable<string> }).keys?.()
    if (!iter) return
    for await (const name of iter) {
      if (name.startsWith(prefix)) {
        await dir.removeEntry(name).catch(() => {})
      }
    }
  } catch {
    // Ignore OPFS iteration errors
  }
}

function rememberPack(entry: LoadedEntry): void {
  loadedPacks.delete(entry.packKey)
  loadedPacks.set(entry.packKey, entry)
  while (loadedPacks.size > MAX_IN_MEMORY_PACKS) {
    const oldest = loadedPacks.keys().next().value
    if (!oldest) break
    loadedPacks.delete(oldest)
  }
}

async function handleLoadPack(
  corpusId: string,
  snapshotId: string,
): Promise<Extract<WorkerResponse, { type: 'LOAD_PACK' }>> {
  const packKey = makePackKey(corpusId, snapshotId)
  const inMem = loadedPacks.get(packKey)
  const cachedOpfs = inMem ? null : await readOpfsPack(corpusId, snapshotId)
  const knownEtag = inMem?.etag ?? cachedOpfs?.etag ?? null

  const headers: Record<string, string> = {}
  if (knownEtag) headers['If-None-Match'] = knownEtag

  const url = `/api/corpora/${encodeURIComponent(corpusId)}/snapshots/${encodeURIComponent(snapshotId)}/facts-pack`
  const res = await fetch(url, { headers })

  if (res.status === 304 && (inMem || cachedOpfs)) {
    if (inMem) {
      rememberPack(inMem)
      return {
        id: 0,
        ok: true,
        type: 'LOAD_PACK',
        packKey,
        etag: inMem.etag,
        nMessages: inMem.pack.nMessages,
        fromOpfs: true,
        archiveMinSentAt: inMem.pack.meta.archive_min_sent_at,
        archiveMaxSentAt: inMem.pack.meta.archive_max_sent_at,
      }
    }
    const parsed = parseFactsPack(cachedOpfs!.buffer)
    rememberPack({ packKey, corpusId, snapshotId, etag: cachedOpfs!.etag, pack: parsed })
    return {
      id: 0,
      ok: true,
      type: 'LOAD_PACK',
      packKey,
      etag: cachedOpfs!.etag,
      nMessages: parsed.nMessages,
      fromOpfs: true,
      archiveMinSentAt: parsed.meta.archive_min_sent_at,
      archiveMaxSentAt: parsed.meta.archive_max_sent_at,
    }
  }

  if (!res.ok) {
    throw new Error(`facts-pack HTTP ${res.status}`)
  }

  const etag = res.headers.get('etag') ?? `no-etag-${Date.now()}`
  const buffer = await res.arrayBuffer()
  const parsed = parseFactsPack(buffer)
  rememberPack({ packKey, corpusId, snapshotId, etag, pack: parsed })
  void writeOpfsPack(corpusId, snapshotId, etag, buffer)
  return {
    id: 0,
    ok: true,
    type: 'LOAD_PACK',
    packKey,
    etag,
    nMessages: parsed.nMessages,
    fromOpfs: false,
    archiveMinSentAt: parsed.meta.archive_min_sent_at,
    archiveMaxSentAt: parsed.meta.archive_max_sent_at,
  }
}

self.onmessage = async (event: MessageEvent<WorkerRequest>) => {
  const req = event.data
  try {
    if (req.type === 'LOAD_PACK') {
      const result = await handleLoadPack(req.corpusId, req.snapshotId)
      self.postMessage({ ...result, id: req.id } satisfies WorkerResponse)
      return
    }
    if (req.type === 'GROUP_PERIOD_COMPARE') {
      const entry = loadedPacks.get(req.packKey)
      if (!entry) throw new Error(`Facts pack '${req.packKey}' not loaded in worker.`)
      const data = computeGroupPeriodComparisonLocal(entry.pack, {
        splitAtIso: req.splitAtIso,
        censorWindowHours: req.censorWindowHours,
      })
      self.postMessage({
        id: req.id,
        ok: true,
        type: 'GROUP_PERIOD_COMPARE',
        data,
      } satisfies WorkerResponse)
      return
    }
    if (req.type === 'PARTICIPANT_SLICE_COMPARE') {
      const entry = loadedPacks.get(req.packKey)
      if (!entry) throw new Error(`Facts pack '${req.packKey}' not loaded in worker.`)
      const data = computeParticipantSliceLocal(entry.pack, {
        participantId: req.participantId,
        dimension: req.dimension,
        sliceA: req.sliceA,
        sliceB: req.sliceB,
        censorWindowHours: req.censorWindowHours,
        includeLinkedAccounts: req.includeLinkedAccounts,
      })
      self.postMessage({
        id: req.id,
        ok: true,
        type: 'PARTICIPANT_SLICE_COMPARE',
        data,
      } satisfies WorkerResponse)
      return
    }
    if (req.type === 'EVICT_CORPUS') {
      for (const [k, v] of loadedPacks.entries()) {
        if (v.corpusId === req.corpusId) loadedPacks.delete(k)
      }
      await evictOpfsCorpus(req.corpusId)
      self.postMessage({ id: req.id, ok: true, type: 'EVICT_CORPUS' } satisfies WorkerResponse)
      return
    }
  } catch (err) {
    self.postMessage({
      id: req.id,
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    } satisfies WorkerResponse)
  }
}
