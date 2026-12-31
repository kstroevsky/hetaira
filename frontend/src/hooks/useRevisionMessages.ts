import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'

import { fetchSnapshotRevisions } from '../api/client'
import type { ScopedSourceTurn } from '../api/types'

/** The server answers for at most this many revisions at once. */
const BATCH = 200

/**
 * Messages by revision id, for results that point at a revision but do not carry its text.
 * Ask only for the revisions on screen, in the snapshot the result was calculated on.
 * `loading` tells a text that is on its way from one that could not be loaded.
 */
export function useRevisionMessages(
  corpusId: string,
  snapshotId: string | undefined,
  revisionIds: ReadonlyArray<string | null | undefined>,
): { messages: ReadonlyMap<string, ScopedSourceTurn>; loading: boolean } {
  const ids = [...new Set(revisionIds.filter((id): id is string => Boolean(id)))].sort()
  const query = useQuery({
    queryKey: ['snapshot-revisions', corpusId, snapshotId, ids],
    queryFn: async ({ signal }) => {
      const batches = Array.from({ length: Math.ceil(ids.length / BATCH) }, (_, index) =>
        ids.slice(index * BATCH, (index + 1) * BATCH),
      )
      const answers = await Promise.all(
        batches.map((batch) => fetchSnapshotRevisions(corpusId, snapshotId!, batch, signal)),
      )
      return answers.flatMap((answer) => answer.items)
    },
    enabled: Boolean(corpusId && snapshotId && ids.length),
    // A revision never changes, so what is already on screen stays while more is loading.
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
  const messages = useMemo(
    () => new Map((query.data ?? []).map((message) => [message.revision_id, message])),
    [query.data],
  )
  return { messages, loading: query.isFetching }
}
