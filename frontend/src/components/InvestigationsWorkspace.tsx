import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  BookOpen,
  BookmarkPlus,
  GitBranch,
  RefreshCw,
} from 'lucide-react'
import { useMemo, useRef, useState } from 'react'

import {
  fetchLiveClaims,
  fetchSavedInvestigation,
  fetchSavedInvestigationDiff,
  fetchSavedInvestigations,
  refreshSavedInvestigation,
} from '../api/client'
import type {
  EvidenceBasketItem,
  InterpretationLens,
  MessageItem,
  SavedInvestigationRead,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { ClaimList, ClaimSection } from './ClaimSection'
import { ParticipantPortraitPanel } from './ParticipantPortraitPanel'
import { SharedInterpretationCard } from './SharedInterpretationCard'
import { CollapsibleFold } from './ui/EpistemicMarks'
import { countRu, intRu } from './ui/formatRu'
import { LENS_LABELS } from './ui/lenses'
import { pluralRu } from './ui/pluralRu'
import { ListSearch } from './ui/ReadingKit'

type GroupLiveFindingsStripProps = {
  corpusId: string
  lens: InterpretationLens | ''
  /** `row` folds the findings into one line; the lens itself is chosen in the portrait above. */
  layout?: 'section' | 'row'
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
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
  basketItems = [],
  onRemoveBasketItems,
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

  const items = data?.items ?? []
  const pending = items.filter((item) => item.live_status === 'pending_review').length
  const body = (
    <>
      {claimsQuery.isError ? (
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
          claimsQuery.isError ? (
            'не удалось загрузить'
          ) : claimsQuery.isLoading ? (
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
  onOpenMessage?: (messageId: string) => void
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
  onOpenMessage,
}: PeopleInvestigationsViewProps) {
  // Fetch participant roster first (or all participant placements)
  const rosterQuery = useQuery({
    queryKey: ['live-claims', corpusId, 'participant', '', ''],
    queryFn: ({ signal }) => fetchLiveClaims(corpusId, { view_type: 'participant' }, signal),
    enabled: Boolean(corpusId),
  })

  const [participantFilter, setParticipantFilter] = useState('')
  const participants = useMemo(
    () => rosterQuery.data?.participants ?? [],
    [rosterQuery.data?.participants],
  )
  const filteredParticipants = useMemo(() => {
    const q = participantFilter.trim().toLowerCase()
    if (!q) return participants
    return participants.filter((p) => p.display_name.toLowerCase().includes(q))
  }, [participants, participantFilter])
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
          Участники <small>{participants.length}</small>
        </h2>
        {participants.length > 3 ? (
          <ListSearch
            label="Фильтр участников"
            clearLabel="Очистить фильтр участников"
            placeholder="Имя участника"
            value={participantFilter}
            onChange={setParticipantFilter}
          />
        ) : null}
        {rosterQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить участников:{' '}
            {rosterQuery.error instanceof Error
              ? rosterQuery.error.message
              : String(rosterQuery.error)}
          </div>
        ) : rosterQuery.isLoading ? (
          <p className="ov-note">Загружаем…</p>
        ) : participants.length === 0 ? (
          <p className="ov-note">Участников с установленным именем пока нет.</p>
        ) : filteredParticipants.length === 0 ? null : (
          <div className="vw-picks" role="listbox" aria-label="Выбор участника">
            {filteredParticipants.map((p) => {
              const msgCount = messageCountsBySender.get(p.id)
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
            })}
          </div>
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
        {effectiveSubjectId ? (
          <>
            <ParticipantPortraitPanel
              corpusId={corpusId}
              participantId={effectiveSubjectId}
              participantName={selectedParticipant?.display_name}
              snapshotId={snapshotId}
              lens={lens}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onNavigatePlacement={onNavigatePlacement}
              onPinEvidence={onPinEvidence}
              messages={messages}
              onOpenMessage={onOpenMessage}
            />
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
          </>
        ) : rosterQuery.isSuccess ? (
          <div className="vw-none">
            <h3>Портретов пока нет</h3>
            <p>Портрет появится, когда в снимке будут сообщения с установленным автором.</p>
          </div>
        ) : null}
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
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  basketCount?: number
  onOpenComposer?: () => void
}

const CHANGE_STATUS_LABELS: Record<string, string> = {
  unchanged: 'Без изменений',
  strengthened: 'Усилено',
  weakened: 'Ослаблено / сужено',
  superseded: 'Заменено ревизией',
  invalidated_pending_review: 'Требует пересмотра',
  snapshot_expanded: 'Новый снимок',
}

const CAUSE_LABELS: Record<string, string> = {
  none: 'нет изменений',
  human_review: 'проверка рецензента',
  new_snapshot: 'новый снимок корпуса',
  both: 'проверка и новый снимок',
}

export function SavedInvestigationsView({
  corpusId,
  selectedInvestigationId,
  onSelectInvestigation,
  onOpenSourceAnchor,
  onNavigatePlacement,
  basketCount = 0,
  onOpenComposer,
}: SavedInvestigationsViewProps) {
  const queryClient = useQueryClient()
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId
  const [diffScope, setDiffScope] = useState<string>('')
  const [refreshErrorState, setRefreshErrorState] = useState<{
    scope: string
    message: string
  } | null>(null)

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
  const currentScope = `${corpusId}:${detail?.id ?? ''}`
  const diffActive = Boolean(detail && diffScope === currentScope)
  const refreshError = refreshErrorState?.scope === currentScope ? refreshErrorState.message : null

  const diffQuery = useQuery({
    queryKey: ['saved-investigation-diff', corpusId, detail?.id ?? ''],
    queryFn: ({ signal }) => fetchSavedInvestigationDiff(corpusId, detail!.id, undefined, signal),
    enabled: diffActive,
  })

  const refreshMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      investigationId: string
      targetSnapshotId: string
      scope: string
    }) =>
      refreshSavedInvestigation(vars.corpusId, vars.investigationId, {
        target_snapshot_id: vars.targetSnapshotId,
      }),
    onSuccess: async (res, vars) => {
      setRefreshErrorState(null)
      setDiffScope('')
      await queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] })
      if (activeCorpusRef.current === vars.corpusId) {
        onSelectInvestigation(res.refreshed_investigation.id)
      }
    },
    onError: (err, vars) => {
      setRefreshErrorState({
        scope: vars.scope,
        message: err instanceof Error ? err.message : String(err),
      })
    },
  })

  return (
    <main className="investigations-page" aria-label="Сохранённые расследования">
      <div className="investigations-sidebar-col">
        <div className="section-title-row">
          <BookOpen aria-hidden="true" size={16} />
          <h2>Расследования ({items.length})</h2>
        </div>
        {onOpenComposer ? (
          <button
            type="button"
            className="primary-btn composer-launch-btn"
            onClick={onOpenComposer}
          >
            <BookmarkPlus aria-hidden="true" size={15} /> Собрать исследование
            {basketCount > 0 ? ` (${basketCount})` : ''}
          </button>
        ) : null}
        {listQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить список расследований:{' '}
            {listQuery.error instanceof Error ? listQuery.error.message : String(listQuery.error)}
          </div>
        ) : null}
        {items.length === 0 && !listQuery.isLoading && !listQuery.isError ? (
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
                onClick={() => {
                  setDiffScope('')
                  setRefreshErrorState(null)
                  onSelectInvestigation(inv.id)
                }}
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

        {items.length === 0 && !listQuery.isLoading && !listQuery.isError ? (
          <section className="empty-workspace-card" aria-label="Как начать расследование">
            <div className="empty-workspace-icon">
              <BookOpen aria-hidden="true" size={24} />
            </div>
            <h3>Сохранённых расследований пока нет</h3>
            <p>
              Расследование фиксирует исследовательский вопрос, закреплённые фрагменты переписки,
              сравнения по периодам или группам и снимок архива, чтобы выводы оставались
              воспроизводимыми даже после новых импортов.
            </p>
            <ol className="empty-workspace-steps">
              <li>
                Откройте <strong>«Обзор»</strong>, <strong>«Участники»</strong> или поиск по архиву
                и нажмите <strong>«В доказательства»</strong> у интересных сообщений.
              </li>
              <li>
                Нажмите <strong>«Собрать исследование»</strong>, чтобы сформулировать вывод и
                закрепить его за текущим снимком.
              </li>
            </ol>
            {onOpenComposer ? (
              <button
                type="button"
                className="primary-btn"
                onClick={onOpenComposer}
              >
                <BookmarkPlus aria-hidden="true" size={15} /> Собрать первое расследование
                {basketCount > 0 ? ` (${basketCount})` : ''}
              </button>
            ) : null}
          </section>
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
                <button
                  type="button"
                  className="evidence-jump-btn"
                  onClick={() => {
                    setRefreshErrorState(null)
                    setDiffScope(diffActive ? '' : currentScope)
                  }}
                >
                  <RefreshCw aria-hidden="true" size={14} />{' '}
                  {diffActive ? 'Скрыть проверку обновлений' : 'Проверить обновления'}
                </button>
              </div>
            </div>

            {diffActive ? (
              <section
                className="atlas-card refresh-diff-panel"
                aria-label="Сравнение изменений расследования"
              >
                <h3>Что изменилось после сохранения</h3>
                {diffQuery.isLoading ? (
                  <p className="muted-note">Сравниваем закреплённые ревизии и зависимости…</p>
                ) : null}
                {diffQuery.isError ? (
                  <div className="search-banner error" role="alert">
                    Не удалось проверить обновления:{' '}
                    {diffQuery.error instanceof Error
                      ? diffQuery.error.message
                      : String(diffQuery.error)}
                  </div>
                ) : null}
                {refreshError ? (
                  <div className="search-banner error" role="alert">
                    Не удалось сохранить обновлённую версию: {refreshError}
                  </div>
                ) : null}
                {diffQuery.data ? (
                  (() => {
                    const diff = diffQuery.data
                    const allReadyForTarget = diff.claims.every((c) => c.ready_for_target_snapshot)
                    return (
                      <>
                        <p className="muted-note">
                          Целевой снимок: <code>{diff.target_snapshot_id.slice(0, 8)}</code>
                          {diff.snapshot_changed
                            ? ` (дельта сообщений: ${diff.message_count_delta >= 0 ? '+' : ''}${diff.message_count_delta})`
                            : ' (тот же снимок)'}
                        </p>
                        {diff.snapshot_changed && !allReadyForTarget ? (
                          <div className="search-banner partial" role="status">
                            <AlertTriangle aria-hidden="true" size={16} />
                            <div>
                              <strong>Новый снимок ещё не готов к автообновлению:</strong> часть
                              выводов не имеет новой ревизии на снимке{' '}
                              <code>{diff.target_snapshot_id.slice(0, 8)}</code>. Пересмотрите
                              отмеченные выводы на новом снимке перед обновлением.
                            </div>
                          </div>
                        ) : null}
                        <div className="atlas-episodes-list">
                          {diff.claims.map((cl) => (
                            <div key={cl.interpretation_key} className="atlas-episode-row">
                              <div className="atlas-episode-head">
                                <strong>{cl.interpretation_key}</strong>
                                <span className={`claim-status-pill status-${cl.change_status}`}>
                                  {CHANGE_STATUS_LABELS[cl.change_status] ?? cl.change_status}
                                </span>
                                <span className="revision-chip">
                                  причина: {CAUSE_LABELS[cl.cause_category] ?? cl.cause_category}
                                </span>
                                <span className="revision-chip">
                                  v{cl.pinned_version} → v{cl.latest_version}
                                </span>
                                {!cl.ready_for_target_snapshot ? (
                                  <span className="revision-chip branch-unresolved">
                                    нет ревизии на целевом снимке
                                  </span>
                                ) : null}
                                {cl.edited_anchor_message_ids.length > 0 ? (
                                  <span className="revision-chip branch-unresolved">
                                    правленных опор: {cl.edited_anchor_message_ids.length}
                                  </span>
                                ) : null}
                                {cl.missing_anchor_message_ids.length > 0 ? (
                                  <span className="revision-chip branch-unresolved">
                                    отсутствующих опор: {cl.missing_anchor_message_ids.length}
                                  </span>
                                ) : null}
                              </div>
                              <p className="atlas-episode-excerpt">{cl.explanation}</p>
                            </div>
                          ))}
                        </div>
                        <div className="atlas-episode-actions">
                          <button
                            type="button"
                            className="placement-jump-btn"
                            disabled={refreshMutation.isPending || !allReadyForTarget}
                            onClick={() =>
                              refreshMutation.mutate({
                                corpusId,
                                investigationId: detail.id,
                                targetSnapshotId: diff.target_snapshot_id,
                                scope: currentScope,
                              })
                            }
                          >
                            <RefreshCw aria-hidden="true" size={14} />{' '}
                            {diff.snapshot_changed
                              ? `Сохранить обновлённую версию на снимке ${diff.target_snapshot_id.slice(0, 8)}`
                              : 'Сохранить обновлённую версию'}
                          </button>
                          {diff.snapshot_changed && !allReadyForTarget && detail.live_claim_status_changed ? (
                            <button
                              type="button"
                              className="evidence-jump-btn"
                              disabled={refreshMutation.isPending}
                              onClick={() =>
                                refreshMutation.mutate({
                                  corpusId,
                                  investigationId: detail.id,
                                  targetSnapshotId: detail.pinned_snapshot_id,
                                  scope: currentScope,
                                })
                              }
                            >
                              Обновить ревизии только на снимке{' '}
                              {detail.pinned_snapshot_id.slice(0, 8)}
                            </button>
                          ) : null}
                          <span className="muted-note">
                            Исходное закреплённое расследование останется доступным без изменений.
                          </span>
                        </div>
                      </>
                    )
                  })()
                ) : null}
              </section>
            ) : null}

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
