import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { buildStatisticalSynthesis, fetchStatisticalSynthesis } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { useParticipantNames } from '../hooks/useParticipantNames'
import { AnalysisPreflight } from './AnalysisPreflight'
import { DotCiForestChart } from './charts/D3ScientificCharts'
import { MethodTip } from './MethodTip'
import { intRu } from './ui/formatRu'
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

const LABEL = 'Статистический синтез'
const SIGNIFICANT = 0.05
const EFFECTS: Record<string, string> = {
  log_length_z: 'Реплика длиннее обычной',
  question: 'Реплика — вопрос',
  intercept: 'Точка отсчёта модели',
  hour_cos: 'Время суток, косинус',
  hour_sin: 'Время суток, синус',
}
/** The model needs these, but alone they say nothing about the conversation. */
const TECHNICAL_EFFECTS = new Set(['intercept', 'hour_cos', 'hour_sin'])

type Effect = [string, { odds_ratio: number }]

function OddsChart({ effects, label }: { effects: Effect[]; label: string }) {
  const values = effects.map(([, item]) => Math.log2(item.odds_ratio))
  const reach = Math.max(3, ...values.filter(Number.isFinite).map((value) => Math.ceil(Math.abs(value))))
  return (
    <DotCiForestChart
      rows={effects.map(([name, item], index) => ({
        id: name,
        label: EFFECTS[name] ?? name,
        value: Number.isFinite(values[index]) ? values[index] : -reach,
        valueText: `× ${numRu(item.odds_ratio)}`,
        tone: 'accent',
      }))}
      minValue={-reach}
      maxValue={reach}
      axisTicks={[
        { value: -2, label: 'вчетверо реже', short: '× ¼' },
        { value: 0, label: 'без связи', short: '× 1' },
        { value: 2, label: 'вчетверо чаще', short: '× 4' },
      ]}
      ariaLabel={label}
    />
  )
}

function lengthFinding(ratio: number | undefined) {
  if (ratio === undefined) return 'Что связано с получением ответа'
  if (ratio > 0.95 && ratio < 1.05) return 'Длина реплики почти не связана с получением ответа'
  return `На длинные реплики отвечали ${ratio > 1 ? 'чаще' : 'реже'}, но точность оценки неизвестна`
}

