import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { buildInteractionDynamics, fetchInteractionDynamics } from '../api/client'
import type { ValidityReport } from '../api/types'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { useParticipantNames } from '../hooks/useParticipantNames'
import { AnalysisPreflight } from './AnalysisPreflight'
import { DotCiForestChart, KaplanMeierCurveChart, type DotCiRow } from './charts/D3ScientificCharts'
import { WaitDots } from './charts/WaitDots'
import { MethodTip } from './MethodTip'
import { countRu, latencyRu, shareRu } from './ui/formatRu'
import {
  Fold,
  MethodEmpty,
  MethodError,
  MethodFigure,
  MethodLoading,
  MethodPage,
  MethodSection,
  MethodTable,
  MethodTrust,
  MoreButton,
  NotAvailable,
  RunButton,
} from './ui/MethodFrame'
import { numRu, reasonRu, signedRu } from './ui/methodLabels'
import { useMore } from './ui/useMore'
import { mostRepliesSpan } from './ui/waitSpan'

const LABEL = 'Динамика взаимодействия'
/** Similarity runs from 0 to 1, so a shift under this is called small. */
const SMALL_SHIFT = 0.05

const POPULATIONS: Record<string, string> = {
  all_messages: 'Все',
  questions: 'Вопросы',
  proposals: 'Предложения',
  directly_addressed: 'Прямо адресованные',
}
const CHOICE: Record<string, string> = {
  dyad_recency_24h: 'Недавно общались, до 24 ч',
  repetition: 'Уже отвечали ему раньше',
  receiver_popularity: 'Ему часто отвечают',
  reciprocity: 'Он только что ответил',
}
const SPECIFICATIONS: Record<string, string> = {
  explicit_native_only: 'Только явные ответы',
  alternative_ranking_threshold: 'Другой порог для догадок об адресате',
  reviewed_edges: 'Только связи, проверенные человеком',
  disputed_endpoint_sensitivity: 'Оспоренные связи',
}

/** The page has one trust line for several measurements, so it states the weakest of them. */
function weakestReport(reports: Array<ValidityReport | undefined>): ValidityReport | undefined {
  if (!reports.length || reports.some((report) => !report)) return undefined
  const rank = { unassessed: 0, provisional: 1, validated: 2 }
  const known = reports as ValidityReport[]
  const weakest = known.reduce((a, b) =>
    rank[b.scientific_validity] < rank[a.scientific_validity] ? b : a,
  )
  return {
    ...weakest,
    source_review_status: known.every((report) => report.source_review_status === 'reviewed')
      ? 'reviewed'
      : 'unassessed',
  }
}

