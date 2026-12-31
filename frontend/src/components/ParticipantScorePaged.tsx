import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { fetchParticipantScore } from '../api/client'
import type { ParticipantScore } from '../api/types'
import { ParticipantScoreSvg, type ParticipantScoreSvgProps } from './ui/ParticipantScoreSvg'

type ParticipantScorePagedProps = Omit<ParticipantScoreSvgProps, 'score' | 'pager'> & {
  corpusId: string
  snapshotId: string
  includeLinkedAccounts: boolean
  /** The latest page, which the portrait already carries. */
  latest: ParticipantScore
}

/** The score with its older pages. Give it a `key` so that a new subject starts from the latest. */
export function ParticipantScorePaged({
  corpusId,
  snapshotId,
  includeLinkedAccounts,
  latest,
  ...chart
}: ParticipantScorePagedProps) {
  const [page, setPage] = useState(0)
  const older = useQuery({
    // Under the portrait's root, so that whatever drops a portrait drops its pages.
    queryKey: [
      'participant-portrait',
      corpusId,
      chart.participantId,
      'score',
      snapshotId,
      includeLinkedAccounts ? 'cluster' : 'single',
      page,
    ],
    queryFn: ({ signal }) =>
      fetchParticipantScore(
        corpusId,
        chart.participantId,
        { snapshotId, page, includeLinkedAccounts },
        signal,
      ),
    enabled: page > 0,
    placeholderData: keepPreviousData,
  })

  const score = page === 0 ? latest : (older.data ?? latest)
  const loading = page > 0 && older.isFetching

  return (
    <ParticipantScoreSvg
      {...chart}
      score={score}
      pager={{
        loading,
        error: page > 0 && older.isError,
        onOlder: () => setPage(page + 1),
        onNewer: () => setPage(page - 1),
        onRetry: () => void older.refetch(),
        atLatest: page === 0,
      }}
    />
  )
}