export function StatisticalSynthesisWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['statistical-synthesis', corpusId],
    queryFn: () => fetchStatisticalSynthesis(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'statistical-synthesis' })
  const blocked = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildStatisticalSynthesis(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['statistical-synthesis', corpusId] }),
  })
  const nameOf = useParticipantNames(corpusId)
  const tests = [...(query.data?.null_models.tests ?? [])].sort(
    (a, b) =>
      (b.event_count ?? -1) - (a.event_count ?? -1) ||
      (b.opportunity_exposure ?? -1) - (a.opportunity_exposure ?? -1),
  )
  const pairs = useMore(tests, 12)

  if (query.error && !query.data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Статистика ещё не рассчитана"
        text="Сравнит обмен со случайным и покажет, что связано с получением ответа. Причин она не называет."
        kind="statistics"
        caption="Точка — оценка, линия — интервал."
        action={
          <RunButton primary pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
            Рассчитать
          </RunButton>
        }
      >
        <MethodError error={build.error} />
        <AnalysisPreflight corpusId={corpusId} runType="statistical-synthesis" />
      </MethodEmpty>
    )
  if (!query.data) return <MethodLoading label={LABEL}>Загружаем статистику…</MethodLoading>
  const { data } = query
  const current = data.regularized_group_effects_reply_model
  const legacy = data.hierarchical_reply_model
  const model = current ?? legacy
  if (!model)
    return (
      <MethodLoading label={LABEL}>
        Эта версия расчёта не поддерживается. Рассчитайте статистику заново.
      </MethodLoading>
    )
  const nulls = data.null_models
  const family = nulls.hypothesis_family
  const effects: Effect[] = Object.entries(model.fixed_effects ?? {})
  const main = effects.filter(([name]) => !TECHNICAL_EFFECTS.has(name))
  const technical = effects.filter(([name]) => TECHNICAL_EFFECTS.has(name))
  const participants = Object.entries(
    current?.participant_group_offsets ?? legacy?.participant_random_intercepts ?? {},
  ).sort((a, b) => b[1] - a[1])
  const conversations = Object.values(
    current?.conversation_group_offsets ?? legacy?.conversation_random_intercepts ?? {},
  )
  const offsetReach = Math.max(1, ...participants.map(([, value]) => Math.ceil(Math.abs(value))))

  const compared = nulls.status === 'available'
  const above = tests.filter((item) => (item.adjusted_p ?? 1) < SIGNIFICANT)
  const needed = family?.monte_carlo.requested_draws
  const accepted = nulls.accepted_draws ?? 0
  const maxExposure = Math.max(1, ...tests.map((item) => item.opportunity_exposure ?? 0))

  return (
    <MethodPage
      label={LABEL}
      title="Статистика"
      lead="Отличается ли наблюдаемое от случайного и что связано с получением ответа. Это условные связи, не влияние и не причины."
      action={
        <RunButton pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
          Построить заново
        </RunButton>
      }
    >
      <MethodError error={build.error} />
      {main.length ? (
        <MethodFigure
          title={
            <>
              {lengthFinding(model.fixed_effects?.log_length_z?.odds_ratio)}{' '}
              <MethodTip tip="hierarchicalModel" />
            </>
          }
          sub={`Во сколько раз меняются шансы получить ответ. Реплик в расчёте: ${model.sample_size === undefined ? 'неизвестно' : intRu(model.sample_size)}.`}
          cap="Кружки пустые: интервалов у этой модели нет, и на другом архиве оценки могут сильно измениться."
        >
          <OddsChart effects={main} label="Что связано с получением ответа" />
          {technical.length ? (
            <Fold title="Остальные коэффициенты модели">
              <p className="ov-note">
                Они нужны расчёту, но сами по себе ничего не говорят о разговоре. Время суток модель
                описывает двумя волнами, читать их можно только вместе.
              </p>
              <OddsChart effects={technical} label="Остальные коэффициенты модели" />
            </Fold>
          ) : null}
        </MethodFigure>
      ) : (
        <NotAvailable title="Модель получения ответа не посчитана">
          Причина: {reasonRu(model.reason)}.
        </NotAvailable>
      )}

      <div className="vw-two">
        <MethodFigure
          title={
            <>
              {compared
                ? `Чаще случайного отвечают в ${above.length} из ${tests.length} пар`
                : 'Сравнить пары со случайностью не удалось'}{' '}
              <MethodTip tip="permutationTests" />
            </>
          }
          sub={
            compared
              ? `Случайных перестановок: ${intRu(accepted)}. Пара считается отличной при p с поправкой меньше 0,05.`
              : `Причина: ${reasonRu(nulls.reason)}.`
          }
          cap={
            compared
              ? 'Отсутствие отличия не означает, что различий нет.'
              : 'Поэтому ни для одной пары нет p-значения. Это не значит, что различий нет.'
          }
        >
          {!compared && needed ? (
            <div>
              <div className="mt-cap" aria-hidden="true" />
              <div className="vw-axis">
                <span>Найдено {intRu(accepted)}</span>
                <span>нужно {intRu(needed)}</span>
              </div>
            </div>
          ) : null}
          {compared && above.length ? (
            <ul className="mt-limits">
              {above.map((item) => (
                <li key={`${item.source_id}:${item.target_id}`}>
                  {nameOf(item.source_id)} → {nameOf(item.target_id)}: p = {numRu(item.adjusted_p, 3)}
                </li>
              ))}
            </ul>
          ) : null}
        </MethodFigure>
        <MethodSection
          rule={false}
          title="Ответили из возможных"
          sub="Рамка показывает, сколько раз участник мог ответить именно этому собеседнику, заливка — сколько раз ответил."
        >
          {tests.length ? (
            <>
              <div className="mt-bars">
                {pairs.shown.map((item) => (
                  <div key={`${item.source_id}:${item.target_id}`}>
                    <span>
                      {nameOf(item.source_id)} → {nameOf(item.target_id)}
                    </span>
                    <span
                      className="mt-bar accent"
                      style={{ width: `${((item.opportunity_exposure ?? 0) / maxExposure) * 100}%` }}
                    >
                      <i
                        style={{
                          width: item.opportunity_exposure
                            ? `${((item.event_count ?? 0) / item.opportunity_exposure) * 100}%`
                            : 0,
                        }}
                      />
                    </span>
                    <b>
                      {item.event_count ?? '—'} из {item.opportunity_exposure ?? '—'}
                    </b>
                  </div>
                ))}
              </div>
              <p className="ov-note">
                Показано пар: {pairs.shown.length} из {tests.length}.
              </p>
              <MoreButton list={pairs} />
            </>
          ) : (
            <p>Пар, в которых можно было ответить, нет.</p>
          )}
        </MethodSection>
      </div>

      {participants.length ? (
        <MethodSection
          title={
            <>
              Поправка на участника <MethodTip tip="randomIntercepts" />
            </>
          }
          sub="Насколько чаще или реже отвечают этому человеку при прочих равных. Модель стягивает оценки к нулю."
        >
          <DotCiForestChart
            rows={participants.map(([id, value]) => ({
              id,
              label: nameOf(id),
              value,
              valueText: signedRu(value),
              tone: 'accent',
            }))}
            minValue={-offsetReach}
            maxValue={offsetReach}
            axisTicks={[
              { value: -offsetReach, label: 'реже' },
              { value: 0, label: 'как в среднем' },
              { value: offsetReach, label: 'чаще' },
            ]}
            ariaLabel="Поправка на участника"
          />
          {conversations.length === 1 ? (
            <p className="ov-note">
              Поправка на беседу одна, {signedRu(conversations[0], 3)}: в архиве всего один чат,
              сравнивать не с чем.
            </p>
          ) : conversations.length ? (
            <p className="ov-note">
              Поправок на беседу: {conversations.length}, от {signedRu(Math.min(...conversations), 3)}{' '}
              до {signedRu(Math.max(...conversations), 3)}.
            </p>
          ) : null}
        </MethodSection>
      ) : null}

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.generated_at}
        limits={[
          'Коэффициенты — условные связи, не эффекты.',
          'Интервалов и проверки восстановления нет: только диагностика.',
          'Отсутствие p-значения не означает «различий нет».',
        ]}
        tech={[
          ['Случайная модель', nulls.null ?? '—'],
          ['Принято перестановок', nulls.accepted_draws ?? '—'],
          ['Разных', nulls.distinct_worlds ?? '—'],
          ['Повторов', nulls.duplicate_draws ?? '—'],
          ['Отклонено', nulls.rejected_proposals ?? '—'],
          ['Проверок в семействе', nulls.family_size ?? family?.test_universe.length ?? '—'],
          ['Поправка', family?.correction.method ?? '—'],
          ['Запланировано перестановок', family?.monte_carlo.execution_draws ?? '—'],
          ['Наименьшее возможное p', numRu(nulls.minimum_attainable_p, 5)],
          ['Модель ответа', current?.method ?? 'hierarchical_reply_model'],
          ['Научная пригодность', current?.fit_eligibility?.scientific_eligibility.status ?? '—'],
          ['Проверка восстановления', current?.fit_eligibility?.recovery_eligibility.status ?? '—'],
          ['Учтено', model.controls?.join(', ') ?? '—'],
        ]}
      >
        {compared ? (
          <MethodTable
            head={['Пара', 'Ответили', 'Могли', 'Ожидалось', 'z', 'p', 'p с поправкой']}
            numeric={[1, 2, 3, 4, 5, 6]}
            minWidth={720}
            rows={tests.map((item) => ({
              key: `${item.source_id}:${item.target_id}`,
              cells: [
                `${nameOf(item.source_id)} → ${nameOf(item.target_id)}`,
                item.event_count ?? '—',
                item.opportunity_exposure ?? '—',
                numRu(item.null_mean),
                numRu(item.z_score),
                numRu(item.raw_p, 3),
                numRu(item.adjusted_p, 3),
              ],
            }))}
          />
        ) : null}
      </MethodTrust>
    </MethodPage>
  )
}
