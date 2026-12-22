import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ExternalLink, Handshake, RefreshCw, Scale, Search, Users, X } from 'lucide-react'
import { useMemo, useState } from 'react'

import {
  createConversationGraphRun,
  fetchRelationshipPairAtlas,
  fetchRelationshipPairs,
} from '../api/client'
import type {
  EvidenceBasketItem,
  InterpretationLens,
  SavedInvestigationRead,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import { SharedInterpretationCard } from './SharedInterpretationCard'
import {
  ChronologicalLadderSvg,
  DyadMatrixHeatmap,
  PairIsotypeSummary,
} from './ui/PairsVisuals'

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

function formatShare(value: number | null): string {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function formatLatency(seconds: number | null): string {
  if (typeof seconds !== 'number' || Number.isNaN(seconds)) return '—'
  if (seconds < 60) return `${Math.round(seconds)} с`
  if (seconds < 3600) return `${Math.round(seconds / 60)} мин`
  return `${(seconds / 3600).toFixed(1)} ч`
}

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
  onRemoveBasketItems,
  hasWorkspaceMessages = false,
}: RelationshipAtlasViewProps) {
  const queryClient = useQueryClient()
  const [pairFilter, setPairFilter] = useState('')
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
      void queryClient.invalidateQueries({ queryKey: ['relationship-pair', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['participant-portrait', corpusId] })
      void queryClient.invalidateQueries({ queryKey: ['conversation-graph', corpusId] })
    },
  })

  const listQuery = useQuery({
    queryKey: ['relationship-pairs', corpusId, snapshotId ?? ''],
    queryFn: ({ signal }) => fetchRelationshipPairs(corpusId, snapshotId || undefined, signal),
    enabled: Boolean(corpusId),
  })

  const pairs = useMemo(() => listQuery.data?.pairs ?? [], [listQuery.data?.pairs])
  const filteredPairs = useMemo(() => {
    const q = pairFilter.trim().toLowerCase()
    if (!q) return pairs
    return pairs.filter(
      (pair) =>
        pair.participant_a.display_name.toLowerCase().includes(q) ||
        pair.participant_b.display_name.toLowerCase().includes(q),
    )
  }, [pairs, pairFilter])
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
          participants.some((p) => p.id === a) &&
          participants.some((p) => p.id === b)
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
  }, [selectedPairKey, pairs, participants])

  const [pairAId, pairBId] = effectivePairKey ? effectivePairKey.split(':') : ['', '']

  const manualA =
    manualDraft.corpusId === corpusId && participants.some((p) => p.id === manualDraft.a)
      ? manualDraft.a
      : (pairAId || participants[0]?.id || '')
  const manualB =
    manualDraft.corpusId === corpusId && participants.some((p) => p.id === manualDraft.b)
      ? manualDraft.b
      : (pairBId || participants[1]?.id || '')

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
    enabled: Boolean(corpusId && listQuery.isSuccess && pairAId && pairBId),
  })

  const atlas = detailQuery.data
  const topicMissingFromOptions = Boolean(
    topicThreadKey &&
      atlas &&
      !atlas.available_topics.some((t) => t.thread_key === topicThreadKey),
  )

  return (
    <main className="investigations-page" aria-label="Атлас отношений и парных взаимодействий">
      <div className="investigations-sidebar-col">
        <div className="section-title-row">
          <Handshake aria-hidden="true" size={16} />
          <h2>Пары ({pairs.length})</h2>
        </div>
        {listQuery.isError ? (
          <div className="search-banner error" role="alert">
            Не удалось загрузить пары:{' '}
            {listQuery.error instanceof Error ? listQuery.error.message : String(listQuery.error)}
          </div>
        ) : null}

        {pairs.length > 3 ? (
          <div className="sidebar-filter-box">
            <Search aria-hidden="true" size={14} />
            <input
              type="search"
              aria-label="Фильтр пар"
              placeholder="Имя одного из двоих"
              value={pairFilter}
              onChange={(e) => setPairFilter(e.target.value)}
            />
            {pairFilter ? (
              <button
                type="button"
                className="plain-icon"
                aria-label="Очистить фильтр пар"
                onClick={() => setPairFilter('')}
              >
                <X aria-hidden="true" size={13} />
              </button>
            ) : null}
          </div>
        ) : null}

        {!pairFilter ? (
          <DyadMatrixHeatmap
            participants={participants}
            pairs={pairs}
            selectedPairKey={effectivePairKey}
            onSelectPair={onSelectPair}
          />
        ) : null}

        {pairs.length === 0 && !listQuery.isLoading && !listQuery.isError ? (
          <p className="muted-note">
            В выбранном снимке пока нет активных направленных пар. Выберите двух участников ниже
            или загрузите переписку.
          </p>
        ) : filteredPairs.length === 0 ? (
          <p className="muted-note">Пары по запросу «{pairFilter}» не найдены.</p>
        ) : (
          <>
            <div
              className="participant-selector-list"
              role="listbox"
              aria-label="Выбор пары участников"
            >
              {(pairFilter ? filteredPairs : filteredPairs.slice(0, 9)).map((pair) => (
                <button
                  key={pair.pair_key}
                  type="button"
                  role="option"
                  aria-selected={pair.pair_key === effectivePairKey}
                  className={
                    pair.pair_key === effectivePairKey
                      ? 'participant-pick-btn active'
                      : 'participant-pick-btn'
                  }
                  onClick={() => onSelectPair(pair.pair_key)}
                >
                  <span className="pair-pick-meta hx-pair-row">
                    <span className="hx-pair-row-top">
                      <strong>
                        {pair.participant_a.display_name}
                        {(pair.participant_a.linked_accounts_count ?? 0) > 0
                          ? ` (+${pair.participant_a.linked_accounts_count})`
                          : ''}{' '}
                        ↔ {pair.participant_b.display_name}
                        {(pair.participant_b.linked_accounts_count ?? 0) > 0
                          ? ` (+${pair.participant_b.linked_accounts_count})`
                          : ''}
                      </strong>
                      <span className="hx-pair-row-counts">
                        {pair.a_to_b_replies} / {pair.b_to_a_replies}
                      </span>
                    </span>
                    {pair.live_claim_count > 0 ? (
                      <span className="muted-note">выводов: {pair.live_claim_count}</span>
                    ) : null}
                  </span>
                </button>
              ))}
            </div>

            {!pairFilter && filteredPairs.length > 9 ? (
              <details className="hx-more-pairs">
                <summary>Ещё {filteredPairs.length - 9} пар</summary>
                <div className="participant-selector-list">
                  {filteredPairs.slice(9).map((pair) => (
                    <button
                      key={pair.pair_key}
                      type="button"
                      className={
                        pair.pair_key === effectivePairKey
                          ? 'participant-pick-btn active'
                          : 'participant-pick-btn'
                      }
                      onClick={() => onSelectPair(pair.pair_key)}
                    >
                      <span className="pair-pick-meta hx-pair-row">
                        <span className="hx-pair-row-top">
                          <strong>
                            {pair.participant_a.display_name} ↔ {pair.participant_b.display_name}
                          </strong>
                          <span className="hx-pair-row-counts">
                            {pair.a_to_b_replies} / {pair.b_to_a_replies}
                          </span>
                        </span>
                      </span>
                    </button>
                  ))}
                </div>
              </details>
            ) : null}
          </>
        )}

        {participants.length >= 2 ? (
          <div className="manual-pair-picker" aria-label="Выбрать любую пару вручную">
            <span className="panel-kicker">ЛЮБАЯ ПАРА (ВКЛ. 0 ОТВЕТОВ)</span>
            <select
              aria-label="Участник А"
              value={manualA}
              onChange={(e) => setManualDraft({ corpusId, a: e.target.value, b: manualB })}
            >
              {participants.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </select>
            <select
              aria-label="Участник Б"
              value={manualB}
              onChange={(e) => setManualDraft({ corpusId, a: manualA, b: e.target.value })}
            >
              {participants.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="primary-btn manual-pair-submit"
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

      <div className="investigations-main-col">
        {detailQuery.isError ? (
          <div className="search-banner error" role="alert">
            <div>
              Не удалось загрузить карточку пары:{' '}
              {detailQuery.error instanceof Error
                ? detailQuery.error.message
                : String(detailQuery.error)}
            </div>
            {topicThreadKey ? (
              <button
                type="button"
                className="evidence-jump-btn"
                onClick={() => onTopicChange('', effectivePairKey)}
              >
                Сбросить фильтр темы
              </button>
            ) : null}
          </div>
        ) : null}

        {detailQuery.isLoading && !atlas ? (
          <p className="muted-note">Загружаем карточку пары…</p>
        ) : null}

        {atlas ? (
          <div className="atlas-detail-stack">
            <div className="shared-section-header">
              <div>
                <span className="panel-kicker">АТЛАС ОТНОШЕНИЙ (ПАРА)</span>
                <h2>
                  {atlas.participant_a.display_name} ↔ {atlas.participant_b.display_name}
                </h2>
                <div className="atlas-quick-links">
                  <button
                    type="button"
                    className="placement-jump-btn"
                    onClick={() => onNavigatePlacement('participant', atlas.participant_a.id, lens)}
                  >
                    Портрет: {atlas.participant_a.display_name}
                    {(atlas.participant_a.linked_accounts_count ?? 0) > 0
                      ? ` (+${atlas.participant_a.linked_accounts_count} акк.)`
                      : ''}
                  </button>
                  <button
                    type="button"
                    className="placement-jump-btn"
                    onClick={() => onNavigatePlacement('participant', atlas.participant_b.id, lens)}
                  >
                    Портрет: {atlas.participant_b.display_name}
                    {(atlas.participant_b.linked_accounts_count ?? 0) > 0
                      ? ` (+${atlas.participant_b.linked_accounts_count} акк.)`
                      : ''}
                  </button>
                  <span className="revision-chip">снимок {atlas.snapshot_id.slice(0, 8)}</span>
                </div>
              </div>

              <div className="atlas-controls-col">
                <label className="atlas-topic-filter">
                  <span>Фильтр темы / ветки:</span>
                  <select
                    aria-label="Фильтр темы пары"
                    value={topicThreadKey}
                    onChange={(e) => onTopicChange(e.target.value, effectivePairKey)}
                  >
                    <option value="">Весь снимок</option>
                    {topicMissingFromOptions ? (
                      <option value={topicThreadKey}>
                        Тема: {topicThreadKey} (вне списка пары)
                      </option>
                    ) : null}
                    {atlas.available_topics.map((topic) => (
                      <option key={topic.thread_key} value={topic.thread_key}>
                        {topic.title} (v{topic.version})
                      </option>
                    ))}
                  </select>
                </label>

                <div className="lens-switcher" role="tablist" aria-label="Линзы пары">
                  <button
                    type="button"
                    className={lens === '' ? 'lens-pill active' : 'lens-pill'}
                    onClick={() => onLensChange('', effectivePairKey)}
                  >
                    Все линзы
                  </button>
                  {ALL_LENSES.map((item) => {
                    const count = atlas.live_claims.lens_counts?.[item] ?? 0
                    const hasData =
                      count > 0 || atlas.live_claims.available_lenses.includes(item)
                    return (
                      <button
                        key={item}
                        type="button"
                        className={`${lens === item ? 'lens-pill active' : 'lens-pill'}${
                          hasData ? ' has-data' : ''
                        }`}
                        onClick={() => onLensChange(item, effectivePairKey)}
                      >
                        {LENS_LABELS[item]}
                        <span className="lens-count-badge" aria-hidden="true">
                          {count}
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>

            {lens && atlas.live_claims.items.length === 0 ? (
              <p className="lens-empty-inline-note" role="status">
                Линзы фильтруют сохранённые выводы: в линзе «{LENS_LABELS[lens]}» для этой пары
                пока 0 выводов, поэтому описательные метрики ниже не скрываются.
              </p>
            ) : null}

            <div
              className={`search-banner ${atlas.interaction_status === 'observed' ? 'info' : 'partial'}`}
              role="status"
            >
              <strong>
                {atlas.interaction_status === 'observed'
                  ? 'Наблюдаемое взаимодействие'
                  : atlas.interaction_status === 'sparse'
                    ? 'Разреженное взаимодействие'
                    : 'Прямое взаимодействие не наблюдалось'}
                :
              </strong>{' '}
              {atlas.availability_note}
            </div>

            <div className="hx-pairs-hero-grid">
              <ChronologicalLadderSvg
                corpusId={corpusId}
                atlas={atlas}
                topicThreadKey={topicThreadKey}
                hasWorkspaceMessages={hasWorkspaceMessages}
                onOpenSourceAnchor={onOpenSourceAnchor}
              />
              <PairIsotypeSummary atlas={atlas} />
            </div>

            <div className="atlas-dimensions-grid">
              <section className="atlas-card" aria-label="Вовлечённость и направленность">
                <div className="section-title-row">
                  <Users aria-hidden="true" size={16} />
                  <h3>Вовлечённость (отдельно от согласия)</h3>
                </div>
                <dl className="atlas-kv-grid">
                  <div>
                    <dt>Всего направленных ответов</dt>
                    <dd>{atlas.engagement.total_directed_replies}</dd>
                  </div>
                  <div>
                    <dt>
                      {atlas.participant_a.display_name} → {atlas.participant_b.display_name}
                    </dt>
                    <dd>
                      {atlas.engagement.a_to_b_replies} (мед. пауза{' '}
                      {formatLatency(atlas.engagement.median_a_to_b_latency_seconds)})
                    </dd>
                  </div>
                  <div>
                    <dt>
                      {atlas.participant_b.display_name} → {atlas.participant_a.display_name}
                    </dt>
                    <dd>
                      {atlas.engagement.b_to_a_replies} (мед. пауза{' '}
                      {formatLatency(atlas.engagement.median_b_to_a_latency_seconds)})
                    </dd>
                  </div>
                  <div>
                    <dt>Инициации обмена</dt>
                    <dd>
                      {atlas.participant_a.display_name}: {atlas.engagement.a_initiations} ·{' '}
                      {atlas.participant_b.display_name}: {atlas.engagement.b_initiations}
                    </dd>
                  </div>
                  <div>
                    <dt>Устойчивых обменов (3+ реплик)</dt>
                    <dd>{atlas.engagement.sustained_exchange_count}</dd>
                  </div>
                  <div>
                    <dt>Развёрнутых ответов (≥60 симв.)</dt>
                    <dd>
                      {atlas.engagement.substantive_turn_count} (
                      {formatShare(atlas.engagement.substantive_turn_share)})
                    </dd>
                  </div>
                </dl>

                <div className="atlas-baseline-box">
                  <strong>Базовый контекст по снимку:</strong>{' '}
                  {atlas.participant_a.display_name} направляет{' '}
                  {formatShare(atlas.baseline.a_share_directed_to_b)} ответов к{' '}
                  {atlas.participant_b.display_name} ({atlas.baseline.a_full_snapshot_to_b_replies}/
                  {atlas.baseline.a_total_explicit_replies}); {atlas.participant_b.display_name} —{' '}
                  {formatShare(atlas.baseline.b_share_directed_to_a)} (
                  {atlas.baseline.b_full_snapshot_to_a_replies}/
                  {atlas.baseline.b_total_explicit_replies}).
                </div>
              </section>

              <section className="atlas-card" aria-label="Выраженное согласие и возражения">
                <div className="section-title-row">
                  <Scale aria-hidden="true" size={16} />
                  <h3>Выраженное согласие и расхождения</h3>
                </div>
                <p className="muted-note">{atlas.expressed_alignment.note}</p>
                {atlas.expressed_alignment.status === 'unavailable' ? (
                  <div className="search-banner partial atlas-alignment-cta" role="status">
                    <span>Оценка согласия/возражения недоступна в выбранной области.</span>
                    <button
                      type="button"
                      className="secondary-small"
                      disabled={streamingDiscourseMutation.isPending}
                      onClick={() => streamingDiscourseMutation.mutate(atlas.snapshot_id)}
                    >
                      <RefreshCw
                        aria-hidden="true"
                        size={12}
                        className={streamingDiscourseMutation.isPending ? 'spin-icon' : ''}
                      />{' '}
                      {streamingDiscourseMutation.isPending
                        ? 'Потоковый расчёт по ответам…'
                        : 'Рассчитать согласие/возражение по явным ответам'}
                    </button>
                    {streamingDiscourseMutation.isError ? (
                      <span className="date-slice-error">
                        {streamingDiscourseMutation.error instanceof Error
                          ? streamingDiscourseMutation.error.message
                          : String(streamingDiscourseMutation.error)}
                      </span>
                    ) : null}
                  </div>
                ) : (
                  <>
                    <div className="atlas-alignment-counts">
                      <span className="align-pill agree">
                        Согласие: {atlas.expressed_alignment.agreeing_count}
                      </span>
                      <span className="align-pill disagree">
                        Возражение: {atlas.expressed_alignment.disagreeing_count}
                      </span>
                      <span className="align-pill uncertain">
                        Уточнение / спорно: {atlas.expressed_alignment.uncertain_or_repair_count}
                      </span>
                    </div>
                    <div className="atlas-episodes-list">
                      {[
                        ...atlas.expressed_alignment.agreeing_episodes.map((ep) => ({
                          ...ep,
                          bucketLabel: 'Согласие',
                        })),
                        ...atlas.expressed_alignment.disagreeing_episodes.map((ep) => ({
                          ...ep,
                          bucketLabel: 'Возражение',
                        })),
                        ...atlas.expressed_alignment.uncertain_or_repair_episodes.map((ep) => ({
                          ...ep,
                          bucketLabel: 'Уточнение',
                        })),
                      ].map((ep) => (
                        <div
                          key={`${ep.origin}-${ep.message_id}-${ep.relation_type}`}
                          className="atlas-episode-row"
                        >
                          <div className="atlas-episode-head">
                            <span className="revision-chip">{ep.bucketLabel}</span>
                            <strong>
                              {ep.speaker_name} → {ep.target_speaker_name}
                            </strong>
                            <span className="muted-note">{ep.relation_type}</span>
                          </div>
                          <p className="atlas-episode-excerpt">«{ep.excerpt}»</p>
                          <div className="atlas-episode-actions">
                            <button
                              type="button"
                              className="evidence-jump-btn"
                              onClick={() =>
                                onOpenSourceAnchor({
                                  corpusId: ep.source_anchor.corpus_id,
                                  snapshotId: ep.source_anchor.snapshot_id,
                                  messageId: ep.source_anchor.message_id,
                                  revisionId: ep.source_anchor.revision_id,
                                })
                              }
                            >
                              <ExternalLink aria-hidden="true" size={13} /> Открыть в источнике
                            </button>
                            {ep.thread_key ? (
                              <button
                                type="button"
                                className="placement-jump-btn"
                                onClick={() => onNavigatePlacement('idea', ep.thread_key!, lens)}
                              >
                                Ветка: {ep.thread_title || ep.thread_key}
                              </button>
                            ) : null}
                          </div>
                        </div>
                      ))}
                    </div>
                  </>
                )}
              </section>
            </div>

            {atlas.triad_episodes.length > 0 ? (
              <section className="atlas-card" aria-label="Эпизоды с третьим участником">
                <h3>Участие третьих сторон ({atlas.triad_episodes.length})</h3>
                <div className="atlas-episodes-list">
                  {atlas.triad_episodes.map((tr) => (
                    <div key={`${tr.message_id}-${tr.direction}`} className="atlas-episode-row">
                      <div className="atlas-episode-head">
                        <strong>{tr.third_participant_name}</strong>
                        <span className="muted-note">
                          {tr.direction === 'third_replied_to_pair'
                            ? `ответил(а) участнику ${tr.target_sender_name}`
                            : `участник ${tr.target_sender_name} ответил(а) третьему`}
                        </span>
                      </div>
                      <p className="atlas-episode-excerpt">«{tr.excerpt}»</p>
                      <div className="atlas-episode-actions">
                        <button
                          type="button"
                          className="evidence-jump-btn"
                          onClick={() =>
                            onOpenSourceAnchor({
                              corpusId: tr.source_anchor.corpus_id,
                              snapshotId: tr.source_anchor.snapshot_id,
                              messageId: tr.source_anchor.message_id,
                              revisionId: tr.source_anchor.revision_id,
                            })
                          }
                        >
                          <ExternalLink aria-hidden="true" size={13} /> Открыть эпизод в контексте
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {lens && atlas.live_claims.items.length === 0 ? (
              <div className="search-banner info" role="status">
                В линзе «{LENS_LABELS[lens]}» для этой пары пока нет подтверждённых выводов.
              </div>
            ) : null}

            {atlas.live_claims.items.length > 0 ? (
              <section className="shared-claims-stack" aria-label="Живые выводы о паре">
                <h3>Связанные интерпретации пары</h3>
                {atlas.live_claims.items.map((item) => (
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
