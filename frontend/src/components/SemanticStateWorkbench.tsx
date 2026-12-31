import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { buildSemanticState, fetchSemanticState } from '../api/client'
import type { SemanticStateArtifact } from '../api/types'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { InteractiveHeatmapGrid } from './charts/D3ScientificCharts'
import { MethodTip } from './MethodTip'
import { countRu } from './ui/formatRu'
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
import { calendarMonths, monthRu, monthShortRu, numRu, reasonRu } from './ui/methodLabels'
import { useMore } from './ui/useMore'

const LABEL = 'Состояния и темы'
const TOPICS_SHOWN = 8
const TERMS_SHOWN = 5

const WINDOWS: Record<string, { name: string; need: string }> = {
  calendar_quarters: { name: 'Календарные кварталы', need: 'Хотя бы два квартала с сообщениями' },
  rolling_calendar_windows: { name: 'Скользящее окно', need: 'Задать ширину заранее' },
  occurrence_balanced_windows: {
    name: 'Окна с равным числом слов',
    need: 'Задать число употреблений',
  },
}
const DECISIONS: Record<string, string> = {
  no_change: 'перелома нет',
  change_candidate: 'возможный перелом',
  unavailable: 'недоступно',
}

type Topics = SemanticStateArtifact['topic_challengers']
type Tests = NonNullable<
  SemanticStateArtifact['change_points']['search_aware_inference']
>['tests']

function agreementRu(agreement: Topics['agreement']) {
  if (!agreement) return 'О чём говорили по месяцам'
  if (agreement.adjusted_rand_index < 0.2) return 'Две модели делят один архив на темы по-разному'
  if (agreement.adjusted_rand_index < 0.65) return 'Две модели согласны о темах лишь частично'
  return 'Две модели делят архив на темы почти одинаково'
}

/** «Число реплик», «Тема NMF: не, если, мы» instead of the English label of the test. */
function seriesRu(test: Tests[number], models: Topics['models']) {
  const { series, method, topic_id: topicId } = test.metadata
  if (series === 'message_activity') return 'Число реплик'
  if (series !== 'topic_prevalence' || typeof method !== 'string') return test.label
  const terms = models[method]?.topics?.find((topic) => topic.topic_id === topicId)?.terms
  return `Тема ${method.toUpperCase()}: ${terms?.slice(0, 3).join(', ') ?? topicId}`
}

