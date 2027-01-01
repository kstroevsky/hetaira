import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownRight, ArrowRight, ArrowUpRight, HelpCircle, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { buildObservatory, fetchObservatory, fetchRecalculationStatus } from '../api/client'
import { IMMUTABLE_SNAPSHOT_QUERY, LIVE_COORDINATION_QUERY } from '../api/queryOptions'
import type { ObservatoryOverview } from '../api/types'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { LazyHowWeSpeak } from '../lazyViews'
import type { SourceDeepLink } from '../sourceLinkState'
import { AnalysisPreflight } from './AnalysisPreflight'
import type { GuideChapterId } from './guide/HowToReadView'
import { MetricTip } from './MetricTip'
import { ParticipantIdentityPopover } from './ParticipantIdentityPopover'
import { SemanticThemeExplorer } from './SemanticThemeExplorer'
import { CollapsibleFold, MarkLegend } from './ui/EpistemicMarks'
import { ConversationHealthStrip } from './ui/InfographicCharts'
import { MonthBars } from './ui/MonthBars'
import { monthName } from './ui/monthName'
import { pluralRu } from './ui/pluralRu'
import { SkeletonBox, SkeletonLines } from './ui/Skeleton'
import { Tabs } from './ui/Tabs'
import { LazyViewBoundary } from './ui/LazyViewBoundary'

type OverviewPage = 'community' | 'how-we-speak'

type ObservatoryOverviewProps = {
  corpusId: string
  /** Snapshot shown on the page; a result computed for another snapshot says so. */
  snapshotId?: string
  onOpenEvidence: (messageId: string) => void
  onOpenGuide?: (chapter: GuideChapterId) => void
  /** Controlled sub-page; used by «Эксперименты» to open «Как мы говорим». */
  page?: OverviewPage
  onPageChange?: (page: OverviewPage) => void
  howWeSpeakRequest?: number
  onOpenSourceAnchor?: (link: SourceDeepLink) => void
}

const number = new Intl.NumberFormat('ru-RU')
const percent = new Intl.NumberFormat('ru-RU', { style: 'percent', maximumFractionDigits: 1 })
const decimal = (value: number, digits: number) =>
  value.toLocaleString('ru-RU', { maximumFractionDigits: digits })
const count = (n: number, one: string, few: string, many: string) =>
  `${number.format(n)} ${pluralRu(n, one, few, many)}`
const missingDimensionTranslations: Record<string, string> = {
  semantic_responsivity: 'семантическая отзывчивость',
  grounding: 'общее понимание',
  repair: 'исправление непонимания',
  constructiveness: 'конструктивность',
  goal_progress: 'прогресс к цели разговора',
}

function numeric(value: unknown): number {
  return typeof value === 'number' ? value : 0
}

const themeSeparation = {
  high: 'хорошо различаются',
  moderate: 'различаются умеренно',
  low: 'почти сливаются',
  unavailable: 'различимость не оценена',
}

function Fact({ value, label, note, tip }: { value: string; label: string; note: string; tip: string }) {
  return (
    <div>
      <dt>
        {label}
        <MetricTip title={label}>{tip}</MetricTip>
      </dt>
      <dd>{value}</dd>
      <dd className="note">{note}</dd>
    </div>
  )
}

function MeasureSection({ side, children }: { side?: ReactNode; children: ReactNode }) {
  return (
    <section className="ov-sec" aria-label="Многомерный обзор корпуса">
      <div className="ov-sec-head">
        <h2>Измерения</h2>
        {side}
      </div>
      {children}
    </section>
  )
}

