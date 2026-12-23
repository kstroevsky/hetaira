import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'

import {
  fetchContinuingThreads,
  fetchIdeaHistory,
  reviewContinuingThreadLink,
} from '../api/client'
import {
  IMMUTABLE_SNAPSHOT_QUERY,
  LIVE_COORDINATION_QUERY,
  keepSameCorpus,
} from '../api/queryOptions'
import type {
  ContinuingThreadDetail,
  ContinuingThreadEpisode,
  DebateCategory,
  EvidenceBasketItem,
  InterpretationLens,
  SavedInvestigationRead,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { ClaimSection } from './ClaimSection'
import { ThreadSuggestionsPanel } from './ThreadSuggestionsPanel'
import { UnitSquares } from './ui/EpistemicMarks'
import { afterGapRu, countRu, dateRu, dayRu, dayYearRu, excerptRu, gapRu, timeRu } from './ui/formatRu'
import { IdeaGlyph } from './ui/IdeaGlyph'
import { IdeaMatrixSvg } from './ui/IdeaMatrixSvg'
import { branchLabel, TRANSITION_META } from './ui/ideaTransitions'
import { QuoteItem } from './ui/ReadingKit'

const CATEGORY_LABELS: Record<DebateCategory, string> = {
  fact: 'Факт',
  definition: 'Определение',
  evidence_standard: 'Стандарт доказательств',
  value: 'Ценность',
  practical_tradeoff: 'Практический компромисс',
}

const LINK_KIND_LABELS: Record<string, string> = {
  native_reply: 'Прямой ответ',
  explicit_reference: 'Прямая ссылка',
  cross_episode_continuation: 'Продолжение',
  branch: 'Ответвление',
  competing_continuation: 'Другое возможное продолжение',
}

const REVIEW_STATUS: Record<string, { label: string; tone: string }> = {
  provisional: { label: 'Предварительно', tone: 'dash' },
  accepted: { label: 'Принято', tone: 'ok' },
  rejected: { label: 'Отклонено', tone: 'err' },
}

/** Above this many turns an episode is summed up by kind; every turn is listed further down. */
const MAX_TOLD_TURNS = 6

function transitionLabel(kind: string): string {
  return TRANSITION_META[kind]?.label ?? kind
}

function Glyph({ kind }: { kind: string }) {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
      <IdeaGlyph kind={kind} x={10} y={10} s={8} />
    </svg>
  )
}

