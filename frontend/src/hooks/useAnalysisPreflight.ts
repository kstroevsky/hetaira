import { useQuery } from '@tanstack/react-query'

import { fetchAnalysisPreflight } from '../api/client'
import { LIVE_COORDINATION_QUERY } from '../api/queryOptions'

export function useAnalysisPreflight({
  corpusId,
  runType,
  includeEncoder,
  selectedMessages,
  enabled = true,
}: {
  corpusId: string
  runType: string
  includeEncoder?: boolean
  selectedMessages?: number
  enabled?: boolean
}) {
  return useQuery({
    queryKey: ['analysis-preflight', corpusId, runType, includeEncoder, selectedMessages],
    queryFn: ({ signal }) =>
      fetchAnalysisPreflight(corpusId, runType, includeEncoder, selectedMessages, signal),
    enabled: Boolean(corpusId && enabled),
    ...LIVE_COORDINATION_QUERY,
  })
}
