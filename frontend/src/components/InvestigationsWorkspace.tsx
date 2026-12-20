import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, BookOpen, GitBranch, Users } from 'lucide-react'
import { useMemo } from 'react'

import {
  fetchLiveClaims,
  fetchSavedInvestigation,
  fetchSavedInvestigations,
} from '../api/client'
import type { InterpretationLens, SavedInvestigationRead } from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { SharedInterpretationCard } from './SharedInterpretationCard'

const LENS_LABELS: Record<InterpretationLens, string> = {
  intellectual: 'Интеллектуальная',
  social: 'Социальная',
  relational: 'Отношенческая',
  cultural: 'Культурная',
  personal: 'Личная',
  historical: 'Историческая',
}

const ALL_LENSES: InterpretationLens[] = [
  'intellectual',
  'social',
  'relational',
  'cultural',
  'personal',
  'historical',
]

type GroupLiveFindingsStripProps = {
  corpusId: string
  lens: InterpretationLens | ''
  onLensChange: (lens: InterpretationLens | '') => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant',
    subjectId: string | null,
    lens: InterpretationLens,
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
}

export function GroupLiveFindingsStrip({
  corpusId,
  lens,
  onLensChange,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
}: GroupLiveFindingsStripProps) {
  const claimsQuery = useQuery({
    queryKey: ['live-claims', corpusId, 'group', '', lens],
    queryFn: ({ signal }) =>
      fetchLiveClaims(
        corpusId,
        { view_type: 'group', ...(lens ? { lens } : {}) },
        signal,
      ),
    enabled: Boolean(corpusId),
  })

  const data = claimsQuery.data
  const participantNames = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of data?.participants ?? []) {
      map[p.id] = p.display_name
    }
    return map
  }, [data?.participants])

  // Render nothing when the corpus has zero live group interpretations and no lens filter is active.
  if (
    !claimsQuery.isLoading &&
    !claimsQuery.isError &&
    !lens &&
    (!data || (data.items.length === 0 && data.available_lenses.length === 0))
  ) {
    return null
  }

  return (
    <section className="shared-findings-section" aria-label="Живые выводы группы">
      <div className="shared-section-header">
        <div>
          <span className="panel-kicker">СВЯЗАННЫЕ ИНТЕРПРЕТАЦИИ</span>
          <h2>Выводы и сравнения группы</h2>
        </div>
        <div className="lens-switcher" role="tablist" aria-label="Линзы анализа группы">
          <button
            type="button"
            className={lens === '' ? 'lens-pill active' : 'lens-pill'}
            onClick={() => onLensChange('')}
          >
            Все линзы
          </button>
          {ALL_LENSES.map((item) => {
            const hasClaims = (data?.available_lenses ?? []).includes(item)
            return (
              <button
                key={item}
                type="button"
                className={`${lens === item ? 'lens-pill active' : 'lens-pill'}${hasClaims ? ' has-data' : ''}`}
                onClick={() => onLensChange(item)}
              >
                {LENS_LABELS[item]}
              </button>
            )
          })}
        </div>
      </div>

      {claimsQuery.isError ? (
        <div className="search-banner error" role="alert">
          Не удалось загрузить выводы группы:{' '}
          {claimsQuery.error instanceof Error ? claimsQuery.error.message : String(claimsQuery.error)}
        </div>
      ) : null}

      {data && data.items.length === 0 && lens ? (
        <div className="search-banner info" role="status">
          В линзе «{LENS_LABELS[lens]}» для группы пока нет принятых выводов.
        </div>
      ) : null}

      <div className="shared-claims-stack">
        {(data?.items ?? []).map((item) => (
          <SharedInterpretationCard
            key={item.placement_id}
            revision={item.revision}
            evidenceSet={item.evidence_set}
            comparison={item.comparison}
            challenges={item.challenges}
            revisionHistory={item.revision_history}
            liveStatus={item.live_status}
            invalidationReason={item.invalidation_reason}
            sharedPlacements={item.shared_placements}
            participantNames={participantNames}
            onOpenSourceAnchor={onOpenSourceAnchor}
            onNavigatePlacement={onNavigatePlacement}
            onOpenSavedInvestigation={onOpenSavedInvestigation}
          />
        ))}
      </div>
    </section>
  )
}

type PeopleInvestigationsViewProps = {
  corpusId: string
  selectedSubjectId: string
  lens: InterpretationLens | ''
  onSelectSubject: (subjectId: string) => void
  onLensChange: (lens: InterpretationLens | '') => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant',
    subjectId: string | null,
    lens: InterpretationLens,
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
}

