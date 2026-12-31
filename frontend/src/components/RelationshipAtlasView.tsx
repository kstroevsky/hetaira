import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Users } from 'lucide-react'
import { useDeferredValue, useMemo, useState } from 'react'

import {
  createConversationGraphRun,
  fetchRelationshipPairAtlas,
  fetchRelationshipPairs,
} from '../api/client'
import {
  IMMUTABLE_SNAPSHOT_QUERY,
  invalidateAfterConversationGraphChange,
} from '../api/queryOptions'
import type {
  EvidenceBasketItem,
  InterpretationLens,
  RelationshipAlignmentEpisode,
  RelationshipPairAtlas,
  RelationshipPairSummary,
  RelationshipParticipantBadge,
  SavedInvestigationRead,
  SourceAnchorRef,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { ClaimSection } from './ClaimSection'
import { countRu, dateRu, intRu } from './ui/formatRu'
import { ListSearch, QuoteItem } from './ui/ReadingKit'
import {
  ChronologicalLadderSvg,
  DyadMatrixHeatmap,
  PairIsotypeSummary,
} from './ui/PairsVisuals'
import { WindowedList } from './ui/WindowedList'
import { Skel, SkeletonBox, SkeletonDetail, SkeletonPicks } from './ui/Skeleton'

const FIRST_PAIRS = 9
const FIRST_THIRD_PARTY = 4

type LabeledReply = {
  episode: RelationshipAlignmentEpisode
  labels: Array<{ text: string; tone: string }>
}

/** One entry per message: agreement with a reservation is one reply with two labels. */
function labeledReplies(alignment: RelationshipPairAtlas['expressed_alignment']): LabeledReply[] {
  const byMessage = new Map<string, LabeledReply>()
  const add = (episodes: RelationshipAlignmentEpisode[], text: string, tone: string) => {
    for (const episode of episodes) {
      const entry = byMessage.get(episode.message_id) ?? { episode, labels: [] }
      if (!entry.labels.some((label) => label.text === text)) entry.labels.push({ text, tone })
      if (!entry.episode.thread_key && episode.thread_key) entry.episode = episode
      byMessage.set(episode.message_id, entry)
    }
  }
  add(alignment.agreeing_episodes, 'Согласие', 'pro')
  add(alignment.disagreeing_episodes, 'Возражение', 'con')
  add(alignment.uncertain_or_repair_episodes, 'Уточнение', '')
  return [...byMessage.values()].sort((x, y) =>
    x.episode.sent_at.localeCompare(y.episode.sent_at),
  )
}

const withAccounts = (person: RelationshipParticipantBadge) =>
  (person.linked_accounts_count ?? 0) > 0
    ? `${person.display_name} (+${person.linked_accounts_count} акк.)`
    : person.display_name

type RelationshipAtlasViewProps = {
  corpusId: string
  snapshotId?: string
  selectedPairKey: string
  topicThreadKey: string
  lens: InterpretationLens | ''
  onSelectPair: (pairKey: string) => void
  onTopicChange: (topicThreadKey: string, activePairKey?: string) => void
  onLensChange: (lens: InterpretationLens | '', activePairKey?: string) => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onOpenSavedInvestigation: (investigation: SavedInvestigationRead) => void
  basketItems?: EvidenceBasketItem[]
  onPinEvidence?: (item: EvidenceBasketItem) => void
  onRemoveBasketItems?: (
    corpusId: string,
    items: Array<{ snapshotId: string; messageId: string; revisionId: string }>,
  ) => void
  hasWorkspaceMessages?: boolean
}

export function RelationshipAtlasView({
  corpusId,
  snapshotId,
  selectedPairKey,
  topicThreadKey,
  lens,
  onSelectPair,
  onTopicChange,
  onLensChange,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onOpenSavedInvestigation,
  basketItems = [],
  onPinEvidence,
  onRemoveBasketItems,
  hasWorkspaceMessages = false,
}: RelationshipAtlasViewProps) {
  const queryClient = useQueryClient()
  const [pairFilter, setPairFilter] = useState('')
  const deferredPairFilter = useDeferredValue(pairFilter)
  const [manualDraft, setManualDraft] = useState<{ corpusId: string; a: string; b: string }>({
    corpusId,
    a: '',
    b: '',
  })

  const streamingDiscourseMutation = useMutation({
    mutationFn: (targetSnapshotId: string) =>
      createConversationGraphRun(corpusId, false, true, {
        snapshotId: targetSnapshotId,
        mode: 'explicit_streaming',
      }),
    onSuccess: () => {
      void invalidateAfterConversationGraphChange(queryClient, corpusId)
    },
  })

  const listQuery = useQuery({
    queryKey: ['relationship-pairs', corpusId, snapshotId ?? ''],
    queryFn: ({ signal }) => fetchRelationshipPairs(corpusId, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const pairs = useMemo(() => listQuery.data?.pairs ?? [], [listQuery.data?.pairs])
  const filteredPairs = useMemo(() => {
    const q = deferredPairFilter.trim().toLowerCase()
    if (!q) return pairs
    return pairs.filter(
      (pair) =>
        pair.participant_a.display_name.toLowerCase().includes(q) ||
        pair.participant_b.display_name.toLowerCase().includes(q),
    )
  }, [pairs, deferredPairFilter])
  const participants = useMemo(
    () => listQuery.data?.participants ?? [],
    [listQuery.data?.participants],
  )
  const participantNames = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of participants) map[p.id] = p.display_name
    return map
  }, [participants])

  // Strict 2-segment parsing and canonical '<min>:<max>' ordering so reverse 'b:a' URLs
  // highlight the matching sidebar pair and share one React Query cache entry.
  // When a valid pair key is already known (URL/navigation), start fetching in parallel with listQuery.
  const effectivePairKey = useMemo(() => {
    if (selectedPairKey) {
      const parts = selectedPairKey.split(':')
      if (parts.length === 2) {
        const a = parts[0].trim()
        const b = parts[1].trim()
        if (
          a &&
          b &&
          a !== b &&
          (!listQuery.isSuccess ||
            (participants.some((p) => p.id === a) && participants.some((p) => p.id === b)))
        ) {
          const [first, second] = [a, b].sort()
          return `${first}:${second}`
        }
      }
    }
    if (pairs.length > 0) return pairs[0].pair_key
    if (participants.length >= 2) {
      const [a, b] = [participants[0].id, participants[1].id].sort()
      return `${a}:${b}`
    }
    return ''
  }, [selectedPairKey, listQuery.isSuccess, pairs, participants])

  const [pairAId, pairBId] = effectivePairKey ? effectivePairKey.split(':') : ['', '']

  const manualA =
    manualDraft.corpusId === corpusId && participants.some((p) => p.id === manualDraft.a)
      ? manualDraft.a
      : (pairAId || participants[0]?.id || '')
  const manualB =
    manualDraft.corpusId === corpusId && participants.some((p) => p.id === manualDraft.b)
      ? manualDraft.b
      : (pairBId || participants[1]?.id || '')

  const detailEnabled = Boolean(corpusId && pairAId && pairBId)
  const detailQuery = useQuery({
    queryKey: [
      'relationship-pair-atlas',
      corpusId,
      pairAId,
      pairBId,
      snapshotId ?? '',
      topicThreadKey,
      lens,
    ],
    queryFn: ({ signal }) =>
      fetchRelationshipPairAtlas(
        corpusId,
        pairAId,
        pairBId,
        {
          snapshotId: snapshotId || undefined,
          topicThreadKey: topicThreadKey || undefined,
          lens: lens || undefined,
        },
        signal,
      ),
    enabled: detailEnabled,
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const atlas = detailQuery.data
  const query = pairFilter.trim()
  const openAnchor = (anchor: SourceAnchorRef) =>
    onOpenSourceAnchor({
      corpusId: anchor.corpus_id,
      snapshotId: anchor.snapshot_id,
      messageId: anchor.message_id,
      revisionId: anchor.revision_id,
    })
  const pairRow = (pair: RelationshipPairSummary) => (
    <button
      key={pair.pair_key}
      type="button"
      role="option"
      aria-selected={pair.pair_key === effectivePairKey}
      onClick={() => onSelectPair(pair.pair_key)}
    >
      <span className="vw-pick-text">
        <span>
          {pair.participant_a.display_name} и {pair.participant_b.display_name}
        </span>
        {pair.live_claim_count > 0 ? (
          <small>{countRu(pair.live_claim_count, 'вывод', 'вывода', 'выводов')}</small>
        ) : null}
      </span>
      <span
        className="vw-n"
        title={`${pair.participant_a.display_name}: ${pair.a_to_b_replies}, ${pair.participant_b.display_name}: ${pair.b_to_a_replies}`}
      >
        {intRu(pair.a_to_b_replies)} / {intRu(pair.b_to_a_replies)}
      </span>
    </button>
  )
  const shownPairs = query ? filteredPairs : filteredPairs.slice(0, FIRST_PAIRS)
  const morePairs = query ? [] : filteredPairs.slice(FIRST_PAIRS)
  const selectedIsFolded = morePairs.some((pair) => pair.pair_key === effectivePairKey)

  return (
    <main className="vw-page" aria-label="Атлас отношений и парных взаимодействий">
      <div className="vw-list">
        <h2>
          Пары {listQuery.isSuccess ? <small>{pairs.length} с ответами</small> : null}
        </h2>
        {listQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить пары:{' '}
            {listQuery.error instanceof Error ? listQuery.error.message : String(listQuery.error)}
          </div>
        ) : listQuery.isLoading ? (
          <>
            <SkeletonBox label="Загружаем пары…">
              <Skel h={40} r={6} />
              <Skel h={214} r={6} />
            </SkeletonBox>
            <SkeletonPicks />
          </>
        ) : null}

        {pairs.length > 3 ? (
          <ListSearch
            label="Фильтр пар"
            clearLabel="Очистить фильтр пар"
            placeholder="Имя одного из двоих"
            value={pairFilter}
            onChange={setPairFilter}
          />
        ) : null}

        {!query ? (
          <DyadMatrixHeatmap
            participants={participants}
            pairs={pairs}
            selectedPairKey={effectivePairKey}
            onSelectPair={onSelectPair}
          />
        ) : null}

        {listQuery.isSuccess && pairs.length === 0 ? (
          <p className="ov-note">
            Никто ещё не отвечал друг другу напрямую.
            {participants.length >= 2 ? ' Любых двоих можно выбрать ниже.' : ''}
          </p>
        ) : null}
        {query && filteredPairs.length === 0 ? (
          <div className="vw-form" role="status">
            <h3>Такой пары нет</h3>
            <p className="ov-note">
              По запросу «{query}» ничего не найдено среди{' '}
              {countRu(pairs.length, 'пары', 'пар', 'пар')} с ответами. Пара без единого ответа тоже
              существует: выберите двоих ниже.
            </p>
            <div>
              <button type="button" className="vw-btn sm" onClick={() => setPairFilter('')}>
                Сбросить
              </button>
            </div>
          </div>
        ) : null}

        {shownPairs.length > 0 ? (
          <WindowedList
            className="vw-picks"
            role="listbox"
            ariaLabel="Выбор пары участников"
            items={shownPairs}
            getKey={(pair) => pair.pair_key}
            selectedKey={effectivePairKey}
            renderItem={(pair) => pairRow(pair)}
          />
        ) : null}
        {morePairs.length > 0 ? (
          <details className="vw-more" open={selectedIsFolded || undefined}>
            <summary>Ещё {countRu(morePairs.length, 'пара', 'пары', 'пар')}</summary>
            <WindowedList
              className="vw-picks"
              role="listbox"
              ariaLabel="Остальные пары"
              items={morePairs}
              getKey={(pair) => pair.pair_key}
              selectedKey={effectivePairKey}
              renderItem={(pair) => pairRow(pair)}
            />
          </details>
        ) : null}

        {participants.length >= 2 ? (
          <div className="vw-any" role="group" aria-label="Выбрать любую пару вручную">
            <h3>Любая пара</h3>
            {(
              [
                ['Участник А', manualA, (id: string) => ({ corpusId, a: id, b: manualB })],
                ['Участник Б', manualB, (id: string) => ({ corpusId, a: manualA, b: id })],
              ] as const
            ).map(([label, value, draft]) => (
              <select
                key={label}
                aria-label={label}
                value={value}
                onChange={(e) => setManualDraft(draft(e.target.value))}
              >
                {participants.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name}
                  </option>
                ))}
              </select>
            ))}
            <button
              type="button"
              className="vw-btn"
              disabled={!manualA || !manualB || manualA === manualB}
              onClick={() => {
                if (!manualA || !manualB || manualA === manualB) return
                const [first, second] = [manualA, manualB].sort()
                onSelectPair(`${first}:${second}`)
              }}
            >
              Открыть пару
            </button>
          </div>
        ) : null}
      </div>

      <div className="vw-main">
        {detailQuery.isError ? (
          <div className="search-banner error" role="alert">
            <div>
              Не удалось загрузить пару:{' '}
              {detailQuery.error instanceof Error
                ? detailQuery.error.message
                : String(detailQuery.error)}
            </div>
            {topicThreadKey ? (
              <button
                type="button"
                className="vw-btn sm"
                onClick={() => onTopicChange('', effectivePairKey)}
              >
                Сбросить фильтр темы
              </button>
            ) : null}
          </div>
        ) : null}
        {(detailQuery.isLoading || listQuery.isLoading) && !atlas ? (
          <SkeletonDetail label="Загружаем пару…" />
        ) : null}
        {listQuery.isSuccess && !effectivePairKey ? (
          <div className="vw-none">
            <h3>Пар пока нет</h3>
            <p>Пара появится, когда в снимке будут хотя бы два участника с установленным именем.</p>
          </div>
        ) : null}

        {atlas ? (
          <PairDetail
            key={atlas.pair_key}
            corpusId={corpusId}
            atlas={atlas}
            topicThreadKey={topicThreadKey}
            hasWorkspaceMessages={hasWorkspaceMessages}
            onTopicChange={(next) => onTopicChange(next, effectivePairKey)}
            onOpenSourceAnchor={onOpenSourceAnchor}
            openAnchor={openAnchor}
            onPinEvidence={onPinEvidence}
            onOpenPerson={(id) => onNavigatePlacement('participant', id, lens)}
            onOpenThread={(key) => onNavigatePlacement('idea', key, lens)}
            running={streamingDiscourseMutation.isPending}
            finished={
              streamingDiscourseMutation.isSuccess &&
              streamingDiscourseMutation.variables === atlas.snapshot_id
            }
            runError={
              streamingDiscourseMutation.isError
                ? streamingDiscourseMutation.error instanceof Error
                  ? streamingDiscourseMutation.error.message
                  : String(streamingDiscourseMutation.error)
                : null
            }
            onRun={() => streamingDiscourseMutation.mutate(atlas.snapshot_id)}
          />
        ) : null}
        {atlas ? (
          <ClaimSection
            label="Живые выводы о паре"
            about="о паре"
            lensLabel="Линзы пары"
            lens={lens}
            claims={atlas.live_claims}
            participantNames={participantNames}
            onLensChange={(next) => onLensChange(next, effectivePairKey)}
            basketItems={basketItems}
            onRemoveBasketItems={onRemoveBasketItems}
            onOpenSourceAnchor={onOpenSourceAnchor}
            onNavigatePlacement={onNavigatePlacement}
            onOpenSavedInvestigation={onOpenSavedInvestigation}
          />
        ) : null}
      </div>
    </main>
  )
}