export function ObservatoryOverview({
  corpusId,
  snapshotId,
  onOpenEvidence,
  onOpenGuide,
  page,
  onPageChange,
  howWeSpeakRequest = 0,
  onOpenSourceAnchor,
}: ObservatoryOverviewProps) {
  const queryClient = useQueryClient()
  const [innerPage, setInnerPage] = useState<OverviewPage>('community')
  const lastHandledHowWeSpeakRequest = useRef(0)
  const activePage = page ?? innerPage
  const setActivePage = (next: OverviewPage) => {
    onPageChange?.(next)
    if (page === undefined) setInnerPage(next)
  }
  useEffect(() => {
    if (page === undefined) setInnerPage('community')
  }, [corpusId, page])
  useEffect(() => {
    if (howWeSpeakRequest === 0) {
      lastHandledHowWeSpeakRequest.current = 0
      return
    }
    if (howWeSpeakRequest > lastHandledHowWeSpeakRequest.current) {
      lastHandledHowWeSpeakRequest.current = howWeSpeakRequest
      onPageChange?.('how-we-speak')
      setInnerPage('how-we-speak')
    }
  }, [howWeSpeakRequest, onPageChange])
  const overviewQuery = useQuery({
    queryKey: ['observatory', corpusId],
    queryFn: ({ signal }) => fetchObservatory(corpusId, signal),
    retry: false,
    ...IMMUTABLE_SNAPSHOT_QUERY,
  })
  const preflightQuery = useAnalysisPreflight({
    corpusId,
    runType: 'observatory-overview',
    enabled: !overviewQuery.isPending && (!overviewQuery.data || !overviewQuery.data.dimensions),
  })
  const statusQuery = useQuery({
    queryKey: ['recalculation-status', corpusId, snapshotId || 'latest'],
    queryFn: ({ signal }) => fetchRecalculationStatus(corpusId, snapshotId || undefined, signal),
    ...LIVE_COORDINATION_QUERY,
  })
  const buildMutation = useMutation({
    mutationFn: (targetCorpusId: string) => buildObservatory(targetCorpusId),
    onSuccess: (overview, targetCorpusId) => {
      queryClient.setQueryData(['observatory', targetCorpusId], overview)
      void queryClient.invalidateQueries({ queryKey: ['recalculation-status', targetCorpusId] })
    },
  })
  const overview = overviewQuery.data
  const toneSnapshotId = snapshotId || overview?.snapshot.id || ''
  const pageTabs = (
    <Tabs
      label="Разделы обзора"
      value={activePage}
      tabs={[
        { id: 'community', label: 'Обзор сообщества' },
        { id: 'how-we-speak', label: 'Как мы говорим' },
      ]}
      onChange={setActivePage}
    />
  )
  if (activePage === 'how-we-speak') {
    return (
      <div className="ov-sec">
        {pageTabs}
        <p>
          <button type="button" className="ov-link" onClick={() => setActivePage('community')}>
            ← Обзор сообщества
          </button>
        </p>
        {toneSnapshotId ? (
          <LazyViewBoundary resetKey={`${corpusId}:${toneSnapshotId}:how-we-speak`}>
            <LazyHowWeSpeak
              corpusId={corpusId}
              snapshotId={toneSnapshotId}
              onOpenSourceAnchor={onOpenSourceAnchor}
            />
          </LazyViewBoundary>
        ) : (
          <p>Нужен снимок корпуса, чтобы открыть страницу «Как мы говорим».</p>
        )}
      </div>
    )
  }
  if (overviewQuery.isLoading) {
    return (
      <>
        {pageTabs}
        <MeasureSection>
          <SkeletonBox label="Загружаем измерения…">
            <SkeletonLines rows={6} />
          </SkeletonBox>
        </MeasureSection>
      </>
    )
  }
  if (!overview || !overview.dimensions) {
    const blockedByPreflight = preflightQuery.data ? !preflightQuery.data.allowed : false
    return (
      <>
        {pageTabs}
        <MeasureSection>
          <div className="hx-fig hx-dashed">
            <h3>Измерения ещё не рассчитаны</h3>
            <p>
              Расчёт покажет активность по месяцам, распределение объёма, темы, сообщества и роли.
              Всё считается на компьютере, где запущена Hetaira.
            </p>
            <AnalysisPreflight corpusId={corpusId} runType="observatory-overview" />
            <button
              type="button"
              className="primary-btn"
              onClick={() => buildMutation.mutate(corpusId)}
              disabled={buildMutation.isPending || blockedByPreflight}
            >
              <RefreshCw aria-hidden="true" size={16} />{' '}
              {buildMutation.isPending ? 'Рассчитываем…' : 'Рассчитать измерения'}
            </button>
            {buildMutation.error ? (
              <strong className="annotation-error" role="alert">{String(buildMutation.error)}</strong>
            ) : null}
          </div>
        </MeasureSection>
      </>
    )
  }
  const stale = (statusQuery.data?.stale_run_types ?? []).includes('observatory-overview')
  const otherSnapshot = Boolean(snapshotId) && overview.snapshot.id !== snapshotId
  return (
    <>
      {pageTabs}
      <MeasureSection
        side={
          <>
            {onOpenGuide ? (
              <button type="button" className="ov-link" onClick={() => onOpenGuide('signs')}>
                <HelpCircle aria-hidden="true" size={15} />
                Словарь с рисунками
              </button>
            ) : null}
            {stale ? <span className="hx-chip warn">Расчёт старше правки авторства</span> : null}
          </>
        }
      >
        {otherSnapshot ? (
          <p className="search-banner warning" role="status">
            Эти числа рассчитаны для снимка {overview.snapshot.id.slice(0, 8)}, а открыт снимок{' '}
            {snapshotId?.slice(0, 8)}: они описывают другой набор сообщений.
          </p>
        ) : null}
        <OverviewContent
          key={`${corpusId}:${snapshotId ?? 'latest'}`}
          overview={overview}
          onOpenEvidence={onOpenEvidence}
        />
      </MeasureSection>
    </>
  )
}

