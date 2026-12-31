import { useQuery } from '@tanstack/react-query'
import { Suspense, useDeferredValue, useMemo, useState } from 'react'

import { fetchCorpusParticipants, fetchLiveClaims } from '../api/client'
import { IMMUTABLE_SNAPSHOT_QUERY, LIVE_COORDINATION_QUERY } from '../api/queryOptions'
import type {
  Corpus,
  EvidenceBasketItem,
  InterpretationLens,
  LiveClaimsResponse,
  MessageItem,
  SavedInvestigationRead,
} from '../api/types'
import { LazyOwnerPlanPanel } from '../lazyViews'
import { LazyViewBoundary } from './ui/LazyViewBoundary'
import type { SourceDeepLink } from '../sourceLinkState'
import { ClaimList, ClaimSection } from './ClaimSection'
import { ParticipantPortraitPanel } from './ParticipantPortraitPanel'
import { CollapsibleFold } from './ui/EpistemicMarks'
import { countRu, intRu } from './ui/formatRu'
import { LENS_LABELS } from './ui/lenses'
import { pluralRu } from './ui/pluralRu'
import { ListSearch } from './ui/ReadingKit'
import { WindowedList } from './ui/WindowedList'
import { SkeletonDetail, SkeletonPicks } from './ui/Skeleton'

type GroupLiveFindingsStripProps = {
  corpusId: string
  lens: InterpretationLens | ''
  /** `row` folds the findings into one line; the lens itself is chosen in the portrait above. */
  layout?: 'section' | 'row'
  /** Snapshot-scoped claims already embedded in `group-portrait` (avoids duplicate fetch & S1/S2 skew). */
  prefetchedClaims?: LiveClaimsResponse
  /** When true, rely on `prefetchedClaims` once available rather than issuing an unscoped live-claims fetch. */
  preferPrefetched?: boolean
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
  basketItems?: EvidenceBasketItem[]
  onRemoveBasketItems?: (
    corpusId: string,
    items: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
  ) => void
}

export function GroupLiveFindingsStrip({
  corpusId,
  lens,
  layout = 'section',
  prefetchedClaims,
  preferPrefetched = false,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
  basketItems = [],
  onRemoveBasketItems,
}: GroupLiveFindingsStripProps) {
  const shouldFetch = Boolean(corpusId) && !prefetchedClaims && !preferPrefetched
  const claimsQuery = useQuery({
    queryKey: ['live-claims', corpusId, 'group', '', lens],
    queryFn: ({ signal }) =>
      fetchLiveClaims(
        corpusId,
        { view_type: 'group', ...(lens ? { lens } : {}) },
        signal,
      ),
    enabled: shouldFetch,
    ...LIVE_COORDINATION_QUERY,
  })

  const data = prefetchedClaims ?? claimsQuery.data
  const isLoading = !prefetchedClaims && (preferPrefetched ? false : claimsQuery.isLoading)
  const isError = !prefetchedClaims && claimsQuery.isError
  const participantNames = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of data?.participants ?? []) {
      map[p.id] = p.display_name
    }
    return map
  }, [data?.participants])

  // Render nothing when the corpus has zero live group interpretations and no lens filter is active.
  if (
    !isLoading &&
    !isError &&
    !lens &&
    (!data || (data.items.length === 0 && data.available_lenses.length === 0))
  ) {
    return null
  }

  const items = data?.items ?? []
  const pending = items.filter((item) => item.live_status === 'pending_review').length
  const body = (
    <>
      {isError ? (
        <div className="search-banner error" role="alert">
          Не удалось загрузить выводы группы:{' '}
          {claimsQuery.error instanceof Error ? claimsQuery.error.message : String(claimsQuery.error)}
        </div>
      ) : null}

      <p className="ov-note">
        Интерпретации людей. Каждая ссылается на реплики и может быть оспорена.
      </p>

      {data && data.items.length === 0 && lens ? (
        <div className="search-banner info" role="status">
          В линзе «{LENS_LABELS[lens]}» для группы пока нет принятых выводов.
        </div>
      ) : null}

      <ClaimList
        items={items}
        participantNames={participantNames}
        basketItems={basketItems}
        onRemoveBasketItems={onRemoveBasketItems}
        onOpenSourceAnchor={onOpenSourceAnchor}
        onNavigatePlacement={onNavigatePlacement}
        onOpenSavedInvestigation={onOpenSavedInvestigation}
      />
    </>
  )

  if (layout === 'row') {
    return (
      <CollapsibleFold
        title="Выводы группы"
        takeaway={
          isError ? (
            'не удалось загрузить'
          ) : isLoading ? (
            'загружаем…'
          ) : (
            <>
              {items.length} {pluralRu(items.length, 'вывод', 'вывода', 'выводов')}
              {pending > 0 ? (
                <span className="hx-chip warn">
                  {pending} {pluralRu(pending, 'требует', 'требуют', 'требуют')} пересмотра
                </span>
              ) : null}
            </>
          )
        }
      >
        {body}
      </CollapsibleFold>
    )
  }
  return (
    <section className="ov-sec" aria-label="Живые выводы группы">
      <h2>Выводы группы</h2>
      {body}
    </section>
  )
}

