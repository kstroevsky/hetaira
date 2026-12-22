import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Clock, ExternalLink, GitBranch, Lightbulb, Plus, X } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'

import {
  fetchContinuingThreads,
  fetchIdeaHistory,
  reviewContinuingThreadLink,
} from '../api/client'
import type {
  DebateCategory,
  EvidenceBasketItem,
  InterpretationLens,
  SavedInvestigationRead,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { SharedInterpretationCard } from './SharedInterpretationCard'
import { ThreadSuggestionsPanel } from './ThreadSuggestionsPanel'
import { IdeaMatrixSvg } from './ui/IdeaMatrixSvg'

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

const CATEGORY_LABELS: Record<DebateCategory, string> = {
  fact: 'Факт',
  definition: 'Определение',
  evidence_standard: 'Стандарт доказательств',
  value: 'Ценность',
  practical_tradeoff: 'Практический компромисс',
}

const TRANSITION_LABELS: Record<string, string> = {
  first_observed: 'Первое наблюдаемое',
  formulation: 'Формулировка',
  objection: 'Возражение',
  distinction: 'Новое различение',
  qualification: 'Уточнение',
  revision: 'Пересмотр позиции',
  repetition: 'Повтор',
  reuse_without_endorsement: 'Повтор без одобрения',
  endorsement: 'Одобрение',
  unresolved_branch: 'Открытая ветка',
  context: 'Контекст',
}

const LINK_KIND_LABELS: Record<string, string> = {
  native_reply: 'Нативный ответ',
  explicit_reference: 'Явная ссылка',
  cross_episode_continuation: 'Межэпизодное продолжение',
  branch: 'Ответвление',
  competing_continuation: 'Конкурирующее продолжение',
}

const REVIEW_STATUS_LABELS: Record<string, string> = {
  provisional: 'Предварительно',
  accepted: 'Принято',
  rejected: 'Отклонено',
}

function formatGapHours(hours: number | null): string {
  if (hours === null || Number.isNaN(hours)) return ''
  if (hours >= 48) return `${Math.round(hours / 24)} дн.`
  return `${hours.toFixed(1)} ч`
}

type IdeaHistoryViewProps = {
  corpusId: string
  snapshotId?: string
  activeWorkspaceSnapshotId?: string
  onResetToActiveSnapshot?: () => void
  hideLocalHistoricalBanner?: boolean
  selectedIdeaKey: string
  selectedVersion: number | null
  lens: InterpretationLens | ''
  onSelectIdea: (threadKey: string, version?: number | null) => void
  onLensChange: (lens: InterpretationLens | '', activeIdeaKey?: string) => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
  basketCount?: number
  onOpenThreadComposer?: () => void
  basketItems?: EvidenceBasketItem[]
  onRemoveBasketItems?: (
    corpusId: string,
    items: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
  ) => void
}

export function IdeaHistoryView({
  corpusId,
  snapshotId,
  activeWorkspaceSnapshotId,
  onResetToActiveSnapshot,
  hideLocalHistoricalBanner = false,
  selectedIdeaKey,
  selectedVersion,
  lens,
  onSelectIdea,
  onLensChange,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
  basketCount = 0,
  onOpenThreadComposer,
  basketItems = [],
  onRemoveBasketItems,
}: IdeaHistoryViewProps) {
  const queryClient = useQueryClient()
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId

  const [reviewErrorState, setReviewErrorState] = useState<{
    scope: string
    message: string
  } | null>(null)
  const [suggestionsOpen, setSuggestionsOpen] = useState(false)

  const listQuery = useQuery({
    queryKey: ['continuing-threads', corpusId, snapshotId ?? ''],
    queryFn: ({ signal }) => fetchContinuingThreads(corpusId, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
  })

  const threads = useMemo(() => listQuery.data ?? [], [listQuery.data])
  const effectiveKey = useMemo(() => {
    if (!listQuery.isSuccess) return ''
    if (selectedIdeaKey && threads.some((t) => t.thread_key === selectedIdeaKey)) {
      return selectedIdeaKey
    }
    return threads[0]?.thread_key || ''
  }, [listQuery.isSuccess, selectedIdeaKey, threads])

  const selectedThread = useMemo(
    () => threads.find((t) => t.thread_key === effectiveKey) ?? null,
    [threads, effectiveKey],
  )
  const effectiveVersion = selectedVersion ?? selectedThread?.version ?? null

  const errorScope = `${corpusId}:${effectiveKey}:${effectiveVersion ?? 'latest'}`
  const reviewError = reviewErrorState?.scope === errorScope ? reviewErrorState.message : null

  const detailQuery = useQuery({
    queryKey: ['idea-history', corpusId, effectiveKey, effectiveVersion ?? 'latest', lens],
    queryFn: ({ signal }) =>
      fetchIdeaHistory(
        corpusId,
        effectiveKey,
        {
          version: effectiveVersion ?? undefined,
          lens: lens || undefined,
        },
        signal,
      ),
    enabled: Boolean(corpusId && listQuery.isSuccess && effectiveKey),
  })

  const reviewMutation = useMutation({
    mutationFn: (vars: {
      corpusId: string
      threadId: string
      linkId: string
      decision: 'accepted' | 'rejected'
      expectedVersion: number
      scope: string
    }) =>
      reviewContinuingThreadLink(vars.corpusId, vars.threadId, vars.linkId, {
        decision: vars.decision,
        reviewer: 'operator',
        expected_version: vars.expectedVersion,
      }),
    onSuccess: async (updated, vars) => {
      setReviewErrorState(null)
      if (activeCorpusRef.current === vars.corpusId) {
        onSelectIdea(updated.thread_key, updated.version)
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['continuing-threads', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['idea-history', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['live-claims', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['relationship-pair-atlas', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', vars.corpusId] }),
      ])
    },
    onError: (err, vars) => {
      setReviewErrorState({
        scope: vars.scope,
        message: err instanceof Error ? err.message : String(err),
      })
    },
  })

  const detail = detailQuery.data
  const participantNames = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of detail?.live_claims.participants ?? []) {
      map[p.id] = p.display_name
    }
    return map
  }, [detail?.live_claims.participants])

  return (
    <main className="investigations-page" aria-label="История идей, дискуссий и сквозных веток">
      <div className="investigations-sidebar-col">
        <div className="section-title-row">
          <Lightbulb aria-hidden="true" size={16} />
          <h2>Идеи и споры ({threads.length})</h2>
        </div>
        {!hideLocalHistoricalBanner &&
        snapshotId &&
        activeWorkspaceSnapshotId &&
        snapshotId !== activeWorkspaceSnapshotId ? (
          <div className="search-banner info" role="status">
            <span>
              Исторический снимок <code>{snapshotId.slice(0, 8)}</code>
            </span>
            {onResetToActiveSnapshot ? (
              <button
                type="button"
                className="link-inline"
                onClick={onResetToActiveSnapshot}
              >
                К текущему снимку
              </button>
            ) : null}
          </div>
        ) : null}
        {listQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить список веток:{' '}
            {listQuery.error instanceof Error ? listQuery.error.message : String(listQuery.error)}
          </div>
        ) : null}
        {threads.length === 0 && !listQuery.isLoading && !listQuery.isError ? (
          <p className="muted-note">
            В выбранном снимке пока нет зафиксированных сквозных веток и историй споров.
          </p>
        ) : (
          <div className="saved-inv-list" role="listbox" aria-label="Список веток и споров">
            {threads.map((th) => {
              const dotCount = Math.max(1, Math.min(6, th.episode_count))
              return (
                <button
                  key={th.id}
                  type="button"
                  role="option"
                  aria-selected={th.thread_key === effectiveKey}
                  className={
                    th.thread_key === effectiveKey ? 'saved-inv-item active' : 'saved-inv-item'
                  }
                  onClick={() => {
                    setReviewErrorState(null)
                    setSuggestionsOpen(false)
                    onSelectIdea(th.thread_key, null)
                  }}
                >
                  <strong>{th.title}</strong>
                  <span className="muted-note">
                    {th.debate_category
                      ? `${CATEGORY_LABELS[th.debate_category] ?? th.debate_category}, `
                      : ''}
                    {th.turn_count} репл. · v{th.version}
                    {th.has_long_gap ? ` · пауза ${formatGapHours(th.max_gap_hours)}` : ''}
                  </span>
                  <span className="hx-thread-dots" aria-hidden="true">
                    {Array.from({ length: dotCount }).map((_, idx) => (
                      <i
                        key={idx}
                        className={
                          th.has_long_gap && idx === Math.floor(dotCount / 2) && dotCount >= 3
                            ? 'hx-tdot gap'
                            : 'hx-tdot'
                        }
                      />
                    ))}
                  </span>
                </button>
              )
            })}
          </div>
        )}
        {onOpenThreadComposer ? (
          <button
            type="button"
            className="secondary-btn hx-thread-add-btn"
            onClick={onOpenThreadComposer}
          >
            <Plus aria-hidden="true" size={14} /> Собрать ветку спора
            {basketCount > 0 ? ` (${basketCount})` : ''}
          </button>
        ) : null}
        <button
          type="button"
          className={`hx-sugg-trigger${suggestionsOpen ? ' active' : ''}`}
          aria-expanded={suggestionsOpen}
          onClick={() => setSuggestionsOpen((prev) => !prev)}
        >
          <b>Предложенные ветки</b>
          <small>Локальный NLP, на проверку</small>
        </button>
      </div>

      <div className="investigations-main-col">
        {suggestionsOpen ? (
          <ThreadSuggestionsPanel
            corpusId={corpusId}
            snapshotId={snapshotId}
            onOpenSourceAnchor={onOpenSourceAnchor}
            onThreadCreated={(nextKey) => {
              setSuggestionsOpen(false)
              onSelectIdea(nextKey, null)
            }}
          />
        ) : null}

        {detailQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить историю ветки:{' '}
            {detailQuery.error instanceof Error
              ? detailQuery.error.message
              : String(detailQuery.error)}
          </div>
        ) : null}

        {reviewError ? (
          <div className="search-banner error" role="alert">
            Ошибка проверки связи: {reviewError}
          </div>
        ) : null}

        {threads.length === 0 && !listQuery.isLoading && !listQuery.isError ? (
          <section className="empty-workspace-card" aria-label="Как собрать историю идеи или спора">
            <div className="empty-workspace-icon">
              <Lightbulb aria-hidden="true" size={24} />
            </div>
            <h3>Сквозных веток идей и споров пока нет</h3>
            <p>
              Этот раздел объединяет возвращающиеся дискуссии из разных дней и месяцев в единую
              хронологию — с явным различением формулировок, возражений, уточнений, пауз и
              открытых ответвлений.
            </p>
            <ol className="empty-workspace-steps">
              <li>
                Найдите ключевые реплики через поиск (<code>⌘K</code>) или в разделах{' '}
                <strong>«Обзор»</strong> и <strong>«Участники»</strong> и добавьте их кнопкой{' '}
                <strong>«В доказательства»</strong>.
              </li>
              <li>
                Нажмите <strong>«Собрать ветку спора»</strong>, чтобы зафиксировать первую версию
                сквозной дискуссии.
              </li>
            </ol>
            {onOpenThreadComposer ? (
              <button
                type="button"
                className="primary-btn"
                onClick={onOpenThreadComposer}
              >
                <Plus aria-hidden="true" size={15} /> Собрать первую ветку спора
                {basketCount > 0 ? ` (${basketCount})` : ''}
              </button>
            ) : null}
          </section>
        ) : null}

        {detail ? (
          <div className="atlas-detail-stack">
            <div className="shared-section-header">
              <div>
                <span className="panel-kicker">ИСТОРИЯ ИДЕИ / СКВОЗНАЯ ВЕТКА</span>
                <h2>{detail.title}</h2>
                {detail.topic_summary ? <p className="muted-note">{detail.topic_summary}</p> : null}
                <div className="shared-claim-badges">
                  {detail.debate_category ? (
                    <span className="lens-badge">
                      {CATEGORY_LABELS[detail.debate_category] ?? detail.debate_category}
                    </span>
                  ) : null}
                  <span className="revision-chip">снимок {detail.snapshot_id.slice(0, 8)}</span>
                  <span className="revision-chip">
                    версия v{detail.version} из v{detail.latest_version}
                  </span>
                </div>
              </div>

              <div className="atlas-controls-col">
                {detail.versions.length > 1 ? (
                  <div className="idea-version-switcher" aria-label="Версии сквозной ветки">
                    <span>Версия ветки:</span>
                    {detail.versions.map((ver) => (
                      <button
                        key={ver.id}
                        type="button"
                        className={ver.version === detail.version ? 'lens-pill active' : 'lens-pill'}
                        onClick={() => {
                          setReviewErrorState(null)
                          onSelectIdea(detail.thread_key, ver.version)
                        }}
                      >
                        v{ver.version}
                      </button>
                    ))}
                  </div>
                ) : null}

                <div className="lens-switcher" role="tablist" aria-label="Линзы идеи">
                  <button
                    type="button"
                    className={lens === '' ? 'lens-pill active' : 'lens-pill'}
                    onClick={() => onLensChange('', detail.thread_key)}
                  >
                    Все линзы
                  </button>
                  {ALL_LENSES.map((item) => (
                    <button
                      key={item}
                      type="button"
                      className={`${lens === item ? 'lens-pill active' : 'lens-pill'}${
                        detail.live_claims.available_lenses.includes(item) ? ' has-data' : ''
                      }`}
                      onClick={() => onLensChange(item, detail.thread_key)}
                    >
                      {LENS_LABELS[item]}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="search-banner info" role="status">
              <Clock aria-hidden="true" size={16} />
              <div>
                <strong>Первое наблюдаемое появление:</strong>{' '}
                {detail.first_observed_at
                  ? new Date(detail.first_observed_at).toLocaleDateString('ru-RU')
                  : '—'}{' '}
                (архив с{' '}
                {detail.archive_earliest_at
                  ? new Date(detail.archive_earliest_at).toLocaleDateString('ru-RU')
                  : '—'}
                ). {detail.archive_bound_note}
              </div>
            </div>

            <IdeaMatrixSvg detail={detail} onOpenSourceAnchor={onOpenSourceAnchor} />

            <section className="atlas-card" aria-label="Раздельные показатели эволюции идеи">
              <h3>Раздельные следы внимания, повтора, одобрения и изменений</h3>
              <div className="idea-counters-grid">
                <div className="idea-counter">
                  <span>Внимание (реплики)</span>
                  <strong>{detail.separated_evidence_counts.attention_turns}</strong>
                </div>
                <div className="idea-counter">
                  <span>Повторы / без одобрения</span>
                  <strong>
                    {detail.separated_evidence_counts.repetitions +
                      detail.separated_evidence_counts.reuses_without_endorsement}
                  </strong>
                </div>
                <div className="idea-counter">
                  <span>Одобрения</span>
                  <strong>{detail.separated_evidence_counts.endorsements}</strong>
                </div>
                <div className="idea-counter">
                  <span>Возражения</span>
                  <strong>{detail.separated_evidence_counts.objections}</strong>
                </div>
                <div className="idea-counter">
                  <span>Новые различения / уточнения</span>
                  <strong>
                    {detail.separated_evidence_counts.distinctions +
                      detail.separated_evidence_counts.qualifications}
                  </strong>
                </div>
                <div className="idea-counter">
                  <span>Открытые ветки</span>
                  <strong>{detail.separated_evidence_counts.unresolved_branches}</strong>
                </div>
              </div>

              {detail.branches.length > 0 ? (
                <div className="idea-branches-row">
                  <GitBranch aria-hidden="true" size={14} />
                  <span>Ветки:</span>
                  {detail.branches.map((br) => (
                    <span
                      key={br.branch_label}
                      className={`revision-chip ${br.status === 'unresolved' ? 'branch-unresolved' : ''}`}
                    >
                      {br.branch_label} ({br.turn_count}
                      {br.status === 'unresolved' ? ' · не разрешена' : ''})
                    </span>
                  ))}
                </div>
              ) : null}
            </section>

            {detail.links.length > 0 ? (
              <section className="atlas-card" aria-label="Связи между эпизодами и репликами">
                <h3>Связи ветки ({detail.links.length})</h3>
                <div className="atlas-episodes-list">
                  {detail.links.map((lk) => {
                    const isLatestVersion = detail.version === detail.latest_version
                    return (
                      <div key={lk.id} className="atlas-episode-row">
                        <div className="atlas-episode-head">
                          <span className="revision-chip">
                            {LINK_KIND_LABELS[lk.link_kind] ?? lk.link_kind}
                          </span>
                          <span className={`claim-status-pill status-${lk.review_status}`}>
                            {REVIEW_STATUS_LABELS[lk.review_status] ?? lk.review_status}
                          </span>
                          {lk.time_gap_hours !== null ? (
                            <span className="muted-note">
                              интервал: {formatGapHours(lk.time_gap_hours)}
                            </span>
                          ) : null}
                        </div>
                        {lk.evidence_rationale ? (
                          <p className="atlas-episode-excerpt">{lk.evidence_rationale}</p>
                        ) : null}
                        {isLatestVersion && lk.link_kind !== 'native_reply' ? (
                          <div className="atlas-episode-actions">
                            <button
                              type="button"
                              className="evidence-jump-btn"
                              disabled={reviewMutation.isPending}
                              onClick={() =>
                                reviewMutation.mutate({
                                  corpusId,
                                  threadId: detail.id,
                                  linkId: lk.id,
                                  decision: 'accepted',
                                  expectedVersion: detail.version,
                                  scope: errorScope,
                                })
                              }
                            >
                              <Check aria-hidden="true" size={13} /> Принять связь
                            </button>
                            <button
                              type="button"
                              className="evidence-jump-btn"
                              disabled={reviewMutation.isPending}
                              onClick={() =>
                                reviewMutation.mutate({
                                  corpusId,
                                  threadId: detail.id,
                                  linkId: lk.id,
                                  decision: 'rejected',
                                  expectedVersion: detail.version,
                                  scope: errorScope,
                                })
                              }
                            >
                              <X aria-hidden="true" size={13} /> Отклонить связь
                            </button>
                          </div>
                        ) : null}
                      </div>
                    )
                  })}
                </div>
              </section>
            ) : null}

            <section className="atlas-card" aria-label="Хронология эпизодов и переходов">
              <h3>Хронология эпизодов ({detail.episodes.length})</h3>
              <div className="idea-timeline-stack">
                {detail.episodes.map((ep) => (
                  <div key={ep.episode_index} className="idea-episode-block">
                    {ep.gap_hours_since_previous !== null ? (
                      <div
                        className={`idea-gap-divider ${ep.is_long_gap ? 'long-gap' : ''}`}
                        role="status"
                      >
                        <Clock aria-hidden="true" size={14} />
                        <span>
                          {ep.is_long_gap ? 'Длительный перерыв: ' : 'Пауза между эпизодами: '}
                          {formatGapHours(ep.gap_hours_since_previous)}
                        </span>
                      </div>
                    ) : null}
                    <div className="idea-episode-header">
                      <strong>Эпизод {ep.episode_index}</strong>
                      <span className="muted-note">
                        {new Date(ep.started_at).toLocaleDateString('ru-RU')} — реплик:{' '}
                        {ep.turn_count}
                      </span>
                    </div>
                    {ep.turns.map((turn) => (
                      <div key={turn.membership_id} className="idea-turn-row">
                        <div className="atlas-episode-head">
                          <strong>{turn.sender_name}</strong>
                          {turn.sender_identity_status === 'unresolved' ? (
                            <span className="revision-chip">несопоставленный отправитель</span>
                          ) : null}
                          <span className="revision-chip">
                            {TRANSITION_LABELS[turn.transition_kind] ?? turn.transition_kind}
                          </span>
                          {turn.branch_label !== 'main' ? (
                            <span className="revision-chip">ветка: {turn.branch_label}</span>
                          ) : null}
                          <span className="muted-note">
                            {new Date(turn.sent_at).toLocaleString('ru-RU')}
                          </span>
                        </div>
                        <p className="atlas-episode-excerpt">«{turn.text}»</p>
                        <div className="atlas-episode-actions">
                          <button
                            type="button"
                            className="evidence-jump-btn"
                            onClick={() =>
                              onOpenSourceAnchor({
                                corpusId: turn.source_anchor.corpus_id,
                                snapshotId: turn.source_anchor.snapshot_id,
                                messageId: turn.source_anchor.message_id,
                                revisionId: turn.source_anchor.revision_id,
                              })
                            }
                          >
                            <ExternalLink aria-hidden="true" size={13} /> Открыть в источнике
                          </button>
                          {turn.sender_id ? (
                            <button
                              type="button"
                              className="placement-jump-btn"
                              onClick={() => onNavigatePlacement('participant', turn.sender_id, lens)}
                            >
                              Участник: {turn.sender_name}
                            </button>
                          ) : null}
                          {turn.also_in_threads.map((other) => (
                            <button
                              key={`${turn.message_id}-${other.thread_key}`}
                              type="button"
                              className="placement-jump-btn multi-thread-badge"
                              onClick={() => {
                                setReviewErrorState(null)
                                onSelectIdea(other.thread_key, null)
                              }}
                            >
                              Также в ветке: {other.title}
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            </section>

            {detail.participant_contributions.length > 0 ? (
              <section className="atlas-card" aria-label="Участники дискуссии">
                <h3>Участники ветки (только сопоставленные авторы)</h3>
                <div className="atlas-quick-links">
                  {detail.participant_contributions.map((pc) => (
                    <button
                      key={pc.participant_id}
                      type="button"
                      className="placement-jump-btn"
                      onClick={() => onNavigatePlacement('participant', pc.participant_id, lens)}
                    >
                      {pc.display_name} ({pc.total_turns})
                    </button>
                  ))}
                </div>
              </section>
            ) : null}

            {lens && detail.live_claims.items.length === 0 ? (
              <div className="search-banner info" role="status">
                В линзе «{LENS_LABELS[lens]}» для этой идеи пока нет подтверждённых выводов.
              </div>
            ) : null}

            {detail.live_claims.items.length > 0 ? (
              <section className="shared-claims-stack" aria-label="Живые выводы по идее">
                <h3>Связанные интерпретации идеи</h3>
                {detail.live_claims.items.map((item) => (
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
                    basketItems={basketItems}
                    onRemoveBasketItems={onRemoveBasketItems}
                    onOpenSourceAnchor={onOpenSourceAnchor}
                    onNavigatePlacement={onNavigatePlacement}
                    onOpenSavedInvestigation={onOpenSavedInvestigation}
                  />
                ))}
              </section>
            ) : null}
          </div>
        ) : null}
      </div>
    </main>
  )
}
