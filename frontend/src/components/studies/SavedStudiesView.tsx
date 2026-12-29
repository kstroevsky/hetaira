import '../../styles/studies.css'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { GitBranch, Pin, Plus, RefreshCw } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'

import {
  fetchGroupPortrait,
  fetchSavedInvestigation,
  fetchSavedInvestigationDiff,
  fetchSavedInvestigations,
  refreshSavedInvestigation,
} from '../../api/client'
import { IMMUTABLE_SNAPSHOT_QUERY, LIVE_COORDINATION_QUERY } from '../../api/queryOptions'
import type { InterpretationLens, MessageItem, SavedInvestigationRead } from '../../api/types'
import type { SourceDeepLink } from '../../sourceLinkState'
import { GhostPreviewSvg } from '../charts/MethodChrome'
import type { GuideChapterId } from '../guide/HowToReadView'
import { SharedInterpretationCard } from '../SharedInterpretationCard'
import { countRu } from '../ui/formatRu'
import { EvidenceMap } from './EvidenceMap'
import { AddedMessagesFigure, ShiftFigure } from './SnapshotDrift'
import { StudyUpdate } from './StudyUpdate'
import { SkeletonDetail, SkeletonPicks } from '../ui/Skeleton'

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
  /** Every message of one snapshot; left out when it is not loaded whole. */
  messages?: MessageItem[]
  messagesSnapshotId?: string | null
  onOpenGuide?: (chapter: GuideChapterId) => void
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error))