export function InteractionDynamicsWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['interaction-dynamics', corpusId],
    queryFn: () => fetchInteractionDynamics(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'interaction-dynamics' })
  const blocked = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildInteractionDynamics(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['interaction-dynamics', corpusId] }),
  })
  const nameOf = useParticipantNames(corpusId, query.data?.run.snapshot_id)

  const measurements = query.data?.measurements
  const coordinationV3 = measurements?.['directional-coordination@0.3.0']
  const coordination =
    coordinationV3 ??
    measurements?.['directional-coordination@0.2.0'] ??
    measurements?.['directional-coordination@0.1.0']
  const pairs: DotCiRow[] = [...(coordination?.estimate ?? [])]
    .sort((a, b) => b.accommodation_delta - a.accommodation_delta)
    .map((item) => ({
      id: `${item.initiator_id}:${item.responder_id}`,
      label: `${nameOf(item.responder_id)} отвечает: ${nameOf(item.initiator_id)}`,
      value: item.accommodation_delta,
      low: item.lower,
      high: item.upper,
      valueText: signedRu(item.accommodation_delta, 3),
      tone: 'accent',
      detail: `${countRu(item.events, 'ответ', 'ответа', 'ответов')}${
        'matched_adjusted_delta' in item && typeof item.matched_adjusted_delta === 'number'
          ? `, с контролем ${signedRu(item.matched_adjusted_delta, 3)}`
          : ''
      }`,
    }))
  const hasInterval = (row: DotCiRow) => typeof row.low === 'number' && typeof row.high === 'number'
  const measured = useMore(pairs.filter(hasInterval), 15)
  const pointOnly = useMore(
    pairs.filter((row) => !hasInterval(row)),
    20,
  )

  if (query.error && !query.data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Динамику ещё не считали"
        text="Покажет, как быстро приходят первые ответы, подстраивается ли язык отвечающего и кому отвечают чаще."
        kind="dynamics"
        caption="Так выглядит кривая ожидания ответа. Бледная полоса — неопределённость."
        action={
          <RunButton primary pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
            Рассчитать динамику
          </RunButton>
        }
      >
        <MethodError error={build.error} />
        <AnalysisPreflight corpusId={corpusId} runType="interaction-dynamics" />
      </MethodEmpty>
    )
  if (!query.data || !measurements)
    return <MethodLoading label={LABEL}>Загружаем динамику…</MethodLoading>
  const { data } = query

  const survivalV6 = measurements['response-survival@0.6.0']
  const withMedianReason = survivalV6 ?? measurements['response-survival@0.5.0']
  const withPopulations = withMedianReason ?? measurements['response-survival@0.4.0']
  const survival =
    withPopulations ??
    measurements['response-survival@0.3.0'] ??
    measurements['response-survival@0.2.0'] ??
    measurements['response-survival@0.1.0']
  const relationalV3 = measurements['relational-event-choice@0.3.0']
  const relational =
    relationalV3 ??
    measurements['relational-event-choice@0.2.0'] ??
    measurements['relational-event-choice@0.1.0']
  if (!coordination || !survival || !relational)
    return (
      <MethodLoading label={LABEL}>
        Эта версия расчёта не поддерживается. Рассчитайте динамику заново.
      </MethodLoading>
    )

  /* Waiting for the first reply */
  const curve = survival.estimate.survival_curve
  const answered = curve.filter((point) => point.replies > 0)
  const span = mostRepliesSpan(answered)
  const unanswered = Math.max(0, survival.denominator - survival.numerator)
  const lastReply = answered.length ? answered[answered.length - 1].minutes : 0
  const median = survival.estimate.median_minutes
  const clustered = survivalV6?.sensitivity.clustered_episode_or_conversation_bootstrap
  const populations = Object.entries(POPULATIONS).flatMap(([key, name]) => {
    const item = withPopulations?.populations[key]
    return item ? [{ key, name, item }] : []
  })

  /* Language shift */
  const largestShift = Math.max(0, ...pairs.map((row) => Math.abs(row.value)))
  const bound =
    Math.ceil(
      Math.max(0.01, ...pairs.flatMap((row) => [row.value, row.low ?? 0, row.high ?? 0].map(Math.abs))) *
        100,
    ) / 100
  const shiftAxis = {
    minValue: -bound,
    maxValue: bound,
    axisTicks: [
      { value: -bound, label: `−${numRu(bound)}` },
      { value: 0, label: 'без изменений', short: '0' },
      { value: bound, label: `+${numRu(bound)}` },
    ],
  }
  const matching = coordinationV3?.matching

  /* Whom people answer next */
  const odds = Object.entries(relational.estimate.relative_choice_odds ?? {})
    .filter(([, value]) => value > 0)
    .sort(([, a], [, b]) => b - a)
  const oddsBound = Math.max(1.6, ...odds.map(([, value]) => Math.abs(Math.log2(value)) * 1.1))
  const sensitivity = relationalV3?.measurement_sensitivity
  const eligibility = relationalV3?.fit_eligibility
  const reviewedMissing = sensitivity?.results.some(
    (item) => item.specification_id === 'reviewed_edges' && item.status !== 'available',
  )
  const version = (keys: string[]) => keys.find((key) => key in measurements)
  const shownKeys = [
    version(['directional-coordination@0.3.0', 'directional-coordination@0.2.0', 'directional-coordination@0.1.0']),
    version(['response-survival@0.6.0', 'response-survival@0.5.0', 'response-survival@0.4.0', 'response-survival@0.3.0', 'response-survival@0.2.0', 'response-survival@0.1.0']),
    version(['relational-event-choice@0.3.0', 'relational-event-choice@0.2.0', 'relational-event-choice@0.1.0']),
  ].filter((key) => key !== undefined)

  return (
    <MethodPage
      label={LABEL}
      title="Динамика взаимодействия"
      lead="Как быстро отвечают, кому и подстраивается ли язык. Связи описательные, причин они не показывают."
      action={
        <RunButton pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
          Пересчитать
        </RunButton>
      }
    >
      <MethodError error={build.error} />
      <MethodFigure
        title={
          <>
            {span
              ? `Почти все ответы приходят за ${span.text}: ${span.count} из ${span.total}`
              : 'Ни на одну реплику явно не ответили'}{' '}
            <MethodTip tip="survival" />
          </>
        }
        sub={`Место кружка — сколько ждали первого ответа. Всего ${countRu(survival.denominator, 'реплика', 'реплики', 'реплик')}, на которые мог прийти ответ.`}
        cap="Пустой кружок — ответа не было до конца архива. Это не отказ отвечать: считаются только ответы, отмеченные в самом чате."
      >
        <div className="mt-pair">
          <WaitDots points={answered} unanswered={unanswered} />
          <div>
            <p>
              {median !== null
                ? `Половина реплик получает ответ не позже чем через ${latencyRu(median * 60)}. `
                : `Время, за которое отвечают на половину реплик, назвать нельзя: ${reasonRu(withMedianReason?.estimate.median_reason)}. `}
              {unanswered && lastReply
                ? `Самый поздний ответ пришёл через ${latencyRu(lastReply * 60)}. Без ответа: ${unanswered}.`
                : null}
            </p>
            <MethodTable
              head={['Реплики', 'С ответом', 'Пригодны']}
              numeric={[1, 2]}
              minWidth={280}
              rows={
                populations.length
                  ? populations.map(({ key, name, item }) => ({
                      key,
                      cells:
                        item.status === 'available'
                          ? [
                              name,
                              item.numerator ?? '—',
                              `${item.denominator ?? '—'} из ${item.selected_count ?? '—'}`,
                            ]
                          : [name, '—', reasonRu(item.reason)],
                    }))
                  : [{ key: 'all', cells: ['Все', survival.numerator, survival.denominator] }]
              }
            />
          </div>
        </div>
      </MethodFigure>

      {answered.length ? (
        <Fold title="То же кривой, с интервалом неопределённости">
          <div className="mt-pair">
            <KaplanMeierCurveChart
              points={curve
                .filter((point) => point.minutes <= lastReply)
                .map((point) => ({
                  timeMinutes: point.minutes,
                  survival: point.survival,
                  ciLow: 'lower' in point ? (point.lower as number | null) : null,
                  ciHigh: 'upper' in point ? (point.upper as number | null) : null,
                }))}
              medianMinutes={median}
              ariaLabel="Какая доля реплик ещё ждёт ответа"
            />
            <div>
              <p>
                Линия показывает, какая доля реплик всё ещё ждёт ответа. После{' '}
                {latencyRu(lastReply * 60)} новых ответов нет, и линия остаётся на{' '}
                {shareRu(answered[answered.length - 1].survival)}.
              </p>
              <p className="ov-note">
                Бледная полоса — 95-процентный интервал: чем она шире, тем меньше уверенности.{' '}
                {clustered
                  ? clustered.status === 'available'
                    ? `Отдельная проверка учла, что ответы внутри сессии зависят друг от друга: сессий ${clustered.cluster_design.episode_cluster_count}, повторов ${clustered.cluster_design.bootstrap_repetitions}.`
                    : `Проверить зависимость ответов внутри сессии нельзя: ${reasonRu(clustered.reason)}.`
                  : null}
              </p>
            </div>
          </div>
        </Fold>
      ) : null}

      {pairs.length ? (
        <MethodFigure
          title={
            <>
              {largestShift < SMALL_SHIFT
                ? `Подстройки языка почти не видно: сдвиги не больше ${numRu(largestShift, 3)}`
                : `Сдвиг языка доходит до ${numRu(largestShift, 3)}`}{' '}
              <MethodTip tip="coordination" />
            </>
          }
          sub={`Стал ли отвечающий чаще использовать служебные слова собеседника, чем раньше. Посчитано ответов: ${coordination.sample_size} из ${coordination.denominator}.`}
          cap={
            matching
              ? `Контрольных реплик для сравнения нашлось ${matching.matched_events} из ${matching.eligible_events} (${shareRu(matching.coverage)}).`
              : undefined
          }
        >
          {measured.shown.length ? (
            <DotCiForestChart
              rows={measured.shown}
              {...shiftAxis}
              ariaLabel="Сдвиги языка по парам, с интервалами"
            />
          ) : (
            <p>Интервала нет ни у одной пары, поэтому сравнивать их нельзя.</p>
          )}
          <MoreButton list={measured} />
          {pointOnly.shown.length ? (
            <Fold
              title={`Пары без интервала: ${pointOnly.shown.length + pointOnly.rest}`}
            >
              <p className="ov-note">
                Ответы попали меньше чем в две сессии, поэтому неопределённость оценить нельзя.
                Пустой кружок — только точка.
              </p>
              <DotCiForestChart
                rows={pointOnly.shown}
                {...shiftAxis}
                ariaLabel="Сдвиги языка по парам, без интервалов"
              />
              <MoreButton list={pointOnly} />
            </Fold>
          ) : null}
        </MethodFigure>
      ) : (
        <NotAvailable title="Сдвиг языка не посчитан">
          Нет ответов, у которых были бы и собеседник, и прежние сообщения отвечающего.
        </NotAvailable>
      )}

      <MethodSection
        title={
          <>
            Кому ответят следующим <MethodTip tip="relationalEvents" />
          </>
        }
        sub="Во сколько раз чаще выбирают такого адресата. Интервалов нет, поэтому кружки пустые."
      >
        {odds.length ? (
          <>
            <DotCiForestChart
              rows={odds.map(([name, value]) => ({
                id: name,
                label: CHOICE[name] ?? name,
                value: Math.log2(value),
                valueText: `× ${numRu(value)}`,
                tone: 'accent',
              }))}
              minValue={-oddsBound}
              maxValue={oddsBound}
              axisTicks={[
                { value: -1, label: 'вдвое реже', short: '× ½' },
                { value: 0, label: 'так же', short: '× 1' },
                { value: 1, label: 'вдвое чаще', short: '× 2' },
              ]}
              ariaLabel="Кого чаще выбирают адресатом"
            />
            <p className="ov-note">
              Ситуаций, где было из кого выбрать: {relational.sample_size}. Ответов всего:{' '}
              {relational.denominator}.{' '}
              {eligibility && eligibility.recovery_eligibility.status !== 'passed'
                ? 'На синтетике метод не проверен, поэтому это диагностика, а не вывод.'
                : null}
            </p>
          </>
        ) : (
          <NotAvailable title="Посчитать нельзя">
            Причина:{' '}
            {reasonRu(
              typeof relational.uncertainty.reason === 'string' ? relational.uncertainty.reason : null,
            )}
            . Ситуаций, где было из кого выбрать: {relational.sample_size}.
          </NotAvailable>
        )}
        {sensitivity ? (
          <Fold title="Меняется ли ответ, если считать связи иначе">
            <MethodTable
              head={['Какие связи берём', 'Состояние', 'Комментарий']}
              minWidth={460}
              rows={sensitivity.results.map((item) => ({
                key: item.specification_id,
                cells: [
                  SPECIFICATIONS[item.specification_id] ?? item.specification_id,
                  <span className={`vw-chip ${item.status === 'available' ? 'acc' : 'dash'}`}>
                    {item.status === 'available' ? 'посчитано' : 'недоступно'}
                  </span>,
                  item.status === 'available' ? '' : reasonRu(item.reason),
                ],
              }))}
            />
            <p className="ov-note">
              {sensitivity.materiality_thresholds
                ? 'Порог существенной разницы объявлен заранее.'
                : 'Какая разница считается существенной, заранее не объявили.'}
            </p>
          </Fold>
        ) : null}
      </MethodSection>

      <MethodTrust
        value={data}
        report={weakestReport(shownKeys.map((key) => data.validity_reports?.[key]))}
        completedAt={data.run.execution_provenance?.completed_at}
        limits={[
          'Не показывает влияния и причин.',
          ...(reviewedMissing
            ? ['Проверить на связях, размеченных человеком, пока нельзя: их нет.']
            : []),
          'Расчёт сделан задним числом, по всему снимку.',
        ]}
        tech={[
          ['Метод', String(data.run.configuration.analysis_version ?? '—')],
          ['Ожидание: интервалы', String(survival.uncertainty.method ?? '—')],
          ['Ожидание: контроль', survival.controls.join(', ') || '—'],
          ['Ожидание: медиана', median !== null ? `${numRu(median, 1)} мин` : (withMedianReason?.estimate.median_reason ?? '—')],
          [
            'Ожидание: сессии как единицы',
            clustered
              ? `${clustered.status}${clustered.reason ? `, ${clustered.reason}` : ''}, сессий ${clustered.cluster_design.episode_cluster_count}, повторов ${clustered.cluster_design.bootstrap_repetitions}`
              : '—',
          ],
          ['Язык: интервалы', String(coordination.uncertainty.method ?? '—')],
          ['Язык: контроль', coordination.controls.join(', ') || '—'],
          [
            'Язык: старый расчёт по всему снимку',
            measurements['retrospective-whole-snapshot-coordination@0.1.0']
              ? 'сохранён отдельно; базовый уровень мог захватить более поздние реплики'
              : '—',
          ],
          ['Выбор адресата: контроль', relational.controls.join(', ') || '—'],
          [
            'Выбор адресата: пригодность',
            eligibility
              ? `научная ${eligibility.scientific_eligibility.status}, проверка на синтетике ${eligibility.recovery_eligibility.status}`
              : '—',
          ],
        ]}
      >
        <p className="ov-note">{data.guardrail}</p>
      </MethodTrust>
    </MethodPage>
  )
}