export function PeopleInvestigationsView({
  corpusId,
  selectedSubjectId,
  lens,
  onSelectSubject,
  onLensChange,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
}: PeopleInvestigationsViewProps) {
  // Fetch participant roster first (or all participant placements)
  const rosterQuery = useQuery({
    queryKey: ['live-claims', corpusId, 'participant', '', ''],
    queryFn: ({ signal }) => fetchLiveClaims(corpusId, { view_type: 'participant' }, signal),
    enabled: Boolean(corpusId),
  })

  const participants = useMemo(
    () => rosterQuery.data?.participants ?? [],
    [rosterQuery.data?.participants],
  )
  const effectiveSubjectId = participants.some((p) => p.id === selectedSubjectId)
    ? selectedSubjectId
    : (participants[0]?.id ?? '')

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
    enabled: Boolean(corpusId && rosterQuery.isSuccess && effectiveSubjectId),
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

  return (
    <main className="investigations-page" aria-label="Портреты участников и связанные выводы">
      <div className="investigations-sidebar-col">
        <div className="section-title-row">
          <Users aria-hidden="true" size={16} />
          <h2>Участники ({participants.length})</h2>
        </div>
        {participants.length === 0 ? (
          <p className="muted-note">В текущем корпусе пока нет сопоставленных участников.</p>
        ) : (
          <div className="participant-selector-list" role="listbox" aria-label="Выбор участника">
            {participants.map((p) => (
              <button
                key={p.id}
                type="button"
                role="option"
                aria-selected={p.id === effectiveSubjectId}
                className={
                  p.id === effectiveSubjectId ? 'participant-pick-btn active' : 'participant-pick-btn'
                }
                onClick={() => onSelectSubject(p.id)}
              >
                <span className="avatar-badge">{p.initials}</span>
                <span>{p.display_name}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="investigations-main-col">
        <div className="shared-section-header">
          <div>
            <span className="panel-kicker">КОНТЕКСТНЫЙ ПОРТРЕТ</span>
            <h2>
              {selectedParticipant
                ? `Участник: ${selectedParticipant.display_name}`
                : 'Выберите участника'}
            </h2>
          </div>
          <div className="lens-switcher" role="tablist" aria-label="Линзы портрета участника">
            <button
              type="button"
              className={lens === '' ? 'lens-pill active' : 'lens-pill'}
              onClick={() => onLensChange('')}
            >
              Все линзы
            </button>
            {ALL_LENSES.map((item) => {
              const hasClaims = (data?.available_lenses ?? []).includes(item)
              return (
                <button
                  key={item}
                  type="button"
                  className={`${lens === item ? 'lens-pill active' : 'lens-pill'}${hasClaims ? ' has-data' : ''}`}
                  onClick={() => onLensChange(item)}
                >
                  {LENS_LABELS[item]}
                </button>
              )
            })}
          </div>
        </div>

        {claimsQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить выводы об участнике:{' '}
            {claimsQuery.error instanceof Error
              ? claimsQuery.error.message
              : String(claimsQuery.error)}
          </div>
        ) : null}

        {effectiveSubjectId && data && data.items.length === 0 ? (
          <div className="search-banner info" role="status">
            {lens
              ? `В линзе «${LENS_LABELS[lens]}» для участника ${selectedParticipant?.display_name ?? effectiveSubjectId} пока нет подтверждённых выводов (область ограничена этим участником и линзой).`
              : `Для участника ${selectedParticipant?.display_name ?? effectiveSubjectId} пока нет живых выводов.`}
          </div>
        ) : null}

        <div className="shared-claims-stack">
          {(data?.items ?? []).map((item) => (
            <SharedInterpretationCard
              key={item.placement_id}
              revision={item.revision}
              evidenceSet={item.evidence_set}
              comparison={item.comparison}
              challenges={item.challenges}
              revisionHistory={item.revision_history}
              liveStatus={item.live_status}
              invalidationReason={item.invalidation_reason}
              sharedPlacements={item.shared_placements}
              participantNames={participantNames}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onNavigatePlacement={onNavigatePlacement}
              onOpenSavedInvestigation={onOpenSavedInvestigation}
            />
          ))}
        </div>
      </div>
    </main>
  )
}

type SavedInvestigationsViewProps = {
  corpusId: string
  selectedInvestigationId: string
  onSelectInvestigation: (investigationId: string) => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant',
    subjectId: string | null,
    lens: InterpretationLens,
  ) => void
}

export function SavedInvestigationsView({
  corpusId,
  selectedInvestigationId,
  onSelectInvestigation,
  onOpenSourceAnchor,
  onNavigatePlacement,
}: SavedInvestigationsViewProps) {
  const listQuery = useQuery({
    queryKey: ['saved-investigations', corpusId],
    queryFn: ({ signal }) => fetchSavedInvestigations(corpusId, signal),
    enabled: Boolean(corpusId),
  })

  const items = useMemo(() => listQuery.data ?? [], [listQuery.data])
  const effectiveId = items.some((inv) => inv.id === selectedInvestigationId)
    ? selectedInvestigationId
    : (items[0]?.id ?? '')

  const detailQuery = useQuery({
    queryKey: ['saved-investigation', corpusId, effectiveId],
    queryFn: ({ signal }) => fetchSavedInvestigation(corpusId, effectiveId, signal),
    enabled: Boolean(corpusId && listQuery.isSuccess && effectiveId),
  })

  const detail = detailQuery.data

  return (
    <main className="investigations-page" aria-label="Сохранённые расследования">
      <div className="investigations-sidebar-col">
        <div className="section-title-row">
          <BookOpen aria-hidden="true" size={16} />
          <h2>Расследования ({items.length})</h2>
        </div>
        {items.length === 0 ? (
          <p className="muted-note">
            Сохранённых расследований пока нет. Вы можете закрепить любой вывод из разделов «Обзор»
            или «Участники».
          </p>
        ) : (
          <div className="saved-inv-list" role="listbox" aria-label="Список расследований">
            {items.map((inv) => (
              <button
                key={inv.id}
                type="button"
                role="option"
                aria-selected={inv.id === effectiveId}
                className={inv.id === effectiveId ? 'saved-inv-item active' : 'saved-inv-item'}
                onClick={() => onSelectInvestigation(inv.id)}
              >
                <strong>{inv.title}</strong>
                <span className="muted-note">
                  снимок {inv.pinned_snapshot_id.slice(0, 8)}
                  {inv.newer_snapshot_available ? ' · есть новый снимок' : ''}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="investigations-main-col">
        {detailQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось открыть расследование:{' '}
            {detailQuery.error instanceof Error
              ? detailQuery.error.message
              : String(detailQuery.error)}
          </div>
        ) : null}

        {detail ? (
          <div className="saved-inv-detail">
            <div className="shared-section-header">
              <div>
                <span className="panel-kicker">ЗАКРЕПЛЁННОЕ РАССЛЕДОВАНИЕ</span>
                <h2>{detail.title}</h2>
                <p className="shared-claim-meta">
                  <strong>Вопрос:</strong> {detail.question}
                </p>
              </div>
              <div className="shared-claim-badges">
                <span className="revision-chip">
                  Закреплённый снимок {detail.pinned_snapshot_id.slice(0, 8)}
                </span>
                {detail.pinned_snapshot_manifest_hash ? (
                  <span className="revision-chip">
                    manifest {detail.pinned_snapshot_manifest_hash.slice(0, 10)}…
                  </span>
                ) : null}
              </div>
            </div>

            {detail.newer_snapshot_available ? (
              <div className="search-banner partial" role="status">
                <AlertTriangle aria-hidden="true" size={16} />
                <div>
                  <strong>Доступен более новый снимок корпуса</strong> (
                  <code>{detail.latest_snapshot_id?.slice(0, 8)}</code>). Это сохранённое
                  расследование воспроизводит исходные данные закреплённого снимка{' '}
                  <code>{detail.pinned_snapshot_id.slice(0, 8)}</code> без подмены.
                </div>
              </div>
            ) : null}

            {detail.live_claim_status_changed ? (
              <div className="search-banner info" role="status">
                <GitBranch aria-hidden="true" size={16} />
                <div>
                  <strong>Живые выводы обновились после сохранения:</strong> ниже показаны
                  закреплённые исторические ревизии, с отдельным указанием актуального живого
                  статуса.
                </div>
              </div>
            ) : null}

            {detail.notes ? (
              <p className="shared-claim-meta">
                <strong>Заметки:</strong> {detail.notes}
              </p>
            ) : null}

            <div className="shared-claims-stack">
              {detail.pinned_revisions.map((pinned) => (
                <SharedInterpretationCard
                  key={pinned.revision.id}
                  revision={pinned.revision}
                  evidenceSet={pinned.evidence_set}
                  comparison={pinned.comparison}
                  challenges={pinned.challenges}
                  revisionHistory={pinned.revision_history}
                  readOnlyPinned
                  pinnedLiveState={pinned.live_state}
                  onOpenSourceAnchor={onOpenSourceAnchor}
                  onNavigatePlacement={onNavigatePlacement}
                />
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </main>
  )
}
