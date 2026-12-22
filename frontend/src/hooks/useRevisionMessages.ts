import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'

import { fetchConversationGraph } from '../api/client'

/**
 * Messages by revision id, for results that point at a revision but do not carry its text.
 * A revision never changes, so its text is right whichever run returned it. The endpoint
 * returns the first 250 messages: a missing one is not loaded, not absent.
 */
export function useRevisionMessages(corpusId: string) {
  const { data } = useQuery({
    queryKey: ['conversation-graph-messages', corpusId],
    queryFn: () => fetchConversationGraph(corpusId),
    enabled: Boolean(corpusId),
    retry: false,
    staleTime: 60_000,
  })
  return useMemo(
    () => new Map((data?.messages ?? []).map((message) => [message.revision_id, message])),
    [data],
  )
}
