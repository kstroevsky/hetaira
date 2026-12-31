import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, Link2 } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'

import { fetchGroupPortrait } from '../api/client'
import { IMMUTABLE_SNAPSHOT_QUERY, keepSameScopePlaceholder } from '../api/queryOptions'
import type { LocalGroupPeriodResult } from '../workers/columnarMath'
import { runLocalGroupPeriodCompare, useSnapshotFactsPack } from '../workers/columnarClient'
import type {
  ComparisonComputedResult,
  EvidenceBasketItem,
  InterpretationLens,
  LiveClaimsResponse,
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
import { monthSpanRu, pctFixedRu, ppRu } from './ui/formatRu'
import { ALL_LENSES, LENS_LABELS } from './ui/lenses'
import { LensRow } from './ui/ReadingKit'
import { PortraitSkeleton, SkeletonSplitControls } from './ui/Skeleton'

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
  renderFindings?: (
    layout: 'row' | 'section',
    prefetchedClaims?: LiveClaimsResponse,
    waitForPortrait?: boolean,
  ) => ReactNode
}

function fmtInt(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return value.toLocaleString('ru-RU')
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
  const [censorHoursState, setCensorHoursState] = useState<{ scopeKey: string; hours: number }>({
    scopeKey: `${corpusId}:${snapshotId ?? 'latest'}`,
    hours: 24,
  })
  const [localSlice, setLocalSlice] = useState<{
    scopeKey: string
    splitDate: string
    censorHours: number
    result: LocalGroupPeriodResult
  } | null>(null)
  const [reviewerOpenScope, setReviewerOpenScope] = useState<string | null>(null)
  const currentScopeKey = `${corpusId}:${snapshotId ?? 'latest'}`
  const reviewerOpen = reviewerOpenScope === currentScopeKey
  const splitDate = splitDateState.corpusId === corpusId ? splitDateState.date : ''
  const censorHours =
    censorHoursState.scopeKey === currentScopeKey ? censorHoursState.hours : 24
  const splitAtIso = splitDate ? `${splitDate}T00:00:00Z` : undefined

  // Track which exact `(corpusId, snapshotId)` has a loaded Worker+OPFS pack so scrubbing
  // period boundaries & censor windows runs locally in <3ms with 0 server roundtrips while
  // strictly preventing cross-snapshot drift when switching S1 <-> S2.
  const [readyPackKey, setReadyPackKey] = useState<string>('')
  // If the local Web Worker crashes or fails for a scope, fall back immediately to server
  // `split_at` / `censor_window_hours` queries instead of displaying mismatched auto-split data.
  const [workerFailedScope, setWorkerFailedScope] = useState<string | null>(null)
  const needsCustomSlice = Boolean(splitDate || censorHours !== 24)
  const packMatchesScope =
    Boolean(readyPackKey) &&
    (snapshotId
      ? readyPackKey === `${corpusId}:${snapshotId}`
      : readyPackKey.startsWith(`${corpusId}:`))
  const useLocalWorker = packMatchesScope && workerFailedScope !== currentScopeKey
  const serverSplitAtIso = useLocalWorker ? undefined : splitAtIso
  const serverCensorHours =
    useLocalWorker || censorHours === 24 ? undefined : censorHours
  const portraitQueryKey =
    serverCensorHours !== undefined
      ? ([
          'group-portrait',
          corpusId,
          snapshotId ?? 'latest',
          serverSplitAtIso ?? '',
          lens,
          serverCensorHours,
        ] as const)
      : ([
          'group-portrait',
          corpusId,
          snapshotId ?? 'latest',
          serverSplitAtIso ?? '',
          lens,
        ] as const)

  const portraitQuery = useQuery({
    queryKey: portraitQueryKey,
    queryFn: ({ signal }) =>
      fetchGroupPortrait(
        corpusId,
        {
          ...(snapshotId ? { snapshotId } : {}),
          ...(serverSplitAtIso ? { splitAt: serverSplitAtIso } : {}),
          ...(lens ? { lens } : {}),
          ...(serverCensorHours !== undefined ? { censorWindowHours: serverCensorHours } : {}),
        },
        signal,
      ),
    enabled: Boolean(corpusId),
    placeholderData: (prev, prevQuery) =>
      keepSameScopePlaceholder(prev, prevQuery, {
        corpusId,
        enabled: Boolean(corpusId),
        scopeKeyIndex: 2,
        scopeKey: snapshotId ?? 'latest',
      }),
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })

  const data = portraitQuery.data
  // Until the pack has arrived or failed, its controls keep their place in the header.
  const [settledPackKey, setSettledPackKey] = useState('')
  const factsPack = useSnapshotFactsPack(
    corpusId,
    data?.snapshot_id ?? '',
    Boolean(
      data &&
        data.coverage.total_messages >= 4 &&
        workerFailedScope !== currentScopeKey,
    ),
    portraitQuery.dataUpdatedAt,
    setSettledPackKey,
  )

  useEffect(() => {
    setReadyPackKey(
      factsPack && workerFailedScope !== currentScopeKey ? factsPack.packKey : '',
    )
  }, [factsPack, workerFailedScope, currentScopeKey])

  useEffect(() => {
    if (
      !useLocalWorker ||
      !factsPack ||
      !data ||
      factsPack.packKey !== `${corpusId}:${data.snapshot_id}`
    ) {
      return
    }
    // Compute locally whenever user selects a custom split date or non-default censor window.
    if (!needsCustomSlice) {
      setLocalSlice(null)
      return
    }
    let cancelled = false
    void runLocalGroupPeriodCompare(
      factsPack.packKey,
      splitAtIso ?? null,
      censorHours,
    ).then((res) => {
      if (cancelled) return
      if (res) {
        setLocalSlice({
          scopeKey: currentScopeKey,
          splitDate,
          censorHours,
          result: res,
        })
      } else {
        // Worker crashed or pack was evicted: fall back immediately to authoritative server query.
        setLocalSlice(null)
        setReadyPackKey('')
        setWorkerFailedScope(currentScopeKey)
      }
    })
    return () => {
      cancelled = true
    }
  }, [
    useLocalWorker,
    needsCustomSlice,
    factsPack,
    data,
    corpusId,
    splitDate,
    splitAtIso,
    censorHours,
    currentScopeKey,
  ])

  if (!data && portraitQuery.isPending) {
    return <PortraitSkeleton />
  }

  const activeLocal =
    useLocalWorker &&
    localSlice &&
    localSlice.scopeKey === currentScopeKey &&
    localSlice.splitDate === splitDate &&
    localSlice.censorHours === censorHours
      ? localSlice.result
      : null
  const localSlicePending = Boolean(
    useLocalWorker &&
      needsCustomSlice &&
      data &&
      factsPack &&
      factsPack.packKey === `${corpusId}:${data.snapshot_id}` &&
      !activeLocal,
  )
  const serverSplitMismatched = Boolean(
    !useLocalWorker &&
      data &&
      ((splitDate && data.period_comparison.split_at?.slice(0, 10) !== splitDate) ||
        (censorHours !== 24 && data.coverage.censor_window_hours !== censorHours)),
  )
  const comparisonPending =
    !portraitQuery.isError &&
    (localSlicePending ||
      Boolean(
        !useLocalWorker &&
          needsCustomSlice &&
          (portraitQuery.isFetching || serverSplitMismatched),
      ))
  const comparisonErrorStale = Boolean(portraitQuery.isError && serverSplitMismatched)
  const coverage = data?.coverage
    ? activeLocal
      ? {
          ...data.coverage,
          right_censored_messages_count: activeLocal.right_censored_messages_count,
          censor_window_hours: activeLocal.censor_window_hours,
        }
      : data.coverage
    : null
  const pc = activeLocal ? activeLocal.period_comparison : (data?.period_comparison ?? null)
  const allResult = pc?.all_participants?.result ?? null
  const kit = allResult?.kitagawa_decomposition ?? null
  const bounds = allResult?.missingness_bounds ?? null
  const contResult = pc?.continuing_participants?.result ?? null

  const ready = Boolean(data && coverage && pc)
  const autoDate = pc?.split_at?.slice(0, 10) ?? ''
  const unknown = coverage?.unresolved_sender_messages ?? 0
  const lensCount = (item: InterpretationLens) =>
    (data?.live_claims.lens_counts?.[item] ?? 0) + (data?.lead_lens_counts?.[item] ?? 0)

  const minDayMs = data?.archive_min_sent_at ? Date.parse(data.archive_min_sent_at.slice(0, 10)) : NaN
  const maxDayMs = data?.archive_max_sent_at ? Date.parse(data.archive_max_sent_at.slice(0, 10)) : NaN
  const spanDays =
    Number.isFinite(minDayMs) && Number.isFinite(maxDayMs)
      ? Math.max(0, Math.round((maxDayMs - minDayMs) / 86_400_000))
      : 0
  const packPending = Boolean(
    ready &&
      !factsPack &&
      censorHours === 24 &&
      spanDays > 1 &&
      (coverage?.total_messages ?? 0) >= 4 &&
      workerFailedScope !== currentScopeKey &&
      settledPackKey !== `${corpusId}:${data?.snapshot_id}`,
  )
  const activeDayStr = splitDate || autoDate
  const activeDayOffset =
    spanDays > 0 && activeDayStr
      ? Math.max(
          0,
          Math.min(spanDays, Math.round((Date.parse(activeDayStr) - minDayMs) / 86_400_000)),
        )
      : 0

  const applySplitDate = (value: string) => {
    setSplitDraft(value)
    if (value === '') {
      setSplitDateState({ corpusId, date: '' })
    } else if (/^(19|20)\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/.test(value)) {
      setSplitDateState({ corpusId, date: value })
    }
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
              {monthSpanRu(data.archive_min_sent_at, data.archive_max_sent_at)}.{' '}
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
          {factsPack && spanDays > 1 ? (
            <input
              type="range"
              aria-label="Сдвиг границы периодов по архиву"
              min={1}
              max={Math.max(1, spanDays - 1)}
              step={1}
              value={Math.max(1, Math.min(Math.max(1, spanDays - 1), activeDayOffset))}
              onChange={(e) => {
                const daysOffset = Number(e.target.value)
                const nextIso = new Date(minDayMs + daysOffset * 86_400_000)
                  .toISOString()
                  .slice(0, 10)
                setSplitDraft(null)
                setSplitDateState({ corpusId, date: nextIso })
              }}
            />
          ) : null}
          {factsPack || censorHours !== 24 ? (
            <label className="ov-window">
              Окно отклика
              <select
                aria-label="Окно ожидания ответа (часов)"
                value={censorHours}
                onChange={(e) =>
                  setCensorHoursState({
                    scopeKey: currentScopeKey,
                    hours: Number(e.target.value),
                  })
                }
              >
                <option value={6}>6 ч</option>
                <option value={12}>12 ч</option>
                <option value={24}>24 ч</option>
                <option value={72}>72 ч</option>
                <option value={168}>168 ч</option>
              </select>
            </label>
          ) : null}
          {packPending ? <SkeletonSplitControls /> : null}
          {splitDate || censorHours !== 24 ? (
            <button
              type="button"
              className="ov-link"
              onClick={() => {
                setSplitDraft(null)
                setSplitDateState({ corpusId, date: '' })
                setCensorHoursState({ scopeKey: currentScopeKey, hours: 24 })
              }}
            >
              Авто-середина
            </button>
          ) : null}
          {activeLocal && !comparisonPending ? (
            <span className="ov-note" data-local-columnar="true" role="status">
              Локальный расчёт ({activeLocal.elapsed_ms.toFixed(1)} мс)
            </span>
          ) : null}
          {comparisonPending || portraitQuery.isPlaceholderData ? (
            <span className="ov-note" role="status" aria-live="polite">
              {localSlicePending ? 'Пересчитываем…' : 'Обновляем…'}
            </span>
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
          <article
            className="hx-fig hx-hero"
            aria-label="Сравнение периодов и состав группы"
            aria-busy={comparisonPending || undefined}
          >
            {(() => {
              const totals =
                comparisonPending || comparisonErrorStale ? null : (allResult?.totals ?? null)
              const activity = data.reply_activity?.days.length ? data.reply_activity : null
              const heroTitle = comparisonPending
                ? 'Пересчитываем сравнение периодов…'
                : comparisonErrorStale
                  ? 'Не удалось обновить сравнение для выбранных параметров'
                  : replyShiftTitle(totals, bounds)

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
                  <header className="ov-hero-head">
                    <h2>{heroTitle}</h2>
                    {onOpenTimeline ? (
                      <button type="button" className="vw-btn sm" onClick={onOpenTimeline}>
                        Открыть ленту
                      </button>
                    ) : null}
                    <p>
                      {activity
                        ? 'Вверх — реплики с ответом, вниз под линию — без ответа. Пустое место — дни, за которые в архиве нет сообщений.'
                        : 'Сравнение до и после границы периодов с разделением вклада состава и пропусков.'}
                    </p>
                  </header>

                  {activity ? (
                    <SessionReplyRibbon
                      key={`${data.corpus_id}:${data.snapshot_id}`}
                      activity={activity}
                      messages={messagesSnapshotId === data.snapshot_id ? messages : undefined}
                      splitAtIso={
                        comparisonPending || comparisonErrorStale
                          ? (splitAtIso ?? pc.split_at)
                          : pc.split_at
                      }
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

                  {comparisonPending ? (
                    <div className="search-banner info" role="status">
                      {localSlicePending
                        ? 'Пересчитываем сравнение периодов для выбранной границы…'
                        : 'Обновляем сравнение периодов с сервера…'}
                    </div>
                  ) : comparisonErrorStale ? (
                    <div className="search-banner error" role="alert">
                      Сравнение для выбранных параметров недоступно из-за ошибки запроса.
                    </div>
                  ) : !pc.available ? (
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
                            {kit?.status === 'available' ? ppRu(kit.within_context_change_pp) : '—'}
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
                            {kit?.status === 'available' ? ppRu(kit.composition_change_pp) : '—'}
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
                            {bounds?.decisive_unresolved_count === 1
                              ? 'А если единственный неизвестный ответ сложится хуже всего?'
                              : `А если неизвестные ответы, их ${bounds?.decisive_unresolved_count ?? 0}, сложатся хуже всего?`}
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
                              ? `от ${ppRu(bounds.diff_lower_pp, false)} до ${ppRu(bounds.diff_upper_pp)}`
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
                          {ppRu(kit.total_common_change_pp)}, а внутри сопоставимых страт{' '}
                          {ppRu(kit.within_context_change_pp)}.
                        </div>
                      ) : null}
                    </div>
                  )}
                  <details className="hx-dis">
                    <summary>Как посчитали</summary>
                    <div className="hx-dis-body">
                      {comparisonPending ? (
                        <span>Пересчитываем показатели периода и окна отклика…</span>
                      ) : comparisonErrorStale ? (
                        <span>
                          Подробности сравнения скрыты, пока не удастся загрузить выбранные
                          параметры.
                        </span>
                      ) : pc.available ? (
                        <>
                          <span>
                            Считаем долю реплик, на которые ответили: короткие реплики сравниваются
                            с короткими, длинные с длинными (разложение Китагавы на общей базе).
                          </span>
                          <span>
                            Общий сдвиг {ppRu(allResult?.total_change_pp)}: до{' '}
                            {pctFixedRu(allResult?.pooled_before_pp)}, после{' '}
                            {pctFixedRu(allResult?.pooled_after_pp)}. У тех, кто писал в обоих
                            периодах ({pc.continuing_participants_count}):{' '}
                            {pc.continuing_participants?.available
                              ? ppRu(contResult?.total_change_pp)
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
                        архиве: {fmtInt(coverage.missing_reply_targets_count)}.
                        {!comparisonPending && !comparisonErrorStale ? (
                          <>
                            {' '}
                            Сообщений за последние {coverage.censor_window_hours} ч, ответ на
                            которые мог не успеть попасть в архив:{' '}
                            {fmtInt(coverage.right_censored_messages_count)}.
                          </>
                        ) : null}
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
            <LensRow
              label="Линзы портрета группы"
              lens={lens}
              counts={
                ready
                  ? Object.fromEntries(ALL_LENSES.map((item) => [item, lensCount(item)]))
                  : undefined
              }
              onChange={onLensChange}
            />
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

      {lens || !ready ? renderFindings?.('section', data?.live_claims, portraitQuery.isPending) : null}

      {ready && data ? (
        <PortraitPeopleRows
          data={data}
          lens={lens}
          onOpenAnchor={openAnchor}
          onNavigatePlacement={onNavigatePlacement}
          onPinEvidence={onPinEvidence}
          findings={lens ? null : renderFindings?.('row', data.live_claims, false)}
        />
      ) : null}
    </section>
  )
}
