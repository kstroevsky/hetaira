import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { buildNetworkSequence, fetchNetworkSequence } from '../api/client'
import type { NetworkSequenceArtifact } from '../api/types'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { AnalysisPreflight } from './AnalysisPreflight'
import { DotCiForestChart, InteractiveHeatmapGrid } from './charts/D3ScientificCharts'
import { MethodTip } from './MethodTip'
import { countRu, shareRu } from './ui/formatRu'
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
import {
  actRu,
  calendarMonths,
  monthRu,
  monthShortRu,
  numRu,
  reasonRu,
  signedRu,
} from './ui/methodLabels'
import { useMore } from './ui/useMore'
import { ScrollArea } from './ui/ScrollArea'

const LABEL = 'Сети и последовательности'
/** The backend returns only this many most frequent transitions. */
const TRANSITION_LIMIT = 30
const SIGNIFICANT = 0.05
const GROUPS_DRAWN = 3

const METRICS: Record<string, string> = {
  total_degree_variance: 'Неравномерность связей',
  receiver_hhi: 'Сосредоточенность адресатов',
  transitive_triads: 'Замкнутые тройки',
  reciprocal_dyads: 'Взаимные пары',
}
const LAYERS: Record<string, string> = {
  interaction: 'Ответы',
  semantic_similarity: 'Сходство текста',
  support: 'Поддержка',
  attack: 'Возражения',
  knowledge_flow: 'Потоки знаний',
  stance: 'Позиции',
  relationship_states: 'История отношений',
}

function sequenceRu(sequence: string[]) {
  return sequence.length > 2 && new Set(sequence).size === 1
    ? `${actRu(sequence[0])} × ${sequence.length}`
    : sequence.map(actRu).join(' → ')
}

type Motifs = NetworkSequenceArtifact['network_motifs']

function MotifSection({ motifs }: { motifs: Motifs }) {
  const measured = Object.entries(motifs.motifs).filter(([, item]) => item.status !== 'unavailable')
  return (
    <MethodSection
      rule={false}
      title={
        <>
          Взаимность и тройки против случайной сети <MethodTip tip="motifs" />
        </>
      }
    >
      {motifs.status === 'unavailable' || !measured.length ? (
        <NotAvailable title="Сравнения нет">Причина: {reasonRu(motifs.reason)}.</NotAvailable>
      ) : (
        <MethodTable
          head={['Что считали', 'Есть', 'Случайно', 'p с поправкой']}
          numeric={[1, 2, 3]}
          minWidth={380}
          rows={measured.map(([name, item]) => ({
            key: name,
            cells: [
              METRICS[name] ?? name,
              numRu(item.observed, 0),
              `${numRu(item.null_mean, 1)} ± ${numRu(item.null_sd, 1)}`,
              numRu(item.adjusted_p, 3),
            ],
          }))}
        />
      )}
    </MethodSection>
  )
}

