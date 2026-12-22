import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, BookmarkPlus, Compass, GitBranch, Link2, MessageSquare, Users } from 'lucide-react'
import { useState } from 'react'

import { fetchGroupPortrait } from '../api/client'
import type {
  ComparisonComputedResult,
  EvidenceBasketItem,
  InterpretationLens,
  MessageItem,
  MissingnessBounds,
  PortraitTurnCard,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import type { GuideChapterId } from './guide/HowToReadView'
import { RangeBar } from './ui/EpistemicMarks'
import { SessionReplyRibbon } from './ui/SessionReplyRibbon'
import { UnresolvedSendersReviewer } from './UnresolvedSendersReviewer'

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

type GroupPortraitPanelProps = {
  corpusId: string
  snapshotId?: string
  lens: InterpretationLens | ''
  onLensChange?: (lens: InterpretationLens | '') => void
  onOpenSourceAnchor: (link: SourceDeepLink) => void
  onNavigatePlacement: (
    viewType: 'group' | 'participant' | 'pair' | 'idea',
    subjectId: string | null,
    lens: InterpretationLens | '',
  ) => void
  onPinEvidence?: (item: EvidenceBasketItem) => void
  onOpenGuide?: (chapter: GuideChapterId) => void
  messages?: MessageItem[]
  /** Snapshot that `messages` belong to; another snapshot's messages are never drawn. */
  messagesSnapshotId?: string | null
  onOpenTimeline?: () => void
  onOpenMessage?: (messageId: string) => void
}

function fmtInt(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return value.toLocaleString('ru-RU')
}

function fmtPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function fmtRatePct(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${value.toFixed(1)}%`
}

function fmtPp(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${value >= 0 ? '+' : ''}${value.toFixed(1)} п.п.`
}

/** The direction is named only when the missingness bounds settle it. */
function replyShiftTitle(
  totals: ComparisonComputedResult['totals'] | null,
  bounds: MissingnessBounds | null,
): string {
  if (!totals || totals.before.eligible === 0 || totals.after.eligible === 0) {
    return 'Сравнение раннего и позднего периодов (Китагава и границы неопределённости)'
  }
  const count = (p: { eligible: number; confirmed: number; unresolved: number }) =>
    `${fmtInt(p.eligible - p.confirmed - p.unresolved)} из ${fmtInt(p.eligible)}`
  const numbers = `было ${count(totals.before)}, стало ${count(totals.after)}`
  if (!bounds || bounds.crosses_zero) return `Реплики без ответа: ${numbers}`
  return bounds.diff_lower.startsWith('-')
    ? `Реплики чаще остаются без ответа: ${numbers}`
    : `Реплики реже остаются без ответа: ${numbers}`
}

function turnToBasketItem(
  turn: PortraitTurnCard,
  role: 'support' | 'exception' | 'context' = 'support',
): EvidenceBasketItem {
  return {
    corpus_id: turn.source_anchor.corpus_id,
    snapshot_id: turn.source_anchor.snapshot_id,
    message_id: turn.message_id,
    revision_id: turn.revision_id,
    sender_name: turn.sender_name,
    sent_at: turn.sent_at,
    excerpt: turn.excerpt,
    role,
    rationale: turn.role_note ?? '',
  }
}

export function GroupPortraitPanel({
  corpusId,
  snapshotId,
  lens,
  onLensChange,
  onOpenSourceAnchor,
  onNavigatePlacement,
  onPinEvidence,
  onOpenGuide,
  messages = [],
  messagesSnapshotId,
  onOpenTimeline,
  onOpenMessage,
}: GroupPortraitPanelProps) {
  const [splitDateState, setSplitDateState] = useState<{ corpusId: string; date: string }>({
    corpusId,
    date: '',
  })
  const [reviewerOpenScope, setReviewerOpenScope] = useState<string | null>(null)
  const currentScopeKey = `${corpusId}:${snapshotId ?? 'latest'}`
  const reviewerOpen = reviewerOpenScope === currentScopeKey
  const splitDate = splitDateState.corpusId === corpusId ? splitDateState.date : ''
  const splitAtIso = splitDate ? `${splitDate}T00:00:00Z` : undefined

  const portraitQuery = useQuery({
    queryKey: ['group-portrait', corpusId, snapshotId ?? 'latest', splitAtIso ?? '', lens],
    queryFn: ({ signal }) =>
      fetchGroupPortrait(
        corpusId,
        {
          ...(snapshotId ? { snapshotId } : {}),
          ...(splitAtIso ? { splitAt: splitAtIso } : {}),
          ...(lens ? { lens } : {}),
        },
        signal,
      ),
    enabled: Boolean(corpusId),
    placeholderData: (prev) => (prev && prev.corpus_id === corpusId ? prev : undefined),
  })

  const data = portraitQuery.data
  if (!data && !portraitQuery.isError) {
    return null
  }

  const coverage = data?.coverage ?? null
  const pc = data?.period_comparison ?? null
  const allResult = pc?.all_participants?.result ?? null
  const kit = allResult?.kitagawa_decomposition ?? null
  const bounds = allResult?.missingness_bounds ?? null
  const contResult = pc?.continuing_participants?.result ?? null

  const openTurn = (turn: PortraitTurnCard) => {
    onOpenSourceAnchor({
      corpusId: turn.source_anchor.corpus_id,
      snapshotId: turn.source_anchor.snapshot_id,
      messageId: turn.source_anchor.message_id,
      revisionId: turn.source_anchor.revision_id,
    })
  }

  return (
    <section className="portrait-panel" aria-label="Живой портрет группы">
      <div className="shared-section-header">
        <div>
          <span className="panel-kicker">ЖИВОЙ ПОРТРЕТ ГРУППЫ · P1.1</span>
          <h2>Портрет сообщества по снимку архива</h2>
        </div>
        <div className="portrait-split-control">
          <label htmlFor="group-portrait-split-date">Дата разбиения периодов</label>
          <input
            id="group-portrait-split-date"
            type="date"
            value={splitDate}
            onChange={(e) => setSplitDateState({ corpusId, date: e.target.value })}
          />
          {splitDate ? (
            <button
              type="button"
              className="secondary-btn"
              onClick={() => setSplitDateState({ corpusId, date: '' })}
            >
              Авто-середина
            </button>
          ) : null}
        </div>
      </div>

      {onLensChange ? (
        <>
          <div className="lens-switcher" role="tablist" aria-label="Линзы портрета группы">
            <button
              type="button"
              className={lens === '' ? 'lens-pill active' : 'lens-pill'}
              onClick={() => onLensChange('')}
            >
              Все линзы
            </button>
            {ALL_LENSES.map((item) => {
              const claimCount = data?.live_claims.lens_counts?.[item] ?? 0
              const leadCount = data?.lead_lens_counts?.[item] ?? 0
              const count = claimCount + leadCount
              const hasData =
                count > 0 || (data?.live_claims.available_lenses ?? []).includes(item)
              return (
                <button
                  key={item}
                  type="button"
                  className={`${lens === item ? 'lens-pill active' : 'lens-pill'}${hasData ? ' has-data' : ''}`}
                  onClick={() => onLensChange(item)}
                >
                  {LENS_LABELS[item]}
                  {data ? (
                    <span className="lens-count-badge" aria-hidden="true">
                      {count}
                    </span>
                  ) : null}
                </button>
              )
            })}
          </div>
          {lens &&
          data &&
          (data.live_claims.lens_counts?.[lens] ?? 0) === 0 &&
          data.discovery_leads.length === 0 ? (
            <p className="lens-empty-inline-note" role="status">
              Линзы фильтруют сохранённые выводы и точки входа: в линзе «{LENS_LABELS[lens]}» их
              пока 0, поэтому ниже показана общая описательная сводка снимка.
            </p>
          ) : null}
        </>
      ) : null}

      {portraitQuery.isError ? (
        <div className="search-banner error" role="alert">
          Не удалось построить живой портрет группы:{' '}
          {portraitQuery.error instanceof Error
            ? portraitQuery.error.message
            : String(portraitQuery.error)}
        </div>
      ) : null}

      {data && coverage && pc ? (
        <>
          <div className="portrait-coverage-strip" role="region" aria-label="Покрытие снимка">
            <span>
              Сообщений: <strong>{fmtInt(coverage.total_messages)}</strong> (установленных авторов:{' '}
              {fmtInt(coverage.resolved_sender_messages)})
            </span>
            <span>
              Участников в снимке: <strong>{fmtInt(coverage.resolved_participants_count)}</strong>
            </span>
            <span>
              Явных ответов: <strong>{fmtInt(coverage.explicit_replies_in_snapshot)}</strong>
            </span>
            <span>
              Ненайденных целей ответа: <strong>{fmtInt(coverage.missing_reply_targets_count)}</strong>
            </span>
            <span>
              Цензурировано на хвосте ({coverage.censor_window_hours}ч):{' '}
              <strong>{fmtInt(coverage.right_censored_messages_count)}</strong>
            </span>
            {coverage.unresolved_sender_messages > 0 ? (
              <span className="portrait-warn-badge">
                <AlertTriangle aria-hidden="true" size={14} /> Без установленного автора:{' '}
                {fmtInt(coverage.unresolved_sender_messages)} (исключены из персональных таблиц)
                <button
                  type="button"
                  className="portrait-warn-action"
                  onClick={() =>
                    setReviewerOpenScope((prev) =>
                      prev === currentScopeKey ? null : currentScopeKey,
                    )
                  }
                >
                  <Link2 aria-hidden="true" size={12} />{' '}
                  {reviewerOpen ? 'Скрыть сверку' : 'Разобрать / связать'}
                </button>
              </span>
            ) : null}
          </div>
          {reviewerOpen ? (
            <UnresolvedSendersReviewer
              corpusId={corpusId}
              snapshotId={data.snapshot_id}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onClose={() => setReviewerOpenScope(null)}
            />
          ) : null}
          <p className="muted-note portrait-archive-note">{coverage.archive_bounded_note}</p>

          {/* Hero Card: 1:1 Session Reply-Ribbon + 3-Column Kitagawa Breakdown */}
          <article className="hx-fig hx-hero" aria-label="Сравнение периодов и состав группы">
            {(() => {
              const totals = allResult?.totals ?? null
              const activity = data.reply_activity?.days.length ? data.reply_activity : null
              const heroTitle = replyShiftTitle(totals, bounds)

              const withinVal = kit?.status === 'available' ? (kit.within_context_change_pp ?? 0) : 0
              const compVal = kit?.status === 'available' ? (kit.composition_change_pp ?? 0) : 0
              const lowVal = bounds?.diff_lower_pp ?? 0
              const highVal = bounds?.diff_upper_pp ?? 0
              const scalePts = [0, withinVal, compVal, lowVal, highVal]
              const minS = Math.min(...scalePts, 0)
              const maxS = Math.max(...scalePts, 10)
              const span = Math.max(maxS - minS, 1)
              const pctOf = (v: number) => Math.max(0, Math.min(100, ((v - minS) / span) * 100))
              const zeroPct = pctOf(0)
              const segStyle = (a: number, b: number) => ({
                left: `${pctOf(Math.min(a, b))}%`,
                width: `${Math.max(pctOf(Math.max(a, b)) - pctOf(Math.min(a, b)), 1.5)}%`,
              })

              return (
                <>
                  <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', flexWrap: 'wrap' }}>
                    <div style={{ display: 'grid', gap: '4px', flex: '1 1 380px' }}>
                      <h2>{heroTitle}</h2>
                      <p>
                        {activity
                          ? 'Вверх — реплики с ответом, вниз под линию — без ответа. Пустое место — дни, за которые в архиве нет сообщений.'
                          : 'Сравнение до и после границы периодов с разделением вклада состава и пропусков.'}
                      </p>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                      {pc.split_at ? (
                        <span className="atlas-pill">Граница: {pc.split_at.slice(0, 10)}</span>
                      ) : null}
                      {onOpenTimeline ? (
                        <button type="button" className="secondary-small" onClick={onOpenTimeline}>
                          Открыть ленту
                        </button>
                      ) : null}
                    </div>
                  </header>

                  {activity ? (
                    <SessionReplyRibbon
                      key={`${data.corpus_id}:${data.snapshot_id}`}
                      activity={activity}
                      messages={messagesSnapshotId === data.snapshot_id ? messages : undefined}
                      splitAtIso={pc.split_at}
                      totals={totals}
                      onSelectMessage={onOpenMessage}
                      onOpenMessage={(messageId) =>
                        onOpenSourceAnchor({
                          corpusId: data.corpus_id,
                          snapshotId: data.snapshot_id,
                          messageId,
                        })
                      }
                    />
                  ) : null}

                  {!pc.available ? (
                    <div className="search-banner info" role="status">
                      {pc.unavailable_reason ?? 'Сравнение периодов недоступно для этого снимка.'}
                    </div>
                  ) : (
                    <div className="hx-kit3-wrap">
                      <div className="hx-kit3-head">
                        <div>
                          <h3>
                            {bounds?.direction_ambiguous
                              ? 'Неизвестные ответы могут отменить эту разницу'
                              : 'Длина реплик и неизвестные ответы эту разницу не объясняют'}
                          </h3>
                          <span className="hx-cap">
                            Общий сдвиг {fmtPp(allResult?.total_change_pp)} · До:{' '}
                            {fmtRatePct(allResult?.pooled_before_pp)} → После:{' '}
                            {fmtRatePct(allResult?.pooled_after_pp)} · Постоянная когорта (
                            {pc.continuing_participants_count}):{' '}
                            {pc.continuing_participants?.available
                              ? fmtPp(contResult?.total_change_pp)
                              : 'нет пересечения'}
                          </span>
                        </div>
                        {onOpenGuide ? (
                          <button
                            type="button"
                            className="link-inline"
                            onClick={() => onOpenGuide('kitagawa')}
                          >
                            → Как среднее обманывает
                          </button>
                        ) : null}
                      </div>

                      <div className="hx-kit3">
                        <div className="hx-kit3-col">
                          <div className="hx-kit3-q">Отвечают чаще при той же длине реплик?</div>
                          <div className="hx-kit3-a">
                            {kit?.status !== 'available'
                              ? 'Недоступно'
                              : Math.abs(withinVal) < 0.5
                                ? 'Почти нет'
                                : withinVal > 0
                                  ? 'Да'
                                  : 'Реже'}
                          </div>
                          <div className="hx-kit3-val">
                            {kit?.status === 'available' ? fmtPp(kit.within_context_change_pp) : '—'}
                          </div>
                          <div className="hx-kit3-bar" aria-hidden="true">
                            <span className="hx-kit3-zero" style={{ left: `${zeroPct}%` }} />
                            {kit?.status === 'available' && Math.abs(withinVal) >= 0.5 ? (
                              <i style={segStyle(0, withinVal)} />
                            ) : (
                              <i className="hollow" style={{ left: `${zeroPct}%` }} />
                            )}
                          </div>
                        </div>

                        <div className="hx-kit3-col">
                          <div className="hx-kit3-q">Или реплики просто стали другой длины?</div>
                          <div className="hx-kit3-a">
                            {kit?.status !== 'available'
                              ? 'Недоступно'
                              : Math.abs(compVal) < 0.5
                                ? 'Нет'
                                : 'Частично'}
                          </div>
                          <div className="hx-kit3-val">
                            {kit?.status === 'available' ? fmtPp(kit.composition_change_pp) : '—'}
                          </div>
                          <div className="hx-kit3-bar" aria-hidden="true">
                            <span className="hx-kit3-zero" style={{ left: `${zeroPct}%` }} />
                            {kit?.status === 'available' && Math.abs(compVal) >= 0.5 ? (
                              <i style={segStyle(0, compVal)} />
                            ) : (
                              <i className="hollow" style={{ left: `${zeroPct}%` }} />
                            )}
                          </div>
                        </div>

                        <div className="hx-kit3-col">
                          <div className="hx-kit3-q">
                            А если все {bounds?.decisive_unresolved_count ?? 0} неизвестных сложатся
                            хуже всего?
                          </div>
                          <div className="hx-kit3-a">
                            {!bounds
                              ? '—'
                              : bounds.direction_ambiguous
                                ? 'Может исчезнуть'
                                : lowVal > 0
                                  ? 'Рост остаётся'
                                  : 'Сдвиг остаётся'}
                          </div>
                          <div className="hx-kit3-val">
                            {bounds
                              ? `от ${fmtPp(bounds.diff_lower_pp)} до ${fmtPp(bounds.diff_upper_pp)}`
                              : '—'}
                          </div>
                          <div className="hx-kit3-bar" aria-hidden="true">
                            <span className="hx-kit3-zero" style={{ left: `${zeroPct}%` }} />
                            {bounds ? (
                              <>
                                {lowVal > 0 ? <i style={segStyle(0, lowVal)} /> : null}
                                {highVal < 0 ? <i style={segStyle(highVal, 0)} /> : null}
                                <i className="hatched" style={segStyle(lowVal, highVal)} />
                              </>
                            ) : null}
                          </div>
                        </div>
                      </div>

                      {kit?.direction_reversal ? (
                        <div className="search-banner warning" role="status">
                          <AlertTriangle aria-hidden="true" size={16} /> Обнаружен сдвиг состава
                          (парадокс Симпсона): на общей области сдвиг{' '}
                          {fmtPp(kit.total_common_change_pp)}, а внутри сопоставимых страт{' '}
                          {fmtPp(kit.within_context_change_pp)}.
                        </div>
                      ) : null}

                      <details className="hx-dis">
                        <summary>Как посчитали</summary>
                        <div className="hx-dis-body">
                          <span>
                            Считаем долю реплик, на которые ответили: короткие реплики сравниваются
                            с короткими, длинные с длинными (разложение Китагавы на общей базе).
                          </span>
                          <span>
                            Участники только раннего периода: {pc.before_only_participants_count} ·
                            только позднего: {pc.after_only_participants_count}.
                          </span>
                          {pc.reversals_or_notes.map((note) => (
                            <span key={note}>{note}</span>
                          ))}
                        </div>
                      </details>
                    </div>
                  )}
                </>
              )
            })()}
          </article>

      {/* Discovery Leads */}
      {data.discovery_leads.length > 0 ? (
        <div className="portrait-subsection" aria-label="Точки входа для расследования">
          <div className="section-title-row">
            <Compass aria-hidden="true" size={16} />
            <h3>Наблюдаемые точки входа в архив ({data.discovery_leads.length})</h3>
          </div>
          <div className="discovery-leads-grid">
            {data.discovery_leads.map((lead) => (
              <article key={lead.lead_id} className="discovery-lead-card">
                <div className="lead-card-meta">
                  <span className="lens-badge">{LENS_LABELS[lead.lens]}</span>
                </div>
                <h4>{lead.title}</h4>
                <p>{lead.summary}</p>
                <p className="muted-note">{lead.why_worth_checking}</p>
                <div className="lead-actions">
                  {lead.target_view === 'source' && lead.source_anchor ? (
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() =>
                        onOpenSourceAnchor({
                          corpusId: lead.source_anchor!.corpus_id,
                          snapshotId: lead.source_anchor!.snapshot_id,
                          messageId: lead.source_anchor!.message_id,
                          revisionId: lead.source_anchor!.revision_id,
                        })
                      }
                    >
                      Открыть исходный обмен
                    </button>
                  ) : lead.target_view !== 'group' && lead.target_view !== 'source' ? (
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() =>
                        onNavigatePlacement(
                          lead.target_view as 'participant' | 'pair' | 'idea',
                          lead.target_subject_id,
                          lens,
                        )
                      }
                    >
                      Перейти к разбору
                    </button>
                  ) : null}
                </div>
              </article>
            ))}
          </div>
        </div>
      ) : null}

      {/* Cultural & Social Entries (non-debate requirement) */}
      <div className="portrait-two-col">
        <article className="portrait-card" aria-label="Культурные и социальные эпизоды">
          <div className="section-title-row">
            <MessageSquare aria-hidden="true" size={16} />
            <h3>Первые появления и совместные обмены</h3>
          </div>

          {data.cultural_and_social_entries.first_observed_welcomes.length > 0 ? (
            <div className="portrait-entry-group">
              <h4>Первые наблюдаемые реплики с откликом (в границах снимка)</h4>
              {data.cultural_and_social_entries.first_observed_welcomes.map((w) => (
                <div key={w.opening_turn.message_id} className="portrait-turn-snippet">
                  <div className="portrait-turn-meta">
                    <strong>{w.participant_name}</strong>
                    <span className="atlas-pill">откликов: {w.replies_count}</span>
                  </div>
                  <p>{w.opening_turn.excerpt}</p>
                  <div className="portrait-turn-actions">
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() => openTurn(w.opening_turn)}
                    >
                      Открыть источник
                    </button>
                    {onPinEvidence ? (
                      <button
                        type="button"
                        className="pin-evidence-btn"
                        onClick={() => onPinEvidence(turnToBasketItem(w.opening_turn, 'support'))}
                      >
                        <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
                      </button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}

          {data.cultural_and_social_entries.joint_multi_person_exchanges.length > 0 ? (
            <div className="portrait-entry-group">
              <h4>Многосторонние совместные обмены (≥3 участников)</h4>
              {data.cultural_and_social_entries.joint_multi_person_exchanges.map((je) => (
                <div key={je.anchor_message_id} className="portrait-turn-snippet">
                  <div className="portrait-turn-meta">
                    <strong>{je.distinct_participants_count} участников</strong>
                    <span>{je.turn_count} реплик</span>
                    <span className="atlas-pill">единое совместное событие</span>
                  </div>
                  <p className="muted-note">{je.participant_names.join(', ')}</p>
                  <p>{je.excerpt}</p>
                  <div className="portrait-turn-actions">
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() =>
                        onOpenSourceAnchor({
                          corpusId: je.source_anchor.corpus_id,
                          snapshotId: je.source_anchor.snapshot_id,
                          messageId: je.source_anchor.message_id,
                          revisionId: je.source_anchor.revision_id,
                        })
                      }
                    >
                      Открыть цепочку
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : null}

          {data.cultural_and_social_entries.unanswered_questions.length > 0 ? (
            <div className="portrait-entry-group">
              <h4>Вопросы без наблюдаемого ответа (вне хвоста)</h4>
              {data.cultural_and_social_entries.unanswered_questions.slice(0, 3).map((q) => (
                <div key={q.message_id} className="portrait-turn-snippet">
                  <div className="portrait-turn-meta">
                    <strong>{q.sender_name}</strong>
                    <span className="muted-note">молчание ≠ отказ</span>
                  </div>
                  <p>{q.excerpt}</p>
                  <div className="portrait-turn-actions">
                    <button
                      type="button"
                      className="evidence-jump-btn"
                      onClick={() => openTurn(q)}
                    >
                      Открыть контекст
                    </button>
                    {onPinEvidence ? (
                      <button
                        type="button"
                        className="pin-evidence-btn"
                        onClick={() => onPinEvidence(turnToBasketItem(q, 'exception'))}
                      >
                        <BookmarkPlus aria-hidden="true" size={13} /> В доказательства
                      </button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </article>

        {/* Descriptive Participation & Attention Table */}
        <article className="portrait-card" aria-label="Участие и распределение откликов">
          <div className="section-title-row">
            <Users aria-hidden="true" size={16} />
            <h3>
              Участие и отклики ({data.attention_and_roles.total_active_resolved_participants})
            </h3>
          </div>
          {data.attention_and_roles.participants.length === 0 ? (
            <p className="muted-note">Нет сообщений от установленных участников в этом снимке.</p>
          ) : (
            <div className="portrait-table-wrap">
              <table className="portrait-table">
                <thead>
                  <tr>
                    <th>Участник</th>
                    <th className="num-cell">Сообщ.</th>
                    <th className="num-cell">Вопр.</th>
                    <th className="num-cell">Исх. / Вх. ответы</th>
                    <th className="num-cell">Доля отклика</th>
                  </tr>
                </thead>
                <tbody>
                  {data.attention_and_roles.participants.slice(0, 10).map((row) => (
                    <tr key={row.participant_id}>
                      <td>
                        <button
                          type="button"
                          className="table-name-link"
                          onClick={() =>
                            onNavigatePlacement('participant', row.participant_id, lens)
                          }
                        >
                          {row.display_name}
                        </button>
                        {(row.linked_accounts_count ?? 0) > 0 ? (
                          <span
                            className="linked-account-mini-badge"
                            title={`Отмечено связанных аккаунтов: ${row.linked_accounts_count}`}
                          >
                            <Link2 aria-hidden="true" size={10} /> +{row.linked_accounts_count} акк.
                          </span>
                        ) : null}
                      </td>
                      <td className="num-cell">{fmtInt(row.messages_sent)}</td>
                      <td className="num-cell">{fmtInt(row.questions_asked)}</td>
                      <td className="num-cell">
                        {fmtInt(row.replies_sent)} / {fmtInt(row.replies_received)}
                      </td>
                      <td className="num-cell">
                        <div style={{ display: 'grid', gap: '4px', minWidth: '104px' }}>
                          <span>
                            {fmtPct(row.incoming_reply_rate_confirmed)}
                            {row.unresolved_outcome_messages > 0
                              ? ` .. ${fmtPct(row.incoming_reply_rate_upper_bound)}`
                              : ''}
                          </span>
                          <RangeBar
                            value={row.incoming_reply_rate_confirmed ?? 0}
                            upperBound={
                              row.unresolved_outcome_messages > 0
                                ? (row.incoming_reply_rate_upper_bound ?? undefined)
                                : undefined
                            }
                            label={`Доля отклика ${row.display_name}`}
                          />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {data.continuing_threads_preview.length > 0 ? (
            <div className="portrait-links-footer">
              <span className="muted-note">
                <GitBranch aria-hidden="true" size={13} /> Активные ветки:
              </span>
              {data.continuing_threads_preview.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className="chip-jump-btn"
                  onClick={() => onNavigatePlacement('idea', t.thread_key, lens)}
                >
                  {t.title}
                </button>
              ))}
            </div>
          ) : null}
        </article>
      </div>
        </>
      ) : null}
    </section>
  )
}
