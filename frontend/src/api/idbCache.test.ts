import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

it('empties both stores of the existing cache database on upgrade', async () => {
  const stores = new Map<string, string[]>([
    ['entries', ['old portrait']],
    ['corpus_epochs', ['old epoch']],
  ])
  const opened: Array<{ name: string; version: number }> = []
  const db = {
    objectStoreNames: { contains: (name: string) => stores.has(name) },
    createObjectStore: vi.fn(),
    transaction: () => {
      throw new Error('not needed')
    },
  }
  vi.stubGlobal('indexedDB', {
    open: (name: string, version: number) => {
      opened.push({ name, version })
      const req = {
        result: db,
        transaction: {
          objectStore: (store: string) => ({ clear: () => stores.set(store, []) }),
        },
        onupgradeneeded: () => {},
        onsuccess: () => {},
        onerror: () => {},
      }
      queueMicrotask(() => {
        if (version > 1) req.onupgradeneeded()
        req.onsuccess()
      })
      return req
    },
  })

  const { clearIdbEntriesForCorpus } = await import('./idbCache')
  await clearIdbEntriesForCorpus('corpus-a')

  expect(opened).toHaveLength(1)
  expect(opened[0].name).toBe('hetaira-query-cache-v1')
  expect(opened[0].version).toBeGreaterThan(1)
  expect(stores.get('entries')).toEqual([])
  expect(stores.get('corpus_epochs')).toEqual([])
  expect(db.createObjectStore).not.toHaveBeenCalled()
})