export function SavedInvestigationsView({
  corpusId,
  selectedInvestigationId,
  onSelectInvestigation,
  onOpenSourceAnchor,
  onNavigatePlacement,
  basketCount = 0,
  onOpenComposer,
  messages,
  messagesSnapshotId,
  onOpenGuide,
}: SavedInvestigationsViewProps) {
  const queryClient = useQueryClient()
  const activeCorpusRef = useRef(corpusId)
  activeCorpusRef.current = corpusId
  const [checkedScope, setCheckedScope] = useState('')
  const [refreshError, setRefreshError] = useState<{ scope: string; message: string } | null>(null)

  const listQuery = useQuery({
    queryKey: ['saved-investigations', corpusId, 'summary'],
    queryFn: ({ signal }) => fetchSavedInvestigations(corpusId, signal, { summary: true }),
    enabled: Boolean(corpusId),
    ...LIVE_COORDINATION_QUERY,
  })
  const items = useMemo(() => listQuery.data ?? [], [listQuery.data])
  const effectiveId = listQuery.isSuccess
    ? items.some((study) => study.id === selectedInvestigationId)
      ? selectedInvestigationId
      : (items[0]?.id ?? '')
    : selectedInvestigationId

  const detailQuery = useQuery({
    queryKey: ['saved-investigation', corpusId, effectiveId],
    queryFn: ({ signal }) => fetchSavedInvestigation(corpusId, effectiveId, signal),
    enabled: Boolean(corpusId && effectiveId && (listQuery.isSuccess || Boolean(selectedInvestigationId))),
    // Seed initialData only when the list returned full SavedInvestigationRead payloads (e.g.
    // legacy mocks); lightweight summary items hydrate the selected study via detailQuery.
    initialData: () => {
      const found = items.find((study) => study.id === effectiveId)
      return found && Array.isArray(found.pinned_revisions)
        ? (found as SavedInvestigationRead)
        : undefined
    },
    initialDataUpdatedAt: listQuery.dataUpdatedAt,
    ...LIVE_COORDINATION_QUERY,
  })
  const study = detailQuery.data
  const scope = `${corpusId}:${study?.id ?? ''}`
  const drifted = Boolean(study?.newer_snapshot_available)
  const checking = Boolean(study) && (drifted || checkedScope === scope)

  const diffQuery = useQuery({
    queryKey: ['saved-investigation-diff', corpusId, study?.id ?? ''],
    queryFn: ({ signal }) => fetchSavedInvestigationDiff(corpusId, study!.id, undefined, signal),
    enabled: checking,
    ...LIVE_COORDINATION_QUERY,
  })

  const pinnedId = study?.pinned_snapshot_id ?? ''
  const latestId = study?.latest_snapshot_id ?? ''
  const portrait = (snapshotId: string) => ({
    queryKey: ['group-portrait', corpusId, snapshotId, '', ''],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      fetchGroupPortrait(corpusId, { snapshotId }, signal),
    enabled: Boolean(drifted && snapshotId),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })
  const pinnedPortrait = useQuery(portrait(pinnedId)).data
  const latestPortrait = useQuery(portrait(latestId)).data

  /* The pinned snapshot is either the loaded one, or its message list comes with its portrait. */
  const pinnedMessages = useMemo(() => {
    if (!messages) return undefined
    if (messagesSnapshotId === pinnedId) return messages
    const outcomes = pinnedPortrait?.reply_activity?.message_outcomes
    if (!outcomes) return undefined
    const byId = new Map(messages.map((message) => [message.id, message]))
    const found = outcomes.flatMap((row) => byId.get(row.message_id) ?? [])
    return found.length === outcomes.length ? found : undefined
  }, [messages, messagesSnapshotId, pinnedId, pinnedPortrait])
  const personNames = useMemo(
    () =>
      new Map(
        (messages ?? []).flatMap((message) =>
          message.sender_id ? [[message.sender_id, message.sender_name] as const] : [],
        ),
      ),
    [messages],
  )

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
      setRefreshError(null)
      setCheckedScope('')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['saved-investigations', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation', vars.corpusId] }),
        queryClient.invalidateQueries({ queryKey: ['saved-investigation-diff', vars.corpusId] }),
      ])
      if (activeCorpusRef.current === vars.corpusId) {
        onSelectInvestigation(res.refreshed_investigation.id)
      }
    },
    onError: (error, vars) => setRefreshError({ scope: vars.scope, message: errorText(error) }),
  })

  const composerLabel = (text: string) => `${text}${basketCount > 0 ? ` (${basketCount})` : ''}`

  if (listQuery.isSuccess && items.length === 0) {
    return (
      <main className="vw-page st-none" aria-label="Сохранённые исследования">
        <section className="mt-empty">
          <div>
            <h1>Сохранённых исследований пока нет</h1>
            <p className="vw-lead">
              Исследование закрепляет вопрос, реплики, сравнения и снимок архива. Вывод можно будет
              воспроизвести даже после новых импортов.
            </p>
            <ol className="st-steps">
              <li>
                <b>Соберите реплики</b>
                <p>Кнопка «В доказательства» есть в поиске, источнике и портретах.</p>
              </li>
              <li>
                <b>Запишите вывод и его границы</b>
                <p>Другое объяснение и следующий вопрос спросим сразу.</p>
              </li>
            </ol>
            {onOpenComposer ? (
              <button type="button" className="vw-btn primary" onClick={onOpenComposer}>
                <Plus aria-hidden="true" size={16} />
                {composerLabel('Собрать первое исследование')}
              </button>
            ) : null}
          </div>
          <figure>
            <GhostPreviewSvg kind="study" />
            <figcaption>Закреплённые версии лежат стопкой: новая не стирает старую.</figcaption>
          </figure>
        </section>
      </main>
    )
  }

  const liveNote = study?.live_claim_status_changed ? (
    <p className="st-live" role="status">
      <GitBranch aria-hidden="true" size={16} />
      <span>
        <b>Живые выводы обновились после сохранения.</b> Здесь остались закреплённые версии.
      </span>
    </p>
  ) : null

  const update = checking ? (
    diffQuery.isError ? (
      <div className="search-banner error" role="alert">
        Не удалось проверить обновления: {errorText(diffQuery.error)}{' '}
        <button type="button" className="ov-link" onClick={() => void diffQuery.refetch()}>
          Повторить
        </button>
      </div>
    ) : diffQuery.data && study ? (
      <StudyUpdate
        diff={diffQuery.data}
        pending={refreshMutation.isPending}
        error={refreshError?.scope === scope ? refreshError.message : null}
        canRefreshPinned={study.live_claim_status_changed}
        onOpenComposer={onOpenComposer}
        onRefresh={(targetSnapshotId) =>
          refreshMutation.mutate({
            corpusId,
            investigationId: study.id,
            targetSnapshotId,
            scope,
          })
        }
      />
    ) : (
      <p className="ov-note" role="status">
        Сравниваем закреплённые выводы с живыми…
      </p>
    )
  ) : null

  const notes = study?.notes ? (
    <section className="ov-sec" aria-label="Заметки">
      <h2>Заметки</h2>
      <p>{study.notes}</p>
    </section>
  ) : null

  return (
    <main className="vw-page st-page" aria-label="Сохранённые исследования">
      <div className="vw-list">
        <h2>
          Исследования {listQuery.isSuccess ? <small>{items.length}</small> : null}
        </h2>
        {listQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить исследования: {errorText(listQuery.error)}
          </div>
        ) : listQuery.isPending ? (
          <SkeletonPicks label="Загружаем исследования…" rows={4} />
        ) : (
          <div className="vw-picks" role="listbox" aria-label="Список исследований">
            {items.map((item) => {
              const revCount = item.pinned_revisions_count ?? item.pinned_revisions?.length ?? 0
              const prefetchDetail = () => {
                if (Array.isArray(item.pinned_revisions)) return
                void queryClient.prefetchQuery({
                  queryKey: ['saved-investigation', corpusId, item.id],
                  queryFn: ({ signal }) => fetchSavedInvestigation(corpusId, item.id, signal),
                  staleTime: LIVE_COORDINATION_QUERY.staleTime,
                })
              }
              return (
                <button
                  key={item.id}
                  type="button"
                  role="option"
                  aria-selected={item.id === effectiveId}
                  onMouseEnter={prefetchDetail}
                  onFocus={prefetchDetail}
                  onClick={() => {
                    setCheckedScope('')
                    setRefreshError(null)
                    onSelectInvestigation(item.id)
                  }}
                >
                  <span className="vw-pick-text">
                    <span>{item.title}</span>{' '}
                    <small>
                      {countRu(revCount, 'вывод', 'вывода', 'выводов')}, снимок{' '}
                      {item.pinned_snapshot_id.slice(0, 8)}
                    </small>
                    {item.newer_snapshot_available ? (
                      <span className="vw-chip past">Есть новый снимок</span>
                    ) : null}
                  </span>
                </button>
              )
            })}
          </div>
        )}
        {onOpenComposer && !listQuery.isPending ? (
          <button type="button" className="vw-btn" onClick={onOpenComposer}>
            <Plus aria-hidden="true" size={16} />
            {composerLabel('Собрать исследование')}
          </button>
        ) : null}
      </div>

      <div className="vw-main">
        {detailQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось открыть исследование: {errorText(detailQuery.error)}
          </div>
        ) : detailQuery.isLoading ? (
          <SkeletonDetail label="Открываем исследование…" />
        ) : null}

        {study ? (
          <>
            <header className="vw-head">
              <div>
                <h1>{study.title}</h1>
                <p className="vw-lead">{study.question}</p>
              </div>
            </header>

            <p className="st-pin">
              <Pin aria-hidden="true" size={17} />
              <b>Закреплён снимок {pinnedId.slice(0, 8)}</b>
              {study.pinned_snapshot_manifest_hash ? (
                <code>manifest {study.pinned_snapshot_manifest_hash.slice(0, 10)}…</code>
              ) : null}
              <span>Новые импорты его не меняют</span>
            </p>

            {drifted ? (
              <>
                {pinnedPortrait?.coverage && latestPortrait?.coverage ? (
                  <>
                    <AddedMessagesFigure
                      pinned={pinnedPortrait}
                      latest={latestPortrait}
                      latestMessages={messagesSnapshotId === latestId ? messages : undefined}
                      editedIds={
                        diffQuery.data?.claims.flatMap((claim) => claim.edited_anchor_message_ids) ??
                        []
                      }
                    />
                    <ShiftFigure
                      pinned={pinnedPortrait}
                      latest={latestPortrait}
                      onOpenGuide={onOpenGuide ? () => onOpenGuide('snapshots') : undefined}
                    />
                  </>
                ) : null}
                <section className="st-fig past" aria-label="Обновление исследования">
                  <header>
                    <h2>Обновить или оставить</h2>
                    <p>
                      Доступен более новый снимок архива, {latestId.slice(0, 8)}. Это исследование
                      воспроизводит закреплённый без подмены. Обновление создаст копию, а эта
                      останется в списке.
                    </p>
                  </header>
                  {liveNote}
                  {update}
                </section>
                {notes}
              </>
            ) : (
              <>
                <div className={notes ? 'st-two' : undefined}>
                  {notes}
                  <section className="ov-sec" aria-label="Обновления">
                    <h2>Обновления</h2>
                    <p>Закреплённый снимок сейчас самый новый.</p>
                    {liveNote}
                    <div>
                      <button
                        type="button"
                        className="vw-btn sm"
                        aria-expanded={checking}
                        onClick={() => {
                          setRefreshError(null)
                          setCheckedScope(checking ? '' : scope)
                        }}
                      >
                        <RefreshCw aria-hidden="true" size={15} />
                        {checking ? 'Скрыть проверку' : 'Проверить обновления'}
                      </button>
                    </div>
                  </section>
                </div>
                {checking ? (
                  <section className="st-fig past" aria-label="Обновление исследования">
                    <header>
                      <h2>Что изменилось после сохранения</h2>
                      <p>Обновление создаст копию, а это исследование останется в списке.</p>
                    </header>
                    {update}
                  </section>
                ) : null}
              </>
            )}

            <EvidenceMap
              pinned={study.pinned_revisions}
              snapshotMessages={pinnedMessages}
              personNames={personNames}
              onOpen={(item, revision) => {
                if (!item.message_id || !item.revision_id) return
                onOpenSourceAnchor({
                  corpusId,
                  snapshotId: revision.snapshot_id,
                  messageId: item.message_id,
                  revisionId: item.revision_id,
                })
              }}
            />

            {study.pinned_revisions.length > 0 ? (
              <section className="ov-sec vw-rule" aria-label="Закреплённые выводы">
                <h2>
                  {study.pinned_revisions.length === 1
                    ? 'Закреплённый вывод'
                    : `Закреплённые выводы: ${study.pinned_revisions.length}`}
                </h2>
                <div className="shared-claims-stack">
                  {study.pinned_revisions.map((pinned) => (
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
              </section>
            ) : (
              <p className="ov-note">В этом исследовании нет закреплённых выводов.</p>
            )}
          </>
        ) : null}
      </div>
    </main>
  )
}