const correctionNames: Record<string, string> = { none: 'не применялась' }

function discoveryNote(
  family: { test_universe: unknown[]; correction: { method: string } },
  status: string | undefined,
): string {
  const method = family.correction.method
  const inference = status === 'unavailable' || !status ? 'недоступен' : status
  return `только описание, гипотез проверено: ${family.test_universe.length}, поправка: ${correctionNames[method] ?? method}, статистический вывод: ${inference}`
}

function OverviewContent({
  overview,
  onOpenEvidence,
}: {
  overview: ObservatoryOverview
  onOpenEvidence: (messageId: string) => void
}) {
  const { dimensions } = overview
  const { temporal, participation, network, lexical_evolution: lexical } = dimensions
  const themes = dimensions.semantic_themes
  const reply = dimensions.reply_structure
  const source = dimensions.source
  const health = dimensions.health_primitives
  const unresolvedSenders = numeric(source.unresolved_sender_messages)
  const missingReplyTargets = numeric(reply.missing_reply_targets)
  const missingnessBounds =
    reply.missingness_bounds && typeof reply.missingness_bounds === 'object'
      ? (reply.missingness_bounds as Record<string, unknown>)
      : null
  const range = (low: unknown, high: unknown) =>
    `${percent.format(numeric(low))}–${percent.format(numeric(high))}`
  const bounded = missingnessBounds !== null && missingReplyTargets > 0
  const replyBoundsNote = bounded
    ? `, границы доли: ${range(missingnessBounds.resolved_reply_rate_lower, missingnessBounds.resolved_reply_rate_upper)}`
    : ''
  const reciprocity =
    percent.format(numeric(health.dyadic_reciprocity)) +
    (bounded
      ? ` (${range(missingnessBounds.dyadic_reciprocity_lower, missingnessBounds.dyadic_reciprocity_upper)})`
      : '')
  const top = participation.top_participants
  const topShare = Math.max(...top.map((item) => item.share), 0)
  // When every participant is listed, whatever is left over has no established author.
  const unknownAuthor =
    numeric(source.service_events) === 0 && top.length >= numeric(source.participants)
      ? Math.max(
          overview.snapshot.message_count - top.reduce((sum, item) => sum + item.messages, 0),
          unresolvedSenders,
        )
      : unresolvedSenders
  const topMessages = Math.max(...top.map((item) => item.messages), unknownAuthor, 1)
  const communities = network.interaction_communities
  const brokers = [...network.top_nodes]
    .filter((node) => node.betweenness > 0)
    .sort((a, b) => b.betweenness - a.betweenness)
    .slice(0, 3)
    .map((node) => node.participant)
  const missing = Array.isArray(health.missing_dimensions)
    ? health.missing_dimensions.map(
        (item) => missingDimensionTranslations[String(item)] ?? String(item),
      )
    : Object.values(missingDimensionTranslations)
  const measured = 4
  const busiest = temporal.busiest_month
  const themeCount = themes?.themes.length ?? 0

  return (
    <div className="ov-rows">
      <CollapsibleFold
        title="Активность"
        lazy
        takeaway={
          busiest
            ? `самый активный месяц — ${monthName(busiest.month)}, ${count(busiest.messages, 'сообщение', 'сообщения', 'сообщений')}`
            : 'сообщений с датой нет'
        }
      >
        <MonthBars
          data={temporal.monthly_activity.map(({ month, messages }) => ({ month, value: messages }))}
          label="Сообщения по месяцам"
          format={(value) => number.format(value)}
          silentNote="Штриховка — месяцы, за которые в архиве нет сообщений."
        />
        {temporal.change_points.length ? (
          <div className="ov-changes">
            <h3>
              Необычные скачки
              <MetricTip title="Необычные скачки">
                Месяц отмечен, когда число сообщений изменилось гораздо сильнее, чем обычно меняется
                между соседними месяцами. Причину скачка расчёт не называет.
              </MetricTip>
            </h3>
            <ul>
              {temporal.change_points.slice(0, 4).map((point) => (
                <li key={point.month}>
                  {point.direction === 'increase' ? (
                    <ArrowUpRight aria-label="рост" size={16} />
                  ) : (
                    <ArrowDownRight aria-label="спад" size={16} />
                  )}
                  {monthName(point.month)}: {number.format(point.previous_messages)} →{' '}
                  {number.format(point.messages)}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <p className="ov-note">
          Крайние месяцы могут быть неполными, состав участников менялся. Это описание без
          статистического вывода.
        </p>
      </CollapsibleFold>

      <CollapsibleFold
        title="Объём"
        lazy
        takeaway={
          top.length
            ? `${participation.gini <= 0.2 ? 'распределён почти поровну' : 'распределён неравномерно'}, самая большая доля — ${percent.format(topShare)}`
            : 'нет сообщений от установленных авторов'
        }
      >
        <p className="ov-note">
          Коэффициент Джини {decimal(participation.gini, 2)}
          <MetricTip title="Коэффициент Джини">
            0 — все написали поровну, ближе к 1 — почти всё написали немногие.
          </MetricTip>
        </p>
        <div className="ov-volume">
          {top.slice(0, 10).map((participant) => (
            <div key={participant.participant_id}>
              <ParticipantIdentityPopover
                participantId={participant.participant_id}
                name={participant.participant}
                onOpenEvidence={onOpenEvidence}
              />
              <i aria-hidden="true">
                <b style={{ width: `${(participant.messages / topMessages) * 100}%` }} />
              </i>
              <span title={percent.format(participant.share)}>
                {number.format(participant.messages)}
              </span>
            </div>
          ))}
          {unknownAuthor > 0 ? (
            <div>
              <span className="unknown">Автор неизвестен</span>
              <i aria-hidden="true">
                <b
                  className="hatched"
                  style={{ width: `${(unknownAuthor / topMessages) * 100}%` }}
                />
              </i>
              <span>{number.format(unknownAuthor)}</span>
            </div>
          ) : null}
        </div>
        <p className="ov-note">{participation.interpretation_guardrail}</p>
      </CollapsibleFold>

      <CollapsibleFold
        title="Темы"
        lazy
        takeaway={
          themeCount
            ? `${count(themeCount, 'группа слов', 'группы слов', 'групп слов')}, ${themeSeparation[themes!.separation_quality]}`
            : 'темы не рассчитаны'
        }
      >
        <SemanticThemeExplorer
          corpusId={overview.corpus.id}
          analysis={themes}
          onOpenEvidence={onOpenEvidence}
        />
        {lexical.themes.length ? (
          <div className="ov-lexical">
            <h3>
              Слова, которые встречаются вместе
              <MetricTip title="Слова, которые встречаются вместе">
                Слова объединены по совместному появлению в сообщениях. Это подсказки для поиска, а
                не темы и не убеждения группы.
              </MetricTip>
            </h3>
            <ul>
              {lexical.themes.slice(0, 8).map((theme) => (
                <li key={theme.theme_id}>
                  {theme.terms.join(', ')}
                  <span>{count(theme.document_frequency, 'употребление', 'употребления', 'употреблений')}</span>
                </li>
              ))}
            </ul>
            <p className="ov-note">{lexical.guardrail}</p>
          </div>
        ) : null}
      </CollapsibleFold>

      <CollapsibleFold
        title="Сообщества"
        lazy
        takeaway={`${count(communities.length, 'сообщество', 'сообщества', 'сообществ')}${brokers.length ? `, чаще других между собеседниками ${brokers.join(', ')}` : ''}`}
      >
        <div className="ov-two-col">
          <div>
            <h3>
              Кто с кем чаще переписывается
              <MetricTip title="Сообщества взаимодействия">
                Граф строится только из явных ответов. Сообщества объединяют тех, кто часто отвечает
                друг другу; это не означает согласия, коалиции или дружбы.
              </MetricTip>
            </h3>
            <ul className="ov-communities">
              {communities.slice(0, 6).map((community, index) => (
                <li key={community.community_id}>
                  <b>Сообщество {index + 1}</b> {community.members.slice(0, 5).join(', ')}
                  {community.size > Math.min(community.members.length, 5)
                    ? ` и ещё ${number.format(community.size - Math.min(community.members.length, 5))}`
                    : ''}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3>Кто в центре переписки</h3>
            <table className="ov-table">
              <thead>
                <tr>
                  <th scope="col">Участник</th>
                  <th scope="col" className="num">
                    Центральность
                    <MetricTip title="Центральность (PageRank)">
                      Выше у тех, кому отвечают другие заметные участники. Не измеряет правоту,
                      авторитет или влияние.
                    </MetricTip>
                  </th>
                  <th scope="col" className="num">
                    Между людьми
                    <MetricTip title="Между людьми (посредничество)">
                      Сколько кратчайших цепочек ответов проходит через участника. Не доказывает, что
                      через него передавались знания.
                    </MetricTip>
                  </th>
                  <th scope="col" className="num">Ответы</th>
                </tr>
              </thead>
              <tbody>
                {network.top_nodes.slice(0, 7).map((node) => (
                  <tr key={node.participant_id}>
                    <td>
                      <ParticipantIdentityPopover
                        participantId={node.participant_id}
                        name={node.participant}
                        onOpenEvidence={onOpenEvidence}
                      />
                    </td>
                    <td className="num">{node.pagerank.toFixed(3).replace('.', ',')}</td>
                    <td className="num">{decimal(node.betweenness, 1)}</td>
                    <td className="num">{number.format(node.replies_sent)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="ov-note">{network.interpretation_guardrail}</p>
          </div>
        </div>
      </CollapsibleFold>

      <CollapsibleFold
        title="Здоровье разговора"
        lazy
        takeaway={`измерено ${measured} признака из ${measured + missing.length}`}
      >
        <p className="ov-note">
          Признаки не складываются в общий балл: что считать здоровым, зависит от цели разговора.
        </p>
        <ConversationHealthStrip
          measured={[
            { label: 'Баланс участия', value: percent.format(numeric(health.participation_balance)) },
            { label: 'Цели ответов найдены', value: percent.format(numeric(health.reply_target_resolution)) },
            { label: 'Взаимность пар', value: reciprocity },
            { label: 'Медиана ответа', value: `${Math.round(numeric(health.median_response_minutes))} мин` },
          ]}
          unmeasured={missing}
        />
        <MarkLegend
          items={[
            { kind: 'solid', label: 'Измерено по структуре архива' },
            { kind: 'hatched', label: 'Пока не измеряется' },
          ]}
        />
      </CollapsibleFold>

      {overview.findings.length ? (
        <CollapsibleFold
          title="Наблюдения без интерпретации"
          lazy
          takeaway={`${count(overview.findings.length, 'факт', 'факта', 'фактов')} со ссылками на источник`}
        >
          <ul className="ov-findings">
            {overview.findings.map((finding) => {
              const evidence = finding.supporting_evidence[0]?.object_id
              return (
                <li key={finding.id}>
                  <h3>{finding.claim}</h3>
                  {finding.alternative_explanations[0] ? (
                    <p>{finding.alternative_explanations[0]}</p>
                  ) : null}
                  {evidence ? (
                    <button type="button" className="ov-link" onClick={() => onOpenEvidence(evidence)}>
                      Открыть доказательство
                      <ArrowRight aria-hidden="true" size={15} />
                    </button>
                  ) : null}
                </li>
              )
            })}
          </ul>
          <p className="ov-note">Описания, а не причины.</p>
        </CollapsibleFold>
      ) : null}

      <CollapsibleFold title="Технические сведения" lazy takeaway="версия расчёта и отпечатки">
        <dl className="ov-facts" aria-label="Ключевые показатели">
          <Fact
            value={number.format(overview.snapshot.message_count)}
            label="Сообщения"
            note={`${count(numeric(source.sessions_8h), 'сессия', 'сессии', 'сессий')}, граница — пауза 8 ч`}
            tip="Число сообщений и системных событий в выбранной неизменяемой ревизии корпуса. Сессия начинается после паузы более восьми часов."
          />
          <Fact
            value={number.format(numeric(source.participants))}
            label="Участники"
            note={`баланс участия ${percent.format(participation.normalized_entropy)}${unresolvedSenders ? `, без автора: ${number.format(unresolvedSenders)}` : ''}`}
            tip={`Количество подтверждённых отправителей по ID или логину источника. Баланс 100 % означает равный объём сообщений, а не равное влияние.${unresolvedSenders ? ` Ещё ${number.format(unresolvedSenders)} сообщений не имеют стабильного ID в экспорте: имя видно в ленте, но они не объединяются в вымышленного участника.` : ''}`}
          />
          <Fact
            value={number.format(numeric(reply.resolved_reply_relations))}
            label="Ответы с найденной целью"
            note={`${percent.format(numeric(reply.target_resolution_rate))} всех явных ответов${replyBoundsNote}`}
            tip={`Явные ответы, для которых исходное сообщение есть в экспорте. Отсутствующие цели (${number.format(missingReplyTargets)}) не угадываются, а расширяют границы.`}
          />
          <Fact
            value={number.format(network.directed_dyads)}
            label="Направленные пары"
            note={count(communities.length, 'сообщество взаимодействия', 'сообщества взаимодействия', 'сообществ взаимодействия')}
            tip="Число пар «кто кому отвечал»: А→Б и Б→А считаются отдельно. Это строение обмена, а не союзы позиций."
          />
          <Fact
            value={`${Math.round(numeric(reply.median_response_minutes))} мин`}
            label="Медиана ответа"
            note={`90 % не дольше ${number.format(Math.round(numeric(reply.p90_response_minutes)))} мин`}
            tip="Половина явных ответов пришла быстрее этого времени. Отрицательные промежутки и промежутки больше 30 дней исключены."
          />
        </dl>
        <dl className="ov-dl">
          <dt>Измеритель</dt>
          <dd><code>{overview.analysis_version}</code></dd>
          <dt>Снимок</dt>
          <dd><code>{overview.snapshot.id.slice(0, 8)}</code></dd>
          <dt>Артефакт</dt>
          <dd><code>{overview.artifact_id.slice(0, 8)}</code></dd>
          <dt>SHA-256</dt>
          <dd><code>{overview.content_hash.slice(0, 16)}…</code></dd>
          <dt>Манифест</dt>
          <dd><code>{overview.snapshot.manifest_hash.slice(0, 16)}…</code></dd>
          <dt>Рассчитан</dt>
          <dd>{new Date(overview.generated_at).toLocaleString('ru-RU')}</dd>
          <dt>Приватность</dt>
          <dd><code>{overview.corpus.privacy_policy}</code></dd>
          <dt>Поиск скачков</dt>
          <dd><code>{temporal.change_method}</code></dd>
          {temporal.hypothesis_family ? (
            <>
              <dt>Скачки активности</dt>
              <dd>
                {discoveryNote(temporal.hypothesis_family, temporal.inference_status)}
                {temporal.inference_reason ? <> (<code>{temporal.inference_reason}</code>)</> : null}
              </dd>
            </>
          ) : null}
          {themes?.term_hypothesis_family ? (
            <>
              <dt>Слова тем</dt>
              <dd>{discoveryNote(themes.term_hypothesis_family, themes.term_inference_status)}</dd>
            </>
          ) : null}
          {themes?.change_hypothesis_family ? (
            <>
              <dt>Смены тем</dt>
              <dd>{discoveryNote(themes.change_hypothesis_family, themes.change_inference_status)}</dd>
            </>
          ) : null}
        </dl>
      </CollapsibleFold>
    </div>
  )
}