type PeopleInvestigationsViewProps = {
  corpusId: string
  snapshotId?: string
  selectedSubjectId: string
  lens: InterpretationLens | ''
  onSelectSubject: (subjectId: string) => void
  onLensChange: (lens: InterpretationLens | '') => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  basketItems?: EvidenceBasketItem[]
  onRemoveBasketItems?: (
    corpusId: string,
    items: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
  ) => void
  messages?: MessageItem[]
  hasWorkspaceMessages?: boolean
  onOpenMessage?: (messageId: string) => void
  corpora?: Corpus[]
  planOpen?: boolean
  suggestedOwnerId?: string
  onPlanOpenChange?: (open: boolean, suggestedOwnerId?: string) => void
}

export function PeopleInvestigationsView({
  corpusId,
  snapshotId,
  selectedSubjectId,
  lens,
  onSelectSubject,
  onLensChange,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
  onPinEvidence,
  basketItems = [],
  onRemoveBasketItems,
  messages,
  hasWorkspaceMessages = false,
  onOpenMessage,
  corpora = [],
  planOpen = false,
  suggestedOwnerId,
  onPlanOpenChange,
}: PeopleInvestigationsViewProps) {
  const [localPlanOpen, setLocalPlanOpen] = useState(false)
  const [localSuggestedOwnerId, setLocalSuggestedOwnerId] = useState<string | undefined>()
  const planVisible = onPlanOpenChange ? planOpen : localPlanOpen
  const planOwnerId = onPlanOpenChange ? suggestedOwnerId : localSuggestedOwnerId
  const setPlanVisible = (open: boolean, ownerId?: string) => {
    if (onPlanOpenChange) onPlanOpenChange(open, ownerId)
    else {
      setLocalPlanOpen(open)
      setLocalSuggestedOwnerId(ownerId)
    }
  }
  // Prefer lightweight cached /participants roster; fall back to /live-claims only when absent.
  const participantsQuery = useQuery({
    queryKey: ['corpus-participants', corpusId, snapshotId ?? ''],
    queryFn: ({ signal }) => fetchCorpusParticipants(corpusId, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })
  const useLegacyRoster = participantsQuery.isSuccess && participantsQuery.data === null
  const rosterQuery = useQuery({
    queryKey: ['live-claims', corpusId, 'participant', '', ''],
    queryFn: ({ signal }) => fetchLiveClaims(corpusId, { view_type: 'participant' }, signal),
    enabled: Boolean(corpusId) && useLegacyRoster,
    ...LIVE_COORDINATION_QUERY,
  })

  const [participantFilter, setParticipantFilter] = useState('')
  const deferredParticipantFilter = useDeferredValue(participantFilter)
  const rosterIsSuccess =
    (participantsQuery.isSuccess && participantsQuery.data !== null) ||
    (useLegacyRoster && rosterQuery.isSuccess)
  const rosterIsError = participantsQuery.isError || (useLegacyRoster && rosterQuery.isError)
  const rosterError = participantsQuery.isError ? participantsQuery.error : rosterQuery.error
  const rosterIsLoading =
    participantsQuery.isLoading || (useLegacyRoster && rosterQuery.isLoading)

  const participants = useMemo(
    () =>
      participantsQuery.data?.participants ??
      (rosterQuery.data?.participants ?? []).map((p) => ({
        ...p,
        snapshot_message_count: undefined as number | undefined,
      })),
    [participantsQuery.data?.participants, rosterQuery.data?.participants],
  )
  const filteredParticipants = useMemo(() => {
    const q = deferredParticipantFilter.trim().toLowerCase()
    if (!q) return participants
    return participants.filter((p) => p.display_name.toLowerCase().includes(q))
  }, [participants, deferredParticipantFilter])
  const effectiveSubjectId = rosterIsSuccess
    ? participants.some((p) => p.id === selectedSubjectId)
      ? selectedSubjectId
      : (participants[0]?.id ?? '')
    : selectedSubjectId

  const claimsQuery = useQuery({
    queryKey: ['live-claims', corpusId, 'participant', effectiveSubjectId, lens],
    queryFn: ({ signal }) =>
      fetchLiveClaims(
        corpusId,
        {
          view_type: 'participant',
          ...(effectiveSubjectId ? { subject_id: effectiveSubjectId } : {}),
          ...(lens ? { lens } : {}),
        },
        signal,
      ),
    enabled: Boolean(corpusId && effectiveSubjectId),
    ...LIVE_COORDINATION_QUERY,
  })

  const participantNames = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of participants) {
      map[p.id] = p.display_name
    }
    return map
  }, [participants])

  const selectedParticipant = participants.find((p) => p.id === effectiveSubjectId)
  const data = claimsQuery.data

  const messageCountsBySender = useMemo(() => {
    const counts = new Map<string, number>()
    if (!messages) return counts
    for (const m of messages) {
      if (m.sender_id) {
        counts.set(m.sender_id, (counts.get(m.sender_id) ?? 0) + 1)
      }
    }
    return counts
  }, [messages])

  const query = participantFilter.trim()

  return (
    <main className="vw-page" aria-label="Портреты участников и связанные выводы">
      <div className="vw-list">
        <h2>
          Участники {rosterIsSuccess ? <small>{participants.length}</small> : null}
        </h2>
        <button
          type="button"
          className="vw-btn"
          aria-pressed={planVisible}
          onClick={() => setPlanVisible(!planVisible)}
        >
          Мой план
        </button>
        {participants.length > 3 ? (
          <ListSearch
            label="Фильтр участников"
            clearLabel="Очистить фильтр участников"
            placeholder="Имя участника"
            value={participantFilter}
            onChange={setParticipantFilter}
          />
        ) : null}
        {rosterIsError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить участников:{' '}
            {rosterError instanceof Error ? rosterError.message : String(rosterError)}
          </div>
        ) : rosterIsLoading ? (
          <SkeletonPicks label="Загружаем участников…" avatar search />
        ) : participants.length === 0 ? (
          <p className="ov-note">Участников с установленным именем пока нет.</p>
        ) : filteredParticipants.length === 0 ? null : (
          <WindowedList
            className="vw-picks"
            role="listbox"
            ariaLabel="Выбор участника"
            items={filteredParticipants}
            getKey={(p) => p.id}
            selectedKey={effectiveSubjectId}
            renderItem={(p) => {
              const msgCount =
                p.snapshot_message_count !== undefined
                  ? p.snapshot_message_count
                  : messageCountsBySender.get(p.id)
              return (
                <button
                  key={p.id}
                  type="button"
                  role="option"
                  aria-selected={p.id === effectiveSubjectId}
                  onClick={() => onSelectSubject(p.id)}
                >
                  <span className="vw-av" aria-hidden="true">
                    {p.initials}
                  </span>
                  <span className="vw-pick-text">{p.display_name}</span>
                  {msgCount !== undefined ? (
                    <span className="vw-n" aria-hidden="true">
                      {intRu(msgCount)}
                    </span>
                  ) : null}
                </button>
              )
            }}
          />
        )}
        {query && participants.length > 0 && filteredParticipants.length === 0 ? (
          <div className="vw-form" role="status">
            <h3>Никого не нашли</h3>
            <p className="ov-note">
              Среди {countRu(participants.length, 'аккаунта', 'аккаунтов', 'аккаунтов')} снимка нет
              имени «{query}». Реплики без автора здесь не показываются, ищите их в источнике.
            </p>
            <div>
              <button type="button" className="vw-btn sm" onClick={() => setParticipantFilter('')}>
                Сбросить фильтр
              </button>
            </div>
          </div>
        ) : null}
      </div>

      <div className="vw-main">
        {planVisible ? (
          <LazyViewBoundary resetKey={`${corpusId}:owner-plan`}>
            <Suspense fallback={<SkeletonDetail label="Загружаем план…" />}>
              <LazyOwnerPlanPanel
                corpusId={corpusId}
                snapshotId={snapshotId}
                corpora={corpora}
                suggestedParticipantId={planOwnerId}
                onClose={() => setPlanVisible(false)}
              />
            </Suspense>
          </LazyViewBoundary>
        ) : effectiveSubjectId ? (
          <ParticipantPortraitPanel
            key={`${corpusId}:${effectiveSubjectId}`}
            corpusId={corpusId}
            participantId={effectiveSubjectId}
            participantName={selectedParticipant?.display_name}
            snapshotId={snapshotId}
            lens={lens}
            onOpenSourceAnchor={onOpenSourceAnchor}
            onNavigatePlacement={onNavigatePlacement}
            onPinEvidence={onPinEvidence}
            messages={messages}
            hasWorkspaceMessages={hasWorkspaceMessages}
            onOpenMessage={onOpenMessage}
            onMarkAsMe={() => setPlanVisible(true, effectiveSubjectId)}
          >
            <ClaimSection
              label="Живые выводы об участнике"
              about="об участнике"
              lensLabel="Линзы портрета участника"
              lens={lens}
              claims={data}
              participantNames={participantNames}
              onLensChange={onLensChange}
              error={
                claimsQuery.isError ? (
                  <div className="search-banner error" role="alert">
                    Не удалось загрузить выводы об участнике:{' '}
                    {claimsQuery.error instanceof Error
                      ? claimsQuery.error.message
                      : String(claimsQuery.error)}
                  </div>
                ) : null
              }
              basketItems={basketItems}
              onRemoveBasketItems={onRemoveBasketItems}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onNavigatePlacement={onNavigatePlacement}
              onOpenSavedInvestigation={onOpenSavedInvestigation}
            />
          </ParticipantPortraitPanel>
        ) : rosterIsSuccess ? (
          <div className="vw-none">
            <h3>Портретов пока нет</h3>
            <p>Портрет появится, когда в снимке будут сообщения с установленным автором.</p>
          </div>
        ) : rosterIsLoading ? (
          <SkeletonDetail />
        ) : null}
      </div>
    </main>
  )
}
