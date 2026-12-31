import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { buildExperimentalDynamics, fetchExperimentalDynamics } from '../api/client'
import { useAnalysisPreflight } from '../hooks/useAnalysisPreflight'
import { useParticipantNames } from '../hooks/useParticipantNames'
import { AnalysisPreflight } from './AnalysisPreflight'
import { unitSquares } from './charts/unitSquares'
import { MethodTip } from './MethodTip'
import {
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
import { calendarMonths, monthRu, numRu, reasonRu } from './ui/methodLabels'
import { pluralRu } from './ui/pluralRu'
import { useMore } from './ui/useMore'

const LABEL = 'Экспериментальные модели'
/** The method's own floor: below it a pair gets no estimate. */
const NEEDED = 20

export function ExperimentalDynamicsWorkbench({ corpusId }: { corpusId: string }) {
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['experimental-dynamics', corpusId],
    queryFn: () => fetchExperimentalDynamics(corpusId),
    retry: false,
  })
  const preflight = useAnalysisPreflight({ corpusId, runType: 'experimental-information-affect' })
  const blocked = preflight.data ? !preflight.data.allowed : false
  const build = useMutation({
    mutationFn: () => buildExperimentalDynamics(corpusId),
    onSuccess: () => client.invalidateQueries({ queryKey: ['experimental-dynamics', corpusId] }),
  })
  const nameOf = useParticipantNames(corpusId)
  const information = query.data?.semantic_information_dynamics
  const pairs = [...(information?.transfer_entropy ?? [])].sort(
    (a, b) => (b.complete_transitions ?? -1) - (a.complete_transitions ?? -1),
  )
  const listed = useMore(pairs, 12)

  if (query.error && !query.data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Эксперименты ещё не запускались"
        text="Передача информации и эмоциональная лексика. У этих методов нет научного статуса, и в выводы они не попадут."
        kind="experiments"
        caption="Оценка и её неопределённость."
        action={
          <RunButton primary pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
            Рассчитать
          </RunButton>
        }
      >
        <MethodError error={build.error} />
        <AnalysisPreflight corpusId={corpusId} runType="experimental-information-affect" />
      </MethodEmpty>
    )
  if (!query.data || !information)
    return <MethodLoading label={LABEL}>Загружаем эксперименты…</MethodLoading>
  const { data } = query
  const affect = data.linguistic_affect_dynamics
  const family = information.hypothesis_family
  const estimated = pairs.filter((item) => item.status !== 'unavailable')
  const most = pairs[0]?.complete_transitions ?? 0
  const scale = Math.max(NEEDED, most)
  const neededAt = (NEEDED / scale) * 100
  const decompositions = information.partial_information ?? []

  const silent = affect.messages - affect.messages_with_nonzero_signal
  const units = unitSquares([affect.messages_with_nonzero_signal, silent])
  const byMonth = new Map(affect.monthly_trajectory.map((item) => [String(item.month), item]))

  return (
    <MethodPage
      label={LABEL}
      title="Эксперименты"
      lead="Методы без научного статуса. Они остаются здесь и не попадают в обзор, портреты и выводы."
      action={
        <RunButton pending={build.isPending} blocked={blocked} onRun={() => build.mutate()}>
          Построить заново
        </RunButton>
      }
    >
      <MethodError error={build.error} />
      {pairs.length ? (
        <MethodFigure
          title={
            <>
              {estimated.length
                ? `Передачу информации удалось оценить у ${estimated.length} из ${pairs.length} пар`
                : `Для передачи информации мало данных: не больше ${most} ${pluralRu(most, 'перехода', 'переходов', 'переходов')} при нужных ${NEEDED}`}{' '}
              <MethodTip tip="transferEntropy" />
            </>
          }
          sub={`Сколько полных переходов между неделями у каждой пары. Нужно не меньше ${NEEDED}, штриховкой показано, сколько не хватает.`}
          cap={`Показано пар: ${listed.shown.length} из ${pairs.length}. Метод чувствителен к размеру выборки и к тому, как текст разбит на состояния.`}
        >
          <div className="mt-bars">
            {listed.shown.map((item) => {
              const count = item.complete_transitions
              return (
                <div key={`${item.source_id}:${item.target_id}`}>
                  <span>
                    {nameOf(item.source_id)} → {nameOf(item.target_id)}
                  </span>
                  <span className="mt-bar">
                    <s style={{ width: `${neededAt}%` }} />
                    <i style={{ width: `${((count ?? 0) / scale) * 100}%` }} />
                    {scale > NEEDED ? <em style={{ left: `${neededAt}%` }} /> : null}
                  </span>
                  <b>{count ?? '—'}</b>
                </div>
              )
            })}
            <div aria-hidden="true">
              <span />
              <span className="mt-scale">
                <span>{neededAt > 15 ? 0 : null}</span>
                <span style={neededAt > 40 ? { right: `${100 - neededAt}%` } : { left: `${neededAt}%` }}>
                  порог {NEEDED}
                </span>
              </span>
              <span />
            </div>
          </div>
          <MoreButton list={listed} />
        </MethodFigure>
      ) : (
        <NotAvailable title="Передача информации не посчитана">
          Причина: {reasonRu(information.reason)}.
        </NotAvailable>
      )}

      {estimated.length ? (
        <MethodSection title="Оценки передачи информации">
          <MethodTable
            head={['Пара', 'Бит', 'p', 'p с поправкой']}
            numeric={[1, 2, 3]}
            rows={estimated.map((item) => ({
              key: `${item.source_id}:${item.target_id}`,
              cells: [
                `${nameOf(item.source_id)} → ${nameOf(item.target_id)}`,
                numRu(item.transfer_entropy_bits, 3),
                numRu(item.raw_p, 3),
                numRu(item.adjusted_p, 3),
              ],
            }))}
          />
        </MethodSection>
      ) : null}

      <div className="vw-two">
        <MethodFigure
          title={
            <>
              Эмоциональные слова есть в {affect.messages_with_nonzero_signal} из {affect.messages}{' '}
              {pluralRu(affect.messages, 'реплики', 'реплик', 'реплик')} <MethodTip tip="affect" />
            </>
          }
          sub={
            units.perSquare === 1 ? undefined : `Квадрат — примерно ${units.perSquare} реплик.`
          }
          cap="Словарь ищет слова, а не чувства. О состоянии участников он ничего не говорит."
        >
          {affect.messages ? (
            <div className="hx-units" aria-hidden="true">
              {units.squares.flatMap((count, group) =>
                Array.from({ length: count }, (_, i) => (
                  <i key={`${group}-${i}`} className={group ? 'hx-u-hollow' : 'hx-u-accent'} />
                )),
              )}
            </div>
          ) : null}
          {byMonth.size ? (
            <MethodTable
              minWidth={280}
              head={['Месяц', 'Тональность', 'Напряжение']}
              numeric={[1, 2]}
              rows={calendarMonths([...byMonth.keys()]).map((month) => {
                const item = byMonth.get(month)
                return {
                  key: month,
                  cells: item
                    ? [monthRu(month), numRu(Number(item.valence), 3), numRu(Number(item.arousal), 3)]
                    : [monthRu(month), 'нет реплик', 'нет реплик'],
                }
              })}
            />
          ) : null}
        </MethodFigure>
        <MethodSection
          rule={false}
          title={
            <>
              Разложение информации <MethodTip tip="pid" />
            </>
          }
          sub={
            decompositions.length
              ? 'Что два участника вместе сообщают о третьем, в битах.'
              : undefined
          }
        >
          {decompositions.length ? (
            <MethodTable
              head={['Кто → о ком', 'Общее', 'Только первый', 'Только второй', 'Лишь вместе']}
              numeric={[1, 2, 3, 4]}
              rows={decompositions.map((item) => ({
                key: `${item.left_source_id}:${item.right_source_id}:${item.target_id}`,
                cells: [
                  `${nameOf(item.left_source_id)} и ${nameOf(item.right_source_id)} → ${nameOf(item.target_id)}`,
                  numRu(item.redundancy_bits, 3),
                  numRu(item.unique_left_bits, 3),
                  numRu(item.unique_right_bits, 3),
                  numRu(item.synergy_bits, 3),
                ],
              }))}
            />
          ) : (
            <NotAvailable title="Нет результатов">
              Метод требует тройки участников с полными переходами. В этом архиве их нет.
            </NotAvailable>
          )}
        </MethodSection>
      </div>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.generated_at}
        limits={[
          'Передача информации предсказательна, а не причинна.',
          'Лексический сигнал не равен внутренней эмоции.',
          'Результаты этого экрана нельзя закрепить в исследовании.',
        ]}
        tech={[
          ['Состояния', information.representation ?? '—'],
          ['Проверок в семействе', information.family_size ?? family?.test_universe.length ?? '—'],
          ['Поправка', family?.correction.method ?? '—'],
          ['Запланировано перестановок', family?.monte_carlo.execution_draws ?? '—'],
          ['Наименьшее возможное p', numRu(information.minimum_attainable_p, 5)],
          ['Осторожно', information.bias_warning ?? '—'],
        ]}
      />
    </MethodPage>
  )
}
