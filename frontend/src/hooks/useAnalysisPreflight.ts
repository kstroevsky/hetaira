import { useQuery } from '@tanstack/react-query'

import { fetchAnalysisPreflight } from '../api/client'

export function useAnalysisPreflight({
  corpusId,
  runType,
  includeEncoder,
  selectedMessages,
}: {
  corpusId: string
  runType: string
  includeEncoder?: boolean
  selectedMessages?: number
}) {
  return useQuery({
    queryKey: ['analysis-preflight', corpusId, runType, includeEncoder, selectedMessages],
    queryFn: () => fetchAnalysisPreflight(corpusId, runType, includeEncoder, selectedMessages),
    enabled: Boolean(corpusId),
  })
}