export function NetworkSequenceWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const [snapshotId, setSnapshotId] = useState('')
  const [segmentationRunId, setSegmentationRunId] = useState('')
  const query = useQuery({
    queryKey: ['network-sequence', corpusId],
    queryFn: () => fetchNetworkSequence(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'network-sequence-dynamics' })
  const blocked = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () =>
      buildNetworkSequence(corpusId, {
        ...(snapshotId.trim() ? { snapshot_id: snapshotId.trim() } : {}),
        ...(segmentationRunId.trim() ? { segmentation_run_id: segmentationRunId.trim() } : {}),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['network-sequence', corpusId] }),
  })
  const patterns = useMore(query.data?.dialogue_sequences.frequent_patterns ?? [], 8)

  const parameters = (
    <div className="vw-form">
      <label>
        Снимок
        <input
          className="vw-in"
          value={snapshotId}
          onChange={(event) => setSnapshotId(event.target.value)}
          placeholder="Текущий"
        />
        <small>Номер снимка архива, если нужен не последний.</small>
      </label>
      <label>
        Сегментация
        <input
          className="vw-in"
          value={segmentationRunId}
          onChange={(event) => setSegmentationRunId(event.target.value)}
          placeholder="Последняя"
        />
        <small>Номер расчёта, который разделил переписку на сессии.</small>
      </label>
    </div>
  )

  if (query.error && !query.data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Сети ещё не построены"
        text="Найдёт группы общения и частые последовательности реплик и сравнит их со случайностью."
        kind="networks"
        caption="Кружок — участник, линия — ответы."
        action={
          <RunButton primary pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
            Построить сети
          </RunButton>
        }
      >
        <MethodError error={build.error} />
        <AnalysisPreflight corpusId={corpusId} runType="network-sequence-dynamics" />
        <Fold title="Параметры">{parameters}</Fold>
      </MethodEmpty>
    )
  if (!query.data) return <MethodLoading label={LABEL}>Загружаем сети…</MethodLoading>
  const { data } = query
  const excitation = data.excitation_moment_baseline ?? data.hawkes
  if (!excitation)
    return (
      <MethodLoading label={LABEL}>
        Эта версия расчёта не поддерживается. Постройте сети заново.
      </MethodLoading>
    )
  const sequences = data.dialogue_sequences
  const layers = data.multilayer_communities
  const lineage = layers.community_lineage
  const receiver = data.receiver_choice_gof

  /* What follows what */
  const weight = new Map<string, number>()
  for (const { from, to, count } of sequences.transitions) {
    weight.set(from, (weight.get(from) ?? 0) + count)
    weight.set(to, (weight.get(to) ?? 0) + count)
  }
  const acts = [...weight.keys()].sort((a, b) => weight.get(b)! - weight.get(a)!)
  const transitionsCut = sequences.transitions.length >= TRANSITION_LIMIT
  const matrix = acts.map((from) =>
    acts.map(
      (to) =>
        sequences.transitions.find((item) => item.from === from && item.to === to)?.count ??
        (transitionsCut ? null : 0),
    ),
  )
  const tests = Object.values(sequences.held_out_tests ?? {}).filter(
    (item) => item.status === 'available',
  )
  const confirmed = tests.filter((item) => item.adjusted_p < SIGNIFICANT)
  const testOf = new Map(tests.map((item) => [item.sequence.join(':'), item]))
  const episodes = sequences.episode_eligibility

  /* Against a random choice of addressee */
  const metrics = Object.entries(receiver?.metrics ?? {}).filter(
    ([, item]) => item.status !== 'unavailable' && typeof item.standardized_departure === 'number',
  )
  const departed = metrics.filter(([, item]) => (item.adjusted_p ?? 1) < SIGNIFICANT)
  const nearest = [...metrics]
    .filter(([, item]) => typeof item.adjusted_p === 'number')
    .sort(([, a], [, b]) => a.adjusted_p! - b.adjusted_p!)[0]
  const reach = Math.max(
    3.5,
    ...metrics.map(([, item]) => Math.ceil(Math.abs(item.standardized_departure ?? 0))),
  )

  /* Groups by month */
  const groupsByMonth = new Map(layers.dynamic_interaction.map((item) => [item.month, item]))
  const months = calendarMonths([...groupsByMonth.keys()])
  const calibrated = lineage?.threshold_calibration?.status === 'bound'
  const comparable = (lineage?.transitions ?? []).filter((item) => item.status !== 'unavailable')

  return (
    <MethodPage
      label={LABEL}
      title="Сети и последовательности"
      lead="Кто с кем чаще общается и что обычно идёт за чем. Структура не означает влияния или коалиции."
      action={
        <RunButton pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
          Построить заново
        </RunButton>
      }
    >
      <MethodError error={build.error} />
      {acts.length ? (
        <MethodFigure
          title={
            <>
              {!tests.length
                ? 'Что обычно идёт за чем'
                : confirmed.length
                  ? `Последовательностей чаще случайного: ${confirmed.length} из ${tests.length}`
                  : 'Особого порядка в репликах не нашли'}{' '}
              <MethodTip tip="sequences" />
            </>
          }
          sub="Что сказали сначала (строка) и что следом (столбец). Число — сколько раз."
          cap={
            <>
              {tests.length
                ? `Отложенных для проверки сессий: ${episodes?.held_out_episode_count ?? '—'}. Проверено последовательностей: ${tests.length}, наименьшее p с поправкой ${numRu(Math.min(...tests.map((item) => item.adjusted_p)), 3)}. `
                : `Со случайным порядком не сравнивали: ${reasonRu(sequences.inference_reason)}. `}
              {transitionsCut
                ? `Посчитаны только ${TRANSITION_LIMIT} самых частых переходов; остальные клетки заштрихованы.`
                : null}
            </>
          }
        >
          <InteractiveHeatmapGrid
            rows={acts.map(actRu)}
            cols={acts.map(actRu)}
            values={matrix}
            ariaLabel="Переходы между типами реплик"
            minColumnWidth={100}
          />
        </MethodFigure>
      ) : null}

      <div className="vw-two">
        {metrics.length ? (
          <MethodFigure
            title={
              departed.length
                ? `Подтвердились отличия от случайного выбора: ${departed.length} из ${metrics.length}`
                : 'Ни одно отличие от случайного выбора не подтвердилось'
            }
            sub="Отличие от случайного выбора адресата, в стандартных отклонениях. Ноль — ровно как при случайном выборе."
            cap={
              nearest
                ? `Проверок с поправкой: ${receiver?.family_size ?? metrics.length}. Сильнее всего отличается «${(METRICS[nearest[0]] ?? nearest[0]).toLowerCase()}»: p = ${numRu(nearest[1].adjusted_p, 3)}.`
                : undefined
            }
          >
            <DotCiForestChart
              rows={metrics.map(([name, item]) => ({
                id: name,
                label: METRICS[name] ?? name,
                sublabel: `${numRu(item.observed, name === 'receiver_hhi' ? 3 : 1)} против ${numRu(item.null_mean, name === 'receiver_hhi' ? 3 : 1)}`,
                value: item.standardized_departure ?? 0,
                valueText: signedRu(item.standardized_departure),
                tone: 'ink',
                detail: `p = ${numRu(item.raw_p, 3)}, с поправкой ${numRu(item.adjusted_p, 3)}`,
              }))}
              minValue={-reach}
              maxValue={reach}
              solidWithoutCi
              axisTicks={[
                { value: -2, label: '−2' },
                { value: 0, label: '0' },
                { value: 2, label: '+2' },
              ]}
              ariaLabel="Отличия сети от случайного выбора адресата"
            />
          </MethodFigure>
        ) : (
          <NotAvailable title="Сравнения со случайным выбором адресата нет">
            Причина: {reasonRu(receiver?.reason)}.
          </NotAvailable>
        )}
        {months.length ? (
          <MethodFigure
            title={
              <>
                {calibrated
                  ? 'Группы общения по месяцам'
                  : 'Группы есть, но устойчивы ли они, неизвестно'}{' '}
                <MethodTip tip="dynamicCommunities" />
              </>
            }
            sub="Сколько групп общения нашлось за месяц. Штриховка — групп посчитать нельзя."
            cap={`${comparable
              .slice(0, 2)
              .map(
                (item) =>
                  `${monthRu(item.from_month)} → ${monthRu(item.to_month).toLowerCase()}: общих участников ${item.diagnostics?.shared_actor_count ?? '—'}, с прежними соседями осталось ${shareRu(item.diagnostics?.hungarian_overlap_fraction_of_shared_actors)}.`,
              )
              .join(' ')} ${calibrated ? '' : 'Порог преемственности не откалиброван: такая смена может быть случайной.'}`}
          >
            <ScrollArea label="Группы по месяцам">
              <div className="mt-months">
                {months.map((month) => {
                  const item = groupsByMonth.get(month)
                  const count = item?.status === 'unavailable' ? undefined : item?.communities?.length
                  return (
                    <div key={month} title={`${monthRu(month)}: ${count === undefined ? 'нет данных' : countRu(count, 'группа', 'группы', 'групп')}`}>
                      <div aria-hidden="true">
                        {count === undefined ? (
                          <i className="none" />
                        ) : (
                          Array.from({ length: Math.min(count, GROUPS_DRAWN) }, (_, i) => <i key={i} />)
                        )}
                      </div>
                      <span>
                        <span className="sr-only">
                          {count === undefined ? 'нет данных' : `групп: ${count}`},{' '}
                        </span>
                        {monthShortRu(month)}
                        {count !== undefined && count > GROUPS_DRAWN ? ` (${count})` : ''}
                      </span>
                    </div>
                  )
                })}
              </div>
            </ScrollArea>
          </MethodFigure>
        ) : null}
      </div>

      <MethodSection
        title={
          <>
            Какие слои сети посчитаны <MethodTip tip="networkLayers" />
          </>
        }
      >
        <MethodTable
          head={['Слой', 'Состояние', 'Групп', 'Комментарий']}
          numeric={[2]}
          rows={[
            ...Object.entries(layers.layers).map(([name, layer]) => ({
              key: name,
              cells:
                layer.status === 'available'
                  ? [LAYERS[name] ?? name, <span className="vw-chip acc">есть</span>, layer.communities.length, '']
                  : [LAYERS[name] ?? name, <span className="vw-chip dash">недоступно</span>, '—', ''],
            })),
            ...(['knowledge_flow', 'stance', 'relationship_states'] as const).flatMap((name) => {
              const layer = layers[name]
              return layer
                ? [
                    {
                      key: name,
                      cells: [
                        LAYERS[name],
                        <span className="vw-chip dash">недоступно</span>,
                        '—',
                        reasonRu(layer.reason),
                      ],
                    },
                  ]
                : []
            }),
          ]}
        />
      </MethodSection>

      <MethodSection
        title="Частые последовательности"
        sub={
          episodes
            ? `Искали в сессиях: ${episodes.development_episode_count}. Отложили для проверки: ${episodes.held_out_episode_count}.`
            : undefined
        }
      >
        {sequences.frequent_patterns.length ? (
          <MethodTable
            head={['Последовательность', 'Раз', 'Доля сессий', 'На отложенных сессиях']}
            numeric={[1, 2]}
            rows={patterns.shown.map((item) => {
              const test = testOf.get(item.sequence.join(':'))
              return {
                key: item.sequence.join(':'),
                cells: [
                  sequenceRu(item.sequence),
                  item.count,
                  shareRu(item.support),
                  !test
                    ? 'не проверяли'
                    : test.adjusted_p < SIGNIFICANT
                      ? 'чаще случайного'
                      : 'отличия не подтвердились',
                ],
              }
            })}
          />
        ) : (
          <p>Повторяющихся последовательностей не нашлось.</p>
        )}
        <MoreButton list={patterns} />
      </MethodSection>

      <div className="vw-two">
        <MotifSection motifs={data.network_motifs} />
        <MethodSection
          rule={false}
          title={
            <>
              Возбуждение во времени <MethodTip tip="hawkes" />
            </>
          }
        >
          <NotAvailable
            title={excitation.spectral_radius === undefined ? 'Оценки нет' : 'Есть только грубая оценка'}
          >
            {excitation.spectral_radius === undefined
              ? `Причина: ${reasonRu(excitation.reason)}.`
              : `Она равна ${numRu(excitation.spectral_radius, 3)}. Подогнанной модели и проверки на синтетике нет, поэтому выводов не делаем.`}
          </NotAvailable>
        </MethodSection>
      </div>

      <Fold title="Параметры следующего расчёта">
        {parameters}
        <AnalysisPreflight corpusId={corpusId} runType="network-sequence-dynamics" />
      </Fold>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.generated_at}
        limits={[
          'Сообщества общения не являются коалициями.',
          'Последовательности не связаны с успехом: проверенных исходов нет.',
          ...(calibrated ? [] : ['Порог преемственности групп не откалиброван.']),
        ]}
        tech={[
          [
            'Сегментация',
            data.segmentation_dependency
              ? `${data.segmentation_dependency.run_id}, ${data.segmentation_dependency.algorithm}`
              : '—',
          ],
          ['Случайная сеть: метод', data.network_motifs.method ?? '—'],
          ['Случайная сеть: принято перестановок', data.network_motifs.accepted_draws ?? '—'],
          ['Случайная сеть: разных', data.network_motifs.distinct_worlds ?? '—'],
          ['Случайная сеть: повторов', data.network_motifs.duplicate_draws ?? '—'],
          [
            'Случайная сеть: семейство',
            data.network_motifs.hypothesis_family
              ? `${data.network_motifs.family_size ?? data.network_motifs.hypothesis_family.test_universe.length} проверок, ${data.network_motifs.hypothesis_family.correction.method}, запланировано ${data.network_motifs.hypothesis_family.monte_carlo.execution_draws ?? '—'}, наименьшее p ${numRu(data.network_motifs.minimum_attainable_p, 5)}`
              : '—',
          ],
          ['Выбор адресата: метод', receiver?.method ?? '—'],
          ['Выбор адресата: время', receiver ? receiver.temporal_gof.reason : '—'],
          [
            'Последовательности: семейство',
            sequences.hypothesis_family
              ? `${sequences.hypothesis_family.test_universe.length} проверок, ${sequences.hypothesis_family.correction.method}`
              : '—',
          ],
          ['Последовательности: случайный порядок', sequences.primary_null?.method ?? '—'],
          ['Последовательности: подходящих сессий', episodes?.eligible_complete_episode_count ?? '—'],
          ['Возбуждение: метод', excitation.method ?? '—'],
          [
            'Возбуждение: проверка на синтетике',
            data.excitation_moment_baseline?.fit_eligibility?.recovery_eligibility.status ?? '—',
          ],
          [
            'Преемственность групп',
            lineage
              ? `${lineage.method ?? '—'}, событий ${lineage.events.length}, неоднозначных ${lineage.events.filter((item) => item.type === 'ambiguous_lineage').length}`
              : '—',
          ],
        ]}
      >
        {tests.length ? (
          <MethodTable
            head={['Проверка на отложенных сессиях', 'Встретилась', 'Уверенность', 'Подъём', 'Ожидалось', 'p с поправкой']}
            numeric={[1, 2, 3, 4, 5]}
            minWidth={720}
            rows={tests.map((item) => ({
              key: item.sequence.join(':'),
              cells: [
                sequenceRu(item.sequence),
                `${item.support_episode_count} из ${item.eligible_episode_count}`,
                numRu(item.confidence, 3),
                numRu(item.lift, 3),
                numRu(item.expected_support_episode_count),
                numRu(item.adjusted_p, 3),
              ],
            }))}
          />
        ) : null}
        {lineage?.transitions.length ? (
          <MethodTable
            head={['Переход между месяцами', 'Общих участников', 'Остались вместе', 'Расхождение (VI)', 'Почему нет']}
            numeric={[1, 2, 3]}
            minWidth={720}
            rows={lineage.transitions.map((item) => ({
              key: `${item.from_month}:${item.to_month}`,
              cells: [
                `${monthRu(item.from_month)} → ${monthRu(item.to_month)}`,
                item.diagnostics?.shared_actor_count ?? '—',
                shareRu(item.diagnostics?.hungarian_overlap_fraction_of_shared_actors),
                numRu(item.diagnostics?.variation_of_information, 3),
                item.status === 'unavailable' ? reasonRu(item.reason) : '',
              ],
            }))}
          />
        ) : null}
      </MethodTrust>
    </MethodPage>
  )
}