export function SemanticStateWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const [representation, setRepresentation] = useState<'tfidf' | 'sentence_embedding'>('tfidf')
  const [snapshotId, setSnapshotId] = useState('')
  const [segmentationRunId, setSegmentationRunId] = useState('')
  const [featureSetId, setFeatureSetId] = useState('')
  const [featureRunId, setFeatureRunId] = useState('')
  const [recoveryReportId, setRecoveryReportId] = useState('')
  const [latentStateRecoveryReportId, setLatentStateRecoveryReportId] = useState('')
  const [rollingWindowMonths, setRollingWindowMonths] = useState('')
  const [occurrenceTarget, setOccurrenceTarget] = useState('')
  const state = useQuery({ queryKey: ['semantic-state', corpusId], queryFn: () => fetchSemanticState(corpusId), retry: false })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'semantic-state-dynamics' })
  const blocked = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => {
      const windowSensitivity = {
        ...(rollingWindowMonths.trim()
          ? { rolling_window_months: Number(rollingWindowMonths) }
          : {}),
        ...(occurrenceTarget.trim()
          ? { occurrence_balanced_target_occurrences: Number(occurrenceTarget) }
          : {}),
      }
      return buildSemanticState(corpusId, {
        representation,
        ...(snapshotId.trim() ? { snapshot_id: snapshotId.trim() } : {}),
        ...(segmentationRunId.trim() ? { segmentation_run_id: segmentationRunId.trim() } : {}),
        ...(featureSetId.trim() ? { feature_set_id: featureSetId.trim() } : {}),
        ...(featureRunId.trim() ? { feature_run_id: featureRunId.trim() } : {}),
        ...(recoveryReportId.trim()
          ? { semantic_window_recovery_report_id: recoveryReportId.trim() }
          : {}),
        ...(latentStateRecoveryReportId.trim()
          ? { latent_state_recovery_report_id: latentStateRecoveryReportId.trim() }
          : {}),
        ...(Object.keys(windowSensitivity).length ? { window_sensitivity: windowSensitivity } : {}),
      })
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ['semantic-state', corpusId] }),
  })

  const tests = useMore(state.data?.change_points.search_aware_inference?.tests ?? [], 6)
  const comparisons = useMore(state.data?.semantic_change.comparisons ?? [], 12)

  const field = (
    label: string,
    value: string,
    onChange: (next: string) => void,
    placeholder: string,
    hint?: string,
    numberFrom?: number,
  ) => (
    <label>
      {label}
      <input
        className="vw-in"
        {...(numberFrom ? { type: 'number', min: numberFrom, step: 1 } : {})}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
      />
      {hint ? <small>{hint}</small> : null}
    </label>
  )
  const parameters = (
    <>
      <div className="vw-form mt-form">
        {field('Снимок', snapshotId, setSnapshotId, 'Текущий')}
        {field('Сегментация', segmentationRunId, setSegmentationRunId, 'Последняя')}
        <label>
          Представление текста
          <select
            value={representation}
            onChange={(event) => {
              const next = event.target.value as 'tfidf' | 'sentence_embedding'
              setRepresentation(next)
              if (next === 'tfidf') {
                setFeatureSetId('')
                setFeatureRunId('')
              }
            }}
          >
            <option value="tfidf">По словам (TF-IDF)</option>
            <option value="sentence_embedding">Контекстное, если подключено</option>
          </select>
        </label>
        {representation === 'sentence_embedding' ? (
          <>
            {field('Набор признаков', featureSetId, setFeatureSetId, 'Единственный доступный')}
            {field('Расчёт признаков', featureRunId, setFeatureRunId, 'Последний')}
          </>
        ) : null}
        {field('Отчёт проверки: сдвиг слов', recoveryReportId, setRecoveryReportId, 'Не выбран')}
        {field(
          'Отчёт проверки: скрытые состояния',
          latentStateRecoveryReportId,
          setLatentStateRecoveryReportId,
          'Не выбран',
        )}
        {field(
          'Скользящее окно, месяцев',
          rollingWindowMonths,
          setRollingWindowMonths,
          'Не задано',
          undefined,
          2,
        )}
        {field(
          'Употреблений слова на окно',
          occurrenceTarget,
          setOccurrenceTarget,
          'Не задано',
          undefined,
          1,
        )}
      </div>
      <p className="ov-note">
        Пустое поле оставит соответствующую проверку недоступной: другого значения программа не
        подставит.
      </p>
      <AnalysisPreflight corpusId={corpusId} runType="semantic-state-dynamics" />
    </>
  )

  if (state.error && !state.data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Темы и состояния ещё не считали"
        text="Покажет две модели тем, сдвиги слов между месяцами и возможные переломы. Пустые месяцы останутся пустыми."
        kind="states"
        caption="Так выглядят доли тем по месяцам. Штриховка — месяц без сообщений."
        action={
          <RunButton primary pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
            Построить модели
          </RunButton>
        }
      >
        <MethodError error={build.error} />
        <Fold title="Параметры">{parameters}</Fold>
      </MethodEmpty>
    )
  if (!state.data) return <MethodLoading label={LABEL}>Загружаем модели…</MethodLoading>
  const { data } = state
  const { models, agreement, reliability } = data.topic_challengers
  const change = data.semantic_change
  const inference = data.change_points.search_aware_inference
  const latent = data.conversation_states

  /* Topics by month. A month without messages is unknown, a month without the topic is zero. */
  const timeline = data.change_points.calendar_timeline
  const months = calendarMonths(
    timeline?.length
      ? timeline.map((item) => item.month)
      : Object.values(models).flatMap((model) =>
          (model.topics ?? []).flatMap((topic) => topic.trajectory.map((point) => point.month)),
        ),
  )
  const observed = new Set(
    timeline?.length
      ? timeline.filter((item) => item.status !== 'calendar_gap').map((item) => item.month)
      : Object.values(models).flatMap((model) =>
          (model.topics ?? []).flatMap((topic) => topic.trajectory.map((point) => point.month)),
        ),
  )
  const monthName = (month: string) =>
    months.length > 12 ? `${monthShortRu(month)} ${month.slice(2, 4)}` : monthShortRu(month)
  const gaps = months.filter((month) => !observed.has(month))
  const drawn = Object.entries(models).filter(([, model]) => model.topics?.length)

  /* Turning points and hidden states */
  const candidates = (inference?.tests ?? []).filter((item) => item.decision === 'change_candidate')
  const needed = Number(/^fewer_than_(\d+)_time_points$/.exec(latent.reason ?? '')?.[1] ?? 0)
  const sequence = latent.sequence ?? []

  const windows = Object.entries(change.sensitivity_specifications ?? {})

  return (
    <MethodPage
      label={LABEL}
      title="Состояния и темы"
      lead="Меняется ли то, о чём говорят. Темы, сдвиги и скрытые состояния — конкурирующие описания, которые должен проверить человек."
      action={
        <RunButton pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
          Построить заново
        </RunButton>
      }
    >
      <MethodError error={build.error} />
      {drawn.length ? (
        <MethodFigure
          title={
            <>
              {agreementRu(agreement)} <MethodTip tip="topicChallengers" />
            </>
          }
          sub={
            <>
              Доля темы в месяце, %.{' '}
              {agreement
                ? `Сходство разбиений ${numRu(agreement.adjusted_rand_index, 3)} при максимуме 1${agreement.adjusted_rand_index < 0.2 ? ': темы зависят от метода сильнее, чем от разговора' : ''}.`
                : 'Сравнить разбиения моделей нельзя.'}
            </>
          }
          cap="Тема — это слова, которые часто встречаются вместе. Среди них много служебных, поэтому названий темам мы не даём."
        >
          <div className="mt-heats">
            {drawn.map(([name, model], index) => {
              const topics = (model.topics ?? []).slice(0, TOPICS_SHOWN)
              return (
                <div key={name}>
                  <h3>Модель {name.toUpperCase()}</h3>
                  <InteractiveHeatmapGrid
                    rows={topics.map((topic) => topic.terms.slice(0, TERMS_SHOWN).join(', '))}
                    cols={months.map(monthName)}
                    values={topics.map((topic) => {
                      const share = new Map(topic.trajectory.map((point) => [point.month, point.share]))
                      return months.map((month) =>
                        observed.has(month) ? Math.round((share.get(month) ?? 0) * 100) : null,
                      )
                    })}
                    tone={index ? 'pro' : 'accent'}
                    ariaLabel={`Доли тем по месяцам, модель ${name.toUpperCase()}, проценты`}
                  />
                  {(model.topics?.length ?? 0) > TOPICS_SHOWN ? (
                    <p className="ov-note">
                      Показаны {TOPICS_SHOWN} тем из {model.topics?.length}.
                    </p>
                  ) : null}
                </div>
              )
            })}
          </div>
          {gaps.length ? (
            <p className="mt-key">
              <i className="none" aria-hidden="true" /> Нет сообщений: {gaps.map(monthName).join(', ')}
            </p>
          ) : null}
        </MethodFigure>
      ) : (
        <NotAvailable title="Темы не посчитаны">
          Причина: {reasonRu(Object.values(models).find((model) => model.reason)?.reason)}.
        </NotAvailable>
      )}

      <div className="vw-two">
        <MethodFigure
          title={
            <>
              {inference?.available_tests
                ? candidates.length
                  ? `Возможных переломов: ${candidates.length} из ${countRu(inference.available_tests, 'проверки', 'проверок', 'проверок')}`
                  : 'Переломов не нашли'
                : gaps.length
                  ? 'Искать переломы нельзя: в ряду есть пустые месяцы'
                  : 'Искать переломы пока нельзя'}{' '}
              <MethodTip tip="changePoints" />
            </>
          }
          cap={gaps.length ? 'Пустые месяцы не сжимаются: пауза остаётся паузой.' : undefined}
        >
          {months.length ? (
            <div className="mt-squares" role="img" aria-label={`Месяцев с сообщениями: ${observed.size}, пустых: ${gaps.length}`}>
              {months.map((month) => (
                <span key={month} title={monthRu(month)}>
                  <i className={observed.has(month) ? undefined : 'none'} />
                  {monthName(month)}
                </span>
              ))}
            </div>
          ) : null}
          {inference ? (
            <p>
              Доступно проверок: {inference.available_tests} из {inference.family_size}.{' '}
              {inference.available_tests ? null : `Причина: ${reasonRu(inference.reason)}.`}
            </p>
          ) : (
            <p>Этот расчёт сделан старой версией, проверок на переломы в нём нет.</p>
          )}
          {needed ? (
            <p>
              Для скрытых состояний нужно {countRu(needed, 'месяц', 'месяца', 'месяцев')} с
              сообщениями, а есть {observed.size}.
            </p>
          ) : null}
          {inference?.available_tests ? (
            <>
              <MethodTable
                head={['Что проверяли', 'Решение', 'p с поправкой']}
                numeric={[2]}
                minWidth={340}
                rows={tests.shown.map((item) => ({
                  key: item.member_id,
                  cells: [
                    seriesRu(item, models),
                    `${DECISIONS[item.decision] ?? item.decision}${item.decision === 'change_candidate' && item.observed ? `, ${monthRu(item.observed.month).toLowerCase()}` : ''}`,
                    numRu(item.adjusted_p, 3),
                  ],
                }))}
              />
              <MoreButton list={tests} />
              <p className="ov-note">
                Даже найденный перелом пока не научный вывод: метод не проверен на синтетике.
              </p>
            </>
          ) : null}
        </MethodFigure>

        <MethodSection
          rule={false}
          title={
            <>
              Сдвиг слов между месяцами <MethodTip tip="semanticChange" />
            </>
          }
          sub="Сравниваются только соседние месяцы. Чем больше число, тем сильнее изменились слова рядом."
        >
          {comparisons.shown.length ? (
            <ul className="mt-shifts">
              {comparisons.shown.map((item) => {
                const top = item.terms.find((term) => term.average_pairwise_cosine_distance !== null)
                const empty = !item.left.observed_message_count || !item.right.observed_message_count
                return (
                  <li
                    key={`${item.conversation_id}:${item.left.month}:${item.right.month}`}
                    className={top ? undefined : 'none'}
                  >
                    <i aria-hidden="true" />
                    <span>
                      {monthName(item.left.month)} → {monthName(item.right.month)}
                    </span>
                    <span>
                      {top
                        ? `сильнее всего «${top.term}», ${numRu(top.average_pairwise_cosine_distance, 3)}`
                        : empty
                          ? 'один из месяцев пуст'
                          : reasonRu(item.reason)}
                    </span>
                  </li>
                )
              })}
            </ul>
          ) : (
            <p>
              {change.terms.length
                ? change.terms
                    .slice(0, 8)
                    .map((item) => `${item.term}: ${numRu(item.average_pairwise_cosine_distance, 3)}`)
                    .join(', ')
                : `Соседних месяцев для сравнения нет: ${reasonRu(change.reason)}.`}
            </p>
          )}
          <MoreButton list={comparisons} />
          <p className="ov-note">
            Только описание.{' '}
            {change.eligibility_policy?.status === 'available'
              ? 'Пороги взяты из отчёта проверки на синтетике.'
              : 'Отчёт проверки на синтетике к этому расчёту не привязан.'}
          </p>
        </MethodSection>
      </div>

      {sequence.length ? (
        <MethodSection
          title={
            <>
              Скрытые состояния <MethodTip tip="latentStates" />
            </>
          }
          sub="Модель делит месяцы на похожие. Названий у состояний нет: что они значат, решает человек."
        >
          <MethodTable
            head={['Месяц', 'Состояние']}
            minWidth={280}
            rows={sequence.map((item) => ({
              key: item.month,
              cells: [monthRu(item.month), item.state.replace(/^state_(\d+)$/, (_, n) => `№ ${Number(n) + 1}`)],
            }))}
          />
          {latent.reliability ? (
            <Fold title="Сколько состояний лучше подходит">
              <MethodTable
                head={['Состояний', 'Точность на отложенных месяцах', 'BIC', 'Совпадение при повторах']}
                numeric={[0, 1, 2, 3]}
                minWidth={560}
                rows={Object.entries(latent.reliability.models).map(([count, model]) => ({
                  key: count,
                  cells: [
                    count,
                    numRu(model.held_out_likelihood?.mean_log_likelihood_per_time_point, 3),
                    numRu(model.information_criteria?.bic, 1),
                    numRu(model.bootstrap_stability?.mean_aligned_assignment_agreement, 3),
                  ],
                }))}
              />
              <p className="ov-note">
                Точность — средний логарифм правдоподобия: чем больше, тем лучше. BIC — чем меньше,
                тем лучше.
              </p>
            </Fold>
          ) : null}
          <p className="ov-note">
            Это диагностика, а не вывод: {reasonRu(latent.scientific_state_estimates?.reason)}.
          </p>
        </MethodSection>
      ) : null}

      <MethodSection title="Устойчивость к выбору окна">
        {windows.length ? (
          <MethodTable
            head={['Как режем время', 'Состояние', 'Окон', 'Что нужно']}
            numeric={[2]}
            minWidth={560}
            rows={windows.map(([name, item]) => {
              const ready = item.status === 'available'
              const count = item.comparisons?.length ?? 0
              return {
                key: name,
                cells: [
                  WINDOWS[name]?.name ?? name,
                  <span className={`vw-chip ${ready ? 'acc' : 'dash'}`}>
                    {ready ? 'посчитано' : 'недоступно'}
                  </span>,
                  item.window_inventory?.length ?? 0,
                  ready
                    ? `ничего: ${countRu(count, 'сравнение', 'сравнения', 'сравнений')}`
                    : (WINDOWS[name]?.need ?? reasonRu(item.reason)),
                ],
              }
            })}
          />
        ) : (
          <p>В этом расчёте окна не сравнивали.</p>
        )}
        <Fold title="Параметры следующего расчёта">{parameters}</Fold>
      </MethodSection>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.generated_at}
        limits={[
          'Расхождение моделей показано как неопределённость, а не скрыто.',
          reliability
            ? `Подгонок сошлось: ${reliability.coverage.successful_fits} из ${reliability.coverage.requested_fits}.${reliability.bootstrap_stability.status === 'available' ? '' : ' Повторной выборки по разговорам нет.'}`
            : 'Устойчивость тем в этом расчёте не проверяли.',
          ...(data.temporal_scope?.mode === 'PREDICTIVE_AS_OF'
            ? []
            : ['Расчёт сделан задним числом, по всему снимку.']),
        ]}
        tech={[
          [
            'Представление текста',
            data.resolved_dependencies
              ? `${data.resolved_dependencies.representation}${data.resolved_dependencies.version ? `, ${data.resolved_dependencies.version}` : ''}`
              : 'не записано (старая версия расчёта)',
          ],
          [
            'Временной режим',
            data.temporal_scope
              ? `${data.temporal_scope.mode}${data.temporal_scope.prediction_time ? `, ${data.temporal_scope.prediction_time}` : ''}`
              : '—',
          ],
          [
            'Темы: устойчивость',
            reliability
              ? `${reliability.status}, повторная выборка ${reliability.bootstrap_stability.status}, число тем ${reliability.topic_count_sensitivity.status}, подготовка текста ${reliability.preprocessing_sensitivity.status}`
              : '—',
          ],
          [
            'Темы: научный статус',
            reliability ? `${reliability.scientific_status}, ${reliability.scientific_reason}` : '—',
          ],
          ['Сдвиг слов: окна', change.window_policy?.version ?? '—'],
          [
            'Сдвиг слов: семейство окон',
            change.boundary_family
              ? `${change.boundary_family.version}, ${change.boundary_family.content_hash.slice(0, 12)}, автоматическая замена ${change.boundary_family.automatic_fallback ? 'включена' : 'запрещена'}`
              : '—',
          ],
          [
            'Сдвиг слов: по употреблениям',
            change.occurrence_level_change
              ? `${change.occurrence_level_change.status}, ${change.occurrence_level_change.reason}`
              : '—',
          ],
          [
            'Сдвиг слов: пригодность',
            change.eligibility_policy
              ? `${change.eligibility_policy.status}, требуется ${change.eligibility_policy.required_contract}${Object.entries(change.eligibility_policy.thresholds)
                  .filter(([, value]) => value !== null)
                  .map(([key, value]) => `, ${key} ${value}`)
                  .join('')}`
              : '—',
          ],
          [
            'Сдвиг слов: вывод',
            `${change.inference_status ?? 'не записан'}${change.inference_reason ? `, ${change.inference_reason}` : ''}`,
          ],
          [
            'Переломы: семейство',
            data.change_points.hypothesis_family
              ? `${data.change_points.hypothesis_family.test_universe.length} проверок, ${data.change_points.hypothesis_family.correction.method}, ${inference?.correction_status ?? '—'}`
              : '—',
          ],
          [
            'Переломы: найденные без проверки',
            data.change_points.message_activity
              .map((item) => `${item.month}, ${item.method}, ${numRu(item.score, 3)}`)
              .join('; ') || '—',
          ],
          [
            'Скрытые состояния',
            `${latent.status}${latent.reason ? `, ${latent.reason}` : ''}, ${latent.inference_mode ?? 'режим не записан'}, будущие месяцы в подгонке ${latent.reliability?.held_out_policy.future_rows_allowed_in_fit === false ? 'запрещены' : 'не ограничены явно'}`,
          ],
          [
            'Скрытые состояния: пригодность',
            latent.fit_eligibility
              ? `научная ${latent.fit_eligibility.scientific_eligibility.status}, проверка на синтетике ${latent.fit_eligibility.recovery_eligibility.status}`
              : '—',
          ],
        ]}
      >
        <p className="ov-note">{data.guardrail}</p>
      </MethodTrust>
    </MethodPage>
  )
}
