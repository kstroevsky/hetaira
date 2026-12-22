import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, Link2 } from 'lucide-react'
import { type ReactNode, useState } from 'react'

import { fetchGroupPortrait } from '../api/client'
import type {
  ComparisonComputedResult,
  EvidenceBasketItem,
  InterpretationLens,
  MessageItem,
  MissingnessBounds,
  SourceAnchorRef,
} from '../api/types'
import type { SourceDeepLink } from '../sourceLinkState'
import type { GuideChapterId } from './guide/HowToReadView'
import { PortraitLeads, PortraitPeopleRows } from './GroupPortraitSections'
import { MetricTip } from './MetricTip'
import { pluralRu } from './ui/pluralRu'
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
  /** Shared group interpretations: a folded row, or an open section while a lens is on. */
  renderFindings?: (layout: 'row' | 'section') => ReactNode
}

function fmtInt(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return value.toLocaleString('ru-RU')
}

const decimal = new Intl.NumberFormat('ru-RU', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})

function fmtRatePct(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${decimal.format(value)}\u00a0%`
}

function fmtPp(value: number | null | undefined, unit = true): string {
  if (value === null || value === undefined) return '—'
  const sign = Math.abs(value) < 0.05 ? '' : value < 0 ? '−' : '+'
  return `${sign}${decimal.format(Math.abs(value))}${unit ? '\u00a0п.п.' : ''}`
}

/** «с ноября 2024 по май 2025»; UTC, like every other date of the snapshot. */
function fmtMonthSpan(from: string | null, to: string | null): string {
  if (!from || !to) return ''
  const start = new Date(from)
  const end = new Date(to)
  const month = (date: Date, genitive: boolean) =>
    new Intl.DateTimeFormat('ru-RU', {
      ...(genitive ? { day: 'numeric' } : {}),
      month: 'long',
      timeZone: 'UTC',
    })
      .format(date)
      .replace(/^\d+\s/, '')
  const last = `${month(end, false)} ${end.getUTCFullYear()}`
  return from.slice(0, 7) === to.slice(0, 7)
    ? ` за ${last}`
    : ` с ${month(start, true)} ${start.getUTCFullYear()} по ${last}`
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
  renderFindings,
}: GroupPortraitPanelProps) {
  const [splitDateState, setSplitDateState] = useState<{ corpusId: string; date: string }>({
    corpusId,
    date: '',
  })
  /** Text being typed into the date field; applied only once it is a full, plausible date. */
  const [splitDraft, setSplitDraft] = useState<string | null>(null)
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
  if (portraitQuery.isPending) {
    return (
      <section className="portrait-panel" aria-label="Живой портрет группы">
        <p className="ov-note" role="status">Загружаем портрет группы…</p>
      </section>
    )
  }

  const coverage = data?.coverage ?? null
  const pc = data?.period_comparison ?? null
  const allResult = pc?.all_participants?.result ?? null
  const kit = allResult?.kitagawa_decomposition ?? null
  const bounds = allResult?.missingness_bounds ?? null
  const contResult = pc?.continuing_participants?.result ?? null

  const ready = Boolean(data && coverage && pc)
  const autoDate = pc?.split_at?.slice(0, 10) ?? ''
  const unknown = coverage?.unresolved_sender_messages ?? 0
  const lensCount = (item: InterpretationLens) =>
    (data?.live_claims.lens_counts?.[item] ?? 0) + (data?.lead_lens_counts?.[item] ?? 0)

  const applySplitDate = (value: string) => {
    setSplitDraft(value)
    if (/^(19|20)\d\d-/.test(value)) setSplitDateState({ corpusId, date: value })
  }

  const openAnchor = (anchor: SourceAnchorRef) => {
    onOpenSourceAnchor({
      corpusId: anchor.corpus_id,
      snapshotId: anchor.snapshot_id,
      messageId: anchor.message_id,
      revisionId: anchor.revision_id,
    })
  }

  return (
    <section className="portrait-panel" aria-label="Живой портрет группы">
      <header className="ov-head">
        <div>
          <h1>Портрет сообщества</h1>
          {coverage && data ? (
            <p>
              {fmtInt(coverage.total_messages)}{' '}
              {pluralRu(coverage.total_messages, 'сообщение', 'сообщения', 'сообщений')}
              {fmtMonthSpan(data.archive_min_sent_at, data.archive_max_sent_at)}.{' '}
              {fmtInt(coverage.resolved_participants_count)}{' '}
              {pluralRu(coverage.resolved_participants_count, 'аккаунт', 'аккаунта', 'аккаунтов')} и{' '}
              {fmtInt(coverage.explicit_replies_in_snapshot)}{' '}
              {pluralRu(
                coverage.explicit_replies_in_snapshot,
                'явный ответ',
                'явных ответа',
                'явных ответов',
              )}
              .
            </p>
          ) : null}
        </div>
        <div className="ov-split">
          <label htmlFor="group-portrait-split-date">Граница периодов</label>
          <input
            id="group-portrait-split-date"
            type="date"
            value={splitDraft ?? (splitDate || autoDate)}
            onChange={(e) => applySplitDate(e.target.value)}
            onBlur={() => setSplitDraft(null)}
          />
          {splitDate ? (
            <button
              type="button"
              className="ov-link"
              onClick={() => {
                setSplitDraft(null)
                setSplitDateState({ corpusId, date: '' })
              }}
            >
              Авто-середина
            </button>
          ) : null}
        </div>
      </header>

      {portraitQuery.isError ? (
        <div className="search-banner error" role="alert">
          Не удалось построить живой портрет группы:{' '}
          {portraitQuery.error instanceof Error
            ? portraitQuery.error.message
            : String(portraitQuery.error)}
        </div>
      ) : null}

      {!ready && !portraitQuery.isError ? (
        <p className="ov-note" role="status">Для этого снимка портрета группы нет.</p>
      ) : null}

      {data && coverage && pc ? (
        <>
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

                  {unknown > 0 ? (
                    <p className="ov-unknown">
                      <span>
                        {fmtInt(unknown)} {pluralRu(unknown, 'реплика', 'реплики', 'реплик')} без
                        установленного автора{' '}
                        {activity ? `${pluralRu(unknown, 'видна', 'видны', 'видны')} на ленте, но ` : ''}в
                        счёт не {pluralRu(unknown, 'входит', 'входят', 'входят')}.
                      </span>
                      <button
                        type="button"
                        className="ov-link"
                        aria-expanded={reviewerOpen}
                        onClick={() => setReviewerOpenScope(reviewerOpen ? null : currentScopeKey)}
                      >
                        <Link2 aria-hidden="true" size={15} />
                        {reviewerOpen ? 'Скрыть сверку' : 'Разобрать'}
                      </button>
                    </p>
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
                            <MetricTip title="Доля реплик с явным ответом">
                              Реплика считается получившей отклик, если на неё есть явный ответ
                              установленного автора. Ответ неустановленного автора и хвост архива
                              дают статус «неизвестно»: они не приравниваются к нулю, а расширяют
                              границы.
                            </MetricTip>
                          </h3>
                        </div>
                        {onOpenGuide ? (
                          <button
                            type="button"
                            className="ov-link"
                            onClick={() => onOpenGuide('kitagawa')}
                          >
                            Как среднее обманывает
                            <ArrowRight aria-hidden="true" size={15} />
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
                              ? `от ${fmtPp(bounds.diff_lower_pp, false)} до ${fmtPp(bounds.diff_upper_pp)}`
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
                    </div>
                  )}
                  <details className="hx-dis">
                    <summary>Как посчитали</summary>
                    <div className="hx-dis-body">
                      {pc.available ? (
                        <>
                          <span>
                            Считаем долю реплик, на которые ответили: короткие реплики сравниваются
                            с короткими, длинные с длинными (разложение Китагавы на общей базе).
                          </span>
                          <span>
                            Общий сдвиг {fmtPp(allResult?.total_change_pp)}: до{' '}
                            {fmtRatePct(allResult?.pooled_before_pp)}, после{' '}
                            {fmtRatePct(allResult?.pooled_after_pp)}. У тех, кто писал в обоих
                            периодах ({pc.continuing_participants_count}):{' '}
                            {pc.continuing_participants?.available
                              ? fmtPp(contResult?.total_change_pp)
                              : 'нет пересечения'}
                            .
                          </span>
                          <span>
                            Участники только раннего периода: {pc.before_only_participants_count},
                            только позднего: {pc.after_only_participants_count}.
                          </span>
                          {pc.reversals_or_notes.map((note) => (
                            <span key={note}>{note}</span>
                          ))}
                        </>
                      ) : null}
                      <span>
                        Автор установлен у {fmtInt(coverage.resolved_sender_messages)} из{' '}
                        {fmtInt(coverage.total_messages)} сообщений. Ответов, чья цель не найдена в
                        архиве: {fmtInt(coverage.missing_reply_targets_count)}. Сообщений за
                        последние {coverage.censor_window_hours} ч, ответ на которые мог не успеть
                        попасть в архив: {fmtInt(coverage.right_censored_messages_count)}.
                      </span>
                      <span>{coverage.archive_bounded_note}</span>
                    </div>
                  </details>
                </>
              )
            })()}
          </article>
          {reviewerOpen ? (
            <UnresolvedSendersReviewer
              corpusId={corpusId}
              snapshotId={data.snapshot_id}
              onOpenSourceAnchor={onOpenSourceAnchor}
              onClose={() => setReviewerOpenScope(null)}
            />
          ) : null}
        </>
      ) : null}

      {onLensChange || (data?.discovery_leads?.length ?? 0) > 0 ? (
        <section className="ov-sec" aria-label="С чего начать чтение">
          <h2>С чего начать чтение</h2>
          {onLensChange ? (
            <div className="ov-lens" role="group" aria-label="Линзы портрета группы">
              <button type="button" aria-pressed={lens === ''} onClick={() => onLensChange('')}>
                Все линзы
              </button>
              {ALL_LENSES.map((item) => {
                const count = ready ? lensCount(item) : null
                return (
                  <button
                    key={item}
                    type="button"
                    aria-pressed={lens === item}
                    className={count === 0 ? 'zero' : undefined}
                    onClick={() => onLensChange(item)}
                  >
                    {LENS_LABELS[item]}
                    {count === null ? null : <span aria-hidden="true">{count}</span>}
                  </button>
                )
              })}
            </div>
          ) : null}
          {ready && data ? (
            lens && lensCount(lens) === 0 && data.discovery_leads.length === 0 ? (
              <p className="ov-note" role="status">
                В линзе «{LENS_LABELS[lens]}» пока нет ни выводов, ни точек входа. Всё остальное на
                странице от линзы не зависит.
              </p>
            ) : (
              <PortraitLeads
                data={data}
                lens={lens}
                lensLabels={LENS_LABELS}
                onOpenAnchor={openAnchor}
                onNavigatePlacement={onNavigatePlacement}
              />
            )
          ) : null}
        </section>
      ) : null}

      {lens || !ready ? renderFindings?.('section') : null}

      {ready && data ? (
        <PortraitPeopleRows
          data={data}
          lens={lens}
          onOpenAnchor={openAnchor}
          onNavigatePlacement={onNavigatePlacement}
          onPinEvidence={onPinEvidence}
          findings={lens ? null : renderFindings?.('row')}
        />
      ) : null}
    </section>
  )
}