function countsSentence(counts: ContinuingThreadDetail['separated_evidence_counts']): string {
  const parts = (
    [
      [counts.formulations, 'формулировка', 'формулировки', 'формулировок'],
      [counts.objections, 'возражение', 'возражения', 'возражений'],
      [counts.distinctions, 'новое различение', 'новых различения', 'новых различений'],
      [counts.qualifications, 'уточнение', 'уточнения', 'уточнений'],
      [counts.revisions, 'пересмотр позиции', 'пересмотра позиции', 'пересмотров позиции'],
      [counts.endorsements, 'одобрение', 'одобрения', 'одобрений'],
      [counts.repetitions, 'повтор', 'повтора', 'повторов'],
    ] as const
  )
    .filter(([n]) => n > 0)
    .map(([n, one, few, many]) => countRu(n, one, few, many))
  const reused = counts.reuses_without_endorsement
  return `Всего ${countRu(counts.attention_turns, 'обращение', 'обращения', 'обращений')} к теме${
    parts.length > 0 ? `, среди них ${parts.join(', ')}` : ''
  }. ${
    reused > 0
      ? `Ещё ${countRu(reused, 'повтор', 'повтора', 'повторов')} без одобрения.`
      : 'Повторов без одобрения не было.'
  }`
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
    ...LIVE_COORDINATION_QUERY,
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
    placeholderData: (prev) => keepSameCorpus(prev, corpusId),
    ...IMMUTABLE_SNAPSHOT_QUERY,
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

  const externalIds = useMemo(
    () => new Map((detail?.turns ?? []).map((turn) => [turn.message_id, turn.external_id])),
    [detail?.turns],
  )
  const isLatest = detail?.version === detail?.latest_version
  const noThreads = listQuery.isSuccess && threads.length === 0
  const basketNote = basketCount > 0 ? ` (${basketCount})` : ''

  const toldBy = (episode: ContinuingThreadEpisode) => {
    if (episode.turns.length <= MAX_TOLD_TURNS) {
      return episode.turns.map((turn) => (
        <li key={turn.membership_id}>
          <Glyph kind={turn.transition_kind} />
          <span>
            <b>{transitionLabel(turn.transition_kind)}.</b> {turn.sender_name}: «
            {excerptRu(turn.text, 110)}»
          </span>
        </li>
      ))
    }
    const byKind = new Map<string, number>()
    for (const turn of episode.turns) {
      byKind.set(turn.transition_kind, (byKind.get(turn.transition_kind) ?? 0) + 1)
    }
    return [...byKind].map(([kind, n]) => (
      <li key={kind}>
        <Glyph kind={kind} />
        <span>
          <b>{transitionLabel(kind)}</b>: {countRu(n, 'реплика', 'реплики', 'реплик')}
        </span>
      </li>
    ))
  }

  return (
    <main className="vw-page" aria-label="История идей, дискуссий и сквозных веток">
      <div className="vw-list">
        <h2>
          Ветки <small>{threads.length}</small>
        </h2>
        {!hideLocalHistoricalBanner &&
        snapshotId &&
        activeWorkspaceSnapshotId &&
        snapshotId !== activeWorkspaceSnapshotId ? (
          <div role="status">
            <span className="vw-chip past">Исторический снимок {snapshotId.slice(0, 8)}</span>
            {onResetToActiveSnapshot ? (
              <button type="button" className="ov-link" onClick={onResetToActiveSnapshot}>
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
        ) : listQuery.isLoading ? (
          <p className="ov-note">Загружаем…</p>
        ) : null}
        {noThreads ? <p className="ov-note">В этом снимке веток пока нет.</p> : null}
        {threads.length > 0 ? (
          <div className="vw-picks" role="listbox" aria-label="Список веток и споров">
            {threads.map((th) => (
              <button
                key={th.id}
                type="button"
                role="option"
                aria-selected={th.thread_key === effectiveKey}
                onClick={() => {
                  setReviewErrorState(null)
                  setSuggestionsOpen(false)
                  onSelectIdea(th.thread_key, null)
                }}
              >
                <span className="vw-pick-text">
                  <span>{th.title}</span>
                  <small>
                    {th.debate_category
                      ? `${CATEGORY_LABELS[th.debate_category] ?? th.debate_category}, `
                      : ''}
                    {countRu(th.turn_count, 'реплика', 'реплики', 'реплик')} за{' '}
                    {countRu(th.episode_count, 'эпизод', 'эпизода', 'эпизодов')}
                    {th.has_long_gap ? `, пауза до ${gapRu(th.max_gap_hours)}` : ''}
                  </small>
                </span>
              </button>
            ))}
          </div>
        ) : null}
        {onOpenThreadComposer ? (
          <button type="button" className="vw-btn" onClick={onOpenThreadComposer}>
            <Plus aria-hidden="true" size={16} /> Собрать ветку спора{basketNote}
          </button>
        ) : null}
        <button
          type="button"
          className="vw-sugg"
          aria-expanded={suggestionsOpen}
          onClick={() => setSuggestionsOpen((prev) => !prev)}
        >
          <b>Предложенные ветки</b>
          <small>Найдены на компьютере, где запущена Hetaira, на проверку</small>
        </button>
      </div>

      <div className="vw-main">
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
        {detailQuery.isLoading && !detail ? (
          <p className="ov-note" role="status">
            Загружаем ветку…
          </p>
        ) : null}

        {noThreads && !suggestionsOpen ? (
          <section className="vw-none" aria-label="Как собрать историю идеи или спора">
            <h3>Веток идей и споров пока нет</h3>
            <p>
              Ветка собирает в один рассказ спор, который возвращался в разные дни: кто что сказал,
              кто возразил и где были паузы.
            </p>
            <ol className="vw-steps">
              <li>
                Найдите ключевые реплики через поиск или в разделах «Обзор» и «Участники» и добавьте
                их кнопкой «В доказательства».
              </li>
              <li>Нажмите «Собрать ветку спора» и расставьте реплики по порядку.</li>
            </ol>
            {onOpenThreadComposer ? (
              <button type="button" className="vw-btn primary" onClick={onOpenThreadComposer}>
                <Plus aria-hidden="true" size={16} /> Собрать первую ветку{basketNote}
              </button>
            ) : null}
          </section>
        ) : null}

        {detail ? (
          <>
            <header className="vw-head">
              <div>
                <div className="vw-chips">
                  {detail.debate_category ? (
                    <span className="vw-chip acc">
                      {CATEGORY_LABELS[detail.debate_category] ?? detail.debate_category}
                    </span>
                  ) : null}
                  {detail.versions.length > 1 ? null : (
                    <span className="vw-chip">версия {detail.version}</span>
                  )}
                </div>
                <h1>{detail.title}</h1>
                {detail.topic_summary ? <p className="vw-lead">{detail.topic_summary}</p> : null}
                <p className="ov-note">
                  Первое наблюдаемое появление: {dateRu(detail.first_observed_at)}, архив начинается{' '}
                  {dateRu(detail.archive_earliest_at)}. {detail.archive_bound_note} Разрывы
                  показывают паузы в снимке, а не в самом чате.
                </p>
              </div>
              {detail.versions.length > 1 ? (
                <div className="vw-head-side">
                  <div className="vw-seg" role="group" aria-label="Версии сквозной ветки">
                    {[...detail.versions]
                      .sort((x, y) => x.version - y.version)
                      .map((ver) => (
                        <button
                          key={ver.id}
                          type="button"
                          aria-pressed={ver.version === detail.version}
                          onClick={() => {
                            setReviewErrorState(null)
                            onSelectIdea(detail.thread_key, ver.version)
                          }}
                        >
                          Версия {ver.version}
                        </button>
                      ))}
                  </div>
                  {isLatest ? null : (
                    <span className="vw-chip past">
                      Прежняя версия, последняя: {detail.latest_version}
                    </span>
                  )}
                </div>
              ) : null}
            </header>

            <IdeaMatrixSvg detail={detail} onOpenSourceAnchor={onOpenSourceAnchor} />

            <section className="ov-sec" aria-label="Коротко: что произошло">
              <h2>Коротко: что произошло</h2>
              <ol className="vw-tale">
                {detail.episodes.flatMap((episode) => [
                  ...(episode.is_long_gap && episode.gap_hours_since_previous !== null
                    ? [
                        <li key={`gap-${episode.episode_index}`} className="gap">
                          <span>{gapRu(episode.gap_hours_since_previous)}</span>
                          <span>К теме не возвращались</span>
                        </li>,
                      ]
                    : []),
                  <li key={episode.episode_index}>
                    <b>{dayRu(episode.started_at)}</b>
                    <ul>{toldBy(episode)}</ul>
                  </li>,
                ])}
              </ol>
              <p>{countsSentence(detail.separated_evidence_counts)}</p>
              {detail.branches.some((br) => br.status === 'unresolved') ? (
                <p className="ov-note">
                  Остались открытыми ветви:{' '}
                  {detail.branches
                    .filter((br) => br.status === 'unresolved')
                    .map(
                      (br) =>
                        `«${branchLabel(br.branch_label)}» (${countRu(br.turn_count, 'реплика', 'реплики', 'реплик')})`,
                    )
                    .join(', ')}
                  .
                </p>
              ) : null}
            </section>

            {detail.links.length > 0 ? (
              <section className="ov-sec vw-rule" aria-label="Связи между эпизодами и репликами">
                <h2>Что связывает эпизоды</h2>
                <p className="ov-note">
                  Связь ставит человек. Предварительную можно принять или отклонить.
                </p>
                {reviewError ? (
                  <div className="search-banner error" role="alert">
                    Не удалось сохранить решение: {reviewError}
                  </div>
                ) : null}
                <ul className="vw-rows">
                  {detail.links.map((lk) => {
                    const status = REVIEW_STATUS[lk.review_status]
                    const provisional = lk.review_status === 'provisional'
                    const from = externalIds.get(lk.source_message_id)
                    const to = externalIds.get(lk.target_message_id)
                    const decide = (decision: 'accepted' | 'rejected') => (
                      <button
                        key={decision}
                        type="button"
                        className={provisional ? 'vw-btn sm' : 'ov-link'}
                        disabled={reviewMutation.isPending}
                        onClick={() =>
                          reviewMutation.mutate({
                            corpusId,
                            threadId: detail.id,
                            linkId: lk.id,
                            decision,
                            expectedVersion: detail.version,
                            scope: errorScope,
                          })
                        }
                      >
                        {decision === 'accepted' ? 'Принять связь' : 'Отклонить связь'}
                      </button>
                    )
                    return (
                      <li key={lk.id}>
                        <div className="vw-chips">
                          <b>
                            {LINK_KIND_LABELS[lk.link_kind] ?? lk.link_kind}{' '}
                            {afterGapRu(lk.time_gap_hours)}
                          </b>
                          <span className={`vw-chip ${status?.tone ?? ''}`}>
                            {status?.label ?? lk.review_status}
                          </span>
                          {from && to ? (
                            <span className="ov-note">
                              № {from} → № {to}
                            </span>
                          ) : null}
                        </div>
                        {lk.evidence_rationale ? <p>{lk.evidence_rationale}</p> : null}
                        {isLatest && lk.link_kind !== 'native_reply' ? (
                          <div className="vw-acts">
                            {provisional
                              ? [decide('rejected'), decide('accepted')]
                              : decide(lk.review_status === 'accepted' ? 'rejected' : 'accepted')}
                          </div>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              </section>
            ) : null}

            <section className="ov-sec vw-rule" aria-label="Хронология эпизодов и переходов">
              <h2>Реплики по порядку</h2>
              <ol className="vw-tale wide">
                {detail.episodes.map((episode) => (
                  <li key={episode.episode_index}>
                    <b>
                      {dayYearRu(episode.started_at)}
                      <small>
                        эпизод {episode.episode_index},{' '}
                        {countRu(episode.turn_count, 'реплика', 'реплики', 'реплик')}
                      </small>
                      {episode.gap_hours_since_previous !== null ? (
                        <small>
                          {episode.is_long_gap ? 'после долгой паузы, ' : ''}
                          {afterGapRu(episode.gap_hours_since_previous)}
                        </small>
                      ) : null}
                    </b>
                    <ul className="vw-quotes open">
                      {episode.turns.map((turn) => (
                        <QuoteItem
                          key={turn.membership_id}
                          name={turn.sender_name}
                          onName={
                            turn.sender_id
                              ? () => onNavigatePlacement('participant', turn.sender_id, lens)
                              : undefined
                          }
                          meta={`№ ${turn.external_id}, ${timeRu(turn.sent_at)}`}
                          tag={
                            <>
                              <span className="vw-chips">
                                <Glyph kind={turn.transition_kind} />
                                {transitionLabel(turn.transition_kind)}
                                {turn.branch_label !== 'main'
                                  ? `, ветвь «${branchLabel(turn.branch_label)}»`
                                  : ''}
                              </span>
                              {turn.sender_identity_status === 'unresolved' ? (
                                <span className="vw-chip dash">автор не установлен</span>
                              ) : null}
                              {turn.membership_status === 'plausible_alternative' ? (
                                <span className="vw-chip dash">место в ветке не подтверждено</span>
                              ) : null}
                            </>
                          }
                          text={turn.text}
                          onOpen={() =>
                            onOpenSourceAnchor({
                              corpusId: turn.source_anchor.corpus_id,
                              snapshotId: turn.source_anchor.snapshot_id,
                              messageId: turn.source_anchor.message_id,
                              revisionId: turn.source_anchor.revision_id,
                            })
                          }
                        >
                          {turn.also_in_threads.map((other) => (
                            <button
                              key={other.thread_key}
                              type="button"
                              className="ov-link"
                              onClick={() => {
                                setReviewErrorState(null)
                                onSelectIdea(other.thread_key, null)
                              }}
                            >
                              Также в ветке: {other.title}
                            </button>
                          ))}
                        </QuoteItem>
                      ))}
                    </ul>
                  </li>
                ))}
              </ol>
            </section>

            {detail.participant_contributions.length > 0 ? (
              <section className="ov-sec vw-rule" aria-label="Участники дискуссии">
                <h2>Кто вёл ветку</h2>
                <div className="vw-who">
                  {detail.participant_contributions.map((pc) => (
                    <div className="vw-who-row" key={pc.participant_id}>
                      <button
                        type="button"
                        className="vw-name"
                        onClick={() => onNavigatePlacement('participant', pc.participant_id, lens)}
                      >
                        {pc.display_name}
                      </button>
                      <UnitSquares
                        label={`${pc.display_name}: ${countRu(pc.total_turns, 'реплика', 'реплики', 'реплик')}`}
                        items={Array.from({ length: Math.min(pc.total_turns, 60) }, () => ({
                          kind: 'solid' as const,
                        }))}
                      />
                      <span>{countRu(pc.total_turns, 'реплика', 'реплики', 'реплик')}</span>
                    </div>
                  ))}
                </div>
                <p className="ov-note">Реплики без установленного автора сюда не входят.</p>
              </section>
            ) : null}

            <ClaimSection
              label="Живые выводы по идее"
              about="о ветке"
              lensLabel="Линзы идеи"
              lens={lens}
              claims={detail.live_claims}
              participantNames={participantNames}
              onLensChange={(next) => onLensChange(next, detail.thread_key)}
              basketItems={basketItems}
              onRemoveBasketItems={onRemoveBasketItems}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onNavigatePlacement={onNavigatePlacement}
              onOpenSavedInvestigation={onOpenSavedInvestigation}
            />
          </>
        ) : null}
      </div>
    </main>
  )
}