type PairDetailProps = {
  corpusId: string
  atlas: RelationshipPairAtlas
  topicThreadKey: string
  hasWorkspaceMessages: boolean
  onTopicChange: (topicThreadKey: string) => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  openAnchor: (anchor: SourceAnchorRef) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  onOpenPerson: (participantId: string) => void
  onOpenThread: (threadKey: string) => void
  running: boolean
  finished: boolean
  runError: string | null
  onRun: () => void
}

function PairDetail({
  corpusId,
  atlas,
  topicThreadKey,
  hasWorkspaceMessages,
  onTopicChange,
  onOpenSourceAnchor,
  openAnchor,
  onPinEvidence,
  onOpenPerson,
  onOpenThread,
  running,
  finished,
  runError,
  onRun,
}: PairDetailProps) {
  const { participant_a: a, participant_b: b, engagement, expressed_alignment: alignment } = atlas
  const total = engagement.total_directed_replies
  const replies = useMemo(() => labeledReplies(alignment), [alignment])
  // The server sends at most 20 replies of each kind together with the full counts.
  const labelsHidden =
    alignment.agreeing_count +
    alignment.disagreeing_count +
    alignment.uncertain_or_repair_count -
    alignment.agreeing_episodes.length -
    alignment.disagreeing_episodes.length -
    alignment.uncertain_or_repair_episodes.length
  const unchecked = replies.filter(({ episode }) => episode.status === 'provisional').length
  const thirdParty = atlas.triad_episodes
  const inTopic = topicThreadKey && atlas.topic_thread_title ? ` в ветке «${atlas.topic_thread_title}»` : ''
  const topicMissing =
    Boolean(topicThreadKey) && !atlas.available_topics.some((t) => t.thread_key === topicThreadKey)

  const thirdQuote = (tr: RelationshipPairAtlas['triad_episodes'][number]) => (
    <QuoteItem
      key={`${tr.message_id}-${tr.direction}`}
      name={tr.third_participant_name}
      onName={() => onOpenPerson(tr.third_participant_id)}
      meta={dateRu(tr.sent_at)}
      tag={
        <span>
          {tr.direction === 'third_replied_to_pair'
            ? `отвечает участнику: ${tr.target_sender_name}`
            : `получает ответ от участника: ${tr.target_sender_name}`}
        </span>
      }
      text={tr.excerpt}
      onOpen={() => openAnchor(tr.source_anchor)}
    />
  )

  return (
    <>
      <header className="vw-head">
        <div>
          <h1>
            {a.display_name} и {b.display_name}
          </h1>
          <p className="vw-lead">
            {total === 0
              ? `Прямых ответов друг другу${inTopic} нет.`
              : `${countRu(total, 'явный ответ', 'явных ответа', 'явных ответов')}${inTopic}. ${a.display_name}: ${intRu(engagement.a_to_b_replies)}, ${b.display_name}: ${intRu(engagement.b_to_a_replies)}. Ответ не означает согласия.`}
          </p>
          {atlas.interaction_status === 'sparse' ? (
            <p className="ov-note" role="status">
              <span className="vw-chip warn">Обмен разреженный</span> По такому числу ответов нельзя
              судить об отношениях. Выводы требуют осторожности.
            </p>
          ) : null}
          <div className="vw-links" role="group" aria-label="Портреты участников пары">
            {[a, b].map((person) => (
              <button
                key={person.id}
                type="button"
                className="ov-link"
                onClick={() => onOpenPerson(person.id)}
              >
                <Users aria-hidden="true" size={15} />
                Портрет: {withAccounts(person)}
              </button>
            ))}
          </div>
        </div>
        <div className="vw-head-side">
          <label>
            Тема или ветка
            <select value={topicThreadKey} onChange={(e) => onTopicChange(e.target.value)}>
              <option value="">Весь снимок</option>
              {topicMissing ? (
                <option value={topicThreadKey}>
                  {atlas.topic_thread_title ?? 'Выбранная ветка'} (этой пары в ней нет)
                </option>
              ) : null}
              {atlas.available_topics.map((topic) => (
                <option key={topic.thread_key} value={topic.thread_key}>
                  {topic.title}
                </option>
              ))}
            </select>
          </label>
        </div>
      </header>

      {alignment.status === 'unavailable' && total > 0 ? (
        <section className="vw-box" aria-label="Согласие и возражение не рассчитаны">
          <h2>Согласны ли они, пока неизвестно</h2>
          <p>{alignment.note}</p>
          {total <= 40 ? (
            <div className="vw-known">
              <span>
                Кто ответил
                <small>из источника</small>
              </span>
              <span className="vw-cells" aria-hidden="true">
                {[
                  ['', a, engagement.a_to_b_replies] as const,
                  ['b', b, engagement.b_to_a_replies] as const,
                ].flatMap(([cls, person, n]) =>
                  Array.from({ length: n }, (_, i) => (
                    <i key={`${person.id}-${i}`} className={cls || undefined}>
                      {person.initials}
                    </i>
                  )),
                )}
              </span>
              <span>
                Согласие или возражение
                <small>меток нет</small>
              </span>
              <span className="vw-cells" aria-hidden="true">
                {Array.from({ length: total }, (_, i) => (
                  <i key={i} className="u" />
                ))}
              </span>
            </div>
          ) : null}
          <div className="vw-acts">
            <button type="button" className="vw-btn primary" disabled={running} onClick={onRun}>
              <RefreshCw aria-hidden="true" size={15} className={running ? 'spin-icon' : ''} />
              {running
                ? 'Потоковый расчёт по ответам…'
                : 'Рассчитать согласие и возражение по ответам'}
            </button>
          </div>
          <p role="status">
            {running
              ? 'Можно продолжать чтение. Метки появятся здесь, когда расчёт закончится.'
              : finished
                ? 'Расчёт закончен, но меток для этой пары правила не нашли. Возражение всё равно могло быть.'
                : 'Метки будут предварительными, пока их не проверит человек. Если метки нет, возражение всё равно могло быть.'}
          </p>
          {runError ? (
            <div className="search-banner error" role="alert">
              {runError}
            </div>
          ) : null}
        </section>
      ) : null}

      <div className="vw-wide">
        <ChronologicalLadderSvg
          corpusId={corpusId}
          atlas={atlas}
          topicThreadKey={topicThreadKey}
          hasWorkspaceMessages={hasWorkspaceMessages}
          onOpenSourceAnchor={onOpenSourceAnchor}
        />
        <PairIsotypeSummary atlas={atlas} />
      </div>

      {replies.length > 0 ? (
        <section className="ov-sec vw-rule" aria-label="Реплики с метками">
          <h2>Реплики с метками</h2>
          {unchecked > 0 ? (
            <p className="ov-note">
              {unchecked === replies.length
                ? 'Метки поставила программа, человек их ещё не проверил.'
                : `Часть меток поставила программа, и человек их ещё не проверил: ${unchecked}.`}
            </p>
          ) : null}
          {labelsHidden > 0 ? (
            <p className="ov-note">
              Показаны первые реплики каждого вида, меток скрыто: {labelsHidden}.
            </p>
          ) : null}
          <ul className="vw-quotes">
            {replies.map(({ episode, labels }) => (
              <QuoteItem
                key={episode.message_id}
                name={episode.speaker_name}
                meta={dateRu(episode.sent_at)}
                tag={
                  <span
                    className={`vw-chip ${labels.length === 1 ? labels[0].tone : ''}`}
                  >
                    {labels
                      .map((label, i) => (i === 0 ? label.text : label.text.toLowerCase()))
                      .join(' и ')}
                  </span>
                }
                text={episode.excerpt}
                onOpen={() => openAnchor(episode.source_anchor)}
                pins={
                  onPinEvidence
                    ? [
                        {
                          label: 'В доказательства',
                          onPin: () =>
                            onPinEvidence({
                              corpus_id: episode.source_anchor.corpus_id,
                              snapshot_id: episode.source_anchor.snapshot_id,
                              message_id: episode.message_id,
                              revision_id: episode.revision_id,
                              sender_name: episode.speaker_name,
                              sent_at: episode.sent_at,
                              excerpt: episode.excerpt,
                              role: 'support',
                              rationale: '',
                            }),
                        },
                      ]
                    : []
                }
              >
                {episode.thread_key ? (
                  <button
                    type="button"
                    className="ov-link"
                    onClick={() => onOpenThread(episode.thread_key!)}
                  >
                    Ветка: {episode.thread_title || episode.thread_key}
                  </button>
                ) : null}
              </QuoteItem>
            ))}
          </ul>
        </section>
      ) : null}

      {thirdParty.length > 0 ? (
        <section className="ov-sec vw-rule" aria-label="Кто был рядом">
          <h2>Кто был рядом</h2>
          <p className="ov-note">
            {countRu(thirdParty.length, 'реплика', 'реплики', 'реплик')} третьих участников внутри
            тех же обменов.
          </p>
          <ul className="vw-quotes">{thirdParty.slice(0, FIRST_THIRD_PARTY).map(thirdQuote)}</ul>
          {thirdParty.length > FIRST_THIRD_PARTY ? (
            <details className="vw-more">
              <summary>Показать ещё {thirdParty.length - FIRST_THIRD_PARTY}</summary>
              <ul className="vw-quotes">{thirdParty.slice(FIRST_THIRD_PARTY).map(thirdQuote)}</ul>
            </details>
          ) : null}
        </section>
      ) : null}
    </>
  )
}
