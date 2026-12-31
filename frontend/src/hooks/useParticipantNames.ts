import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'

import { fetchRelationshipPairs } from '../api/client'

/** Names for participant ids. An id without a known name is said to be unknown, never guessed. */
export function useParticipantNames(corpusId: string, snapshotId?: string) {
  const { data } = useQuery({
    queryKey: ['relationship-pairs', corpusId, snapshotId ?? ''],
    queryFn: ({ signal }) => fetchRelationshipPairs(corpusId, snapshotId, signal),
    enabled: Boolean(corpusId),
    retry: false,
    staleTime: 60_000,
  })
  const names = useMemo(
    () => new Map((data?.participants ?? []).map((item) => [item.id, item.display_name])),
    [data],
  )
  return useCallback(
    (id: string) => names.get(id) ?? `Участник без имени (${id.slice(0, 6)})`,
    [names],
  )
}
