import type { ReactNode } from 'react'

import type {
  EvidenceBasketItem,
  InterpretationLens,
  LiveClaimsResponse,
  SavedInvestigationRead,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { SharedInterpretationCard } from './SharedInterpretationCard'
import { LENS_LABELS } from './ui/lenses'
import { LensRow } from './ui/ReadingKit'

type ClaimCallbacks = {
  basketItems?: EvidenceBasketItem[]
  onRemoveBasketItems?: (
    corpusId: string,
    items: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
  ) => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
}

export function ClaimList({
  items,
  participantNames,
  ...callbacks
}: ClaimCallbacks & {
  items: LiveClaimsResponse['items']
  participantNames: Record<string, string>
}) {
  return (
    <div className="shared-claims-stack">
      {items.map((item) => (
        <SharedInterpretationCard
          key={item.placement_id}
          revision={item.revision}
          evidenceSet={item.evidence_set}
          comparison={item.comparison}
          challenges={item.challenges}
          revisionHistory={item.revision_history}
          liveStatus={item.live_status}
          invalidationReason={item.invalidation_reason}
          invalidatedByEventId={item.invalidated_by_event_id}
          pendingInvalidationEventIds={item.pending_invalidation_event_ids}
          sharedPlacements={item.shared_placements}
          participantNames={participantNames}
          {...callbacks}
        />
      ))}
    </div>
  )
}

/** Saved conclusions about one participant, pair or thread, with the lens that filters them. */
export function ClaimSection({
  label,
  about,
  lensLabel,
  lens,
  claims,
  participantNames,
  onLensChange,
  error,
  ...callbacks
}: ClaimCallbacks & {
  label: string
  /** Prepositional: «об участнике», «о паре», «о ветке». */
  about: string
  lensLabel: string
  lens: InterpretationLens | ''
  claims: LiveClaimsResponse | undefined
  participantNames: Record<string, string>
  onLensChange: (lens: InterpretationLens | '') => void
  error?: ReactNode
}) {
  const items = claims?.items ?? []
  const counts = claims?.lens_counts
  const anyClaim =
    items.length > 0 ||
    (claims?.available_lenses.length ?? 0) > 0 ||
    Object.values(counts ?? {}).some((n) => n > 0)
  return (
    <section className="ov-sec vw-rule" aria-label={label}>
      <h2>
        {items.length > 1 ? 'Выводы' : 'Вывод'} {about}
      </h2>
      {error}
      {anyClaim || lens ? (
        <LensRow label={lensLabel} lens={lens} counts={counts} onChange={onLensChange} />
      ) : null}
      {claims && items.length === 0 ? (
        <div className="vw-none" role="status">
          <h3>
            {lens
              ? `В линзе «${LENS_LABELS[lens]}» выводов ${about} пока нет`
              : `Выводов ${about} пока нет`}
          </h3>
          <p>
            Вывод записывает человек: он опирается на отобранные реплики, и его можно оспорить.
            Всё описание выше от выводов не зависит.
          </p>
        </div>
      ) : null}
      {items.length > 0 ? (
        <ClaimList items={items} participantNames={participantNames} {...callbacks} />
      ) : null}
    </section>
  )
}
