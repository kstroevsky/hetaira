import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'

import { createStanceTrajectoryRun, fetchStanceTrajectories } from '../api/client'
import type { StanceTrajectoryArtifact } from '../api/types'
import { AnalysisPreflight } from './AnalysisPreflight'
import { CollectionPagination } from './CollectionPagination'
import { MethodTip } from './MethodTip'
import { usePagedItems } from './pagedCollection'
import { SourceQuote } from './ui/DomainKit'
import { countRu, dateRu, dayRu, excerptRu, gapRu, intRu, latencyRu } from './ui/formatRu'
import { IdeaGlyph } from './ui/IdeaGlyph'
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
  RunButton,
} from './ui/MethodFrame'
import { calendarMonths, monthRu, monthShortRu, numRu } from './ui/methodLabels'
import { useMore } from './ui/useMore'
import { ScrollArea } from './ui/ScrollArea'

const LABEL = 'Позиции'

type StanceEvent = StanceTrajectoryArtifact['stance_events'][number]
type Transition = StanceTrajectoryArtifact['trajectories'][number]['transitions'][number]

const POSITIONS: Record<string, { name: string; glyph: string }> = {
  support: { name: 'За', glyph: 'endorsement' },
  oppose: { name: 'Против', glyph: 'objection' },
}
const OTHER = { name: 'Без знака', glyph: 'context' }
const UNCLEAR = { name: 'Неясно, к чему относится', glyph: 'unresolved_branch' }

const SIGN_ORDER = [POSITIONS.support, POSITIONS.oppose, OTHER, UNCLEAR]

const POLARITY: Record<string, string> = {
  accept: 'считает верным',
  reject: 'считает неверным',
  uncertain: 'сомневается',
}
const VALIDITY: Record<string, string> = {
  PROVISIONAL: 'предварительно',
  DISPUTED: 'оспорено',
  REVIEWED: 'проверено',
}

const positionRu = (value: unknown) =>
  typeof value === 'string' ? (POSITIONS[value]?.name ?? value) : 'Неизвестно'
const spanRu = (seconds: number) => (seconds >= 172_800 ? gapRu(seconds / 3600) : latencyRu(seconds))
const signOf = (event: StanceEvent) =>
  event.resolution_status !== 'RESOLVED' ? UNCLEAR : (POSITIONS[event.position ?? ''] ?? OTHER)

function Sign({ kind }: { kind: string }) {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
      <IdeaGlyph kind={kind} x={11} y={11} />
    </svg>
  )
}

const endState = (side: Transition['from_uncertainty']) => {
  const known = [side?.validity_state, side?.endpoint_state].find((state) => state === 'DISPUTED')
  const state = known ?? side?.validity_state
  return state ? (VALIDITY[state] ?? state) : 'нет данных'
}

export function StanceTrajectoryWorkbench({
  corpusId,
  onOpenEvidence,
}: {
  corpusId: string
  onOpenEvidence: (messageId: string) => void
}) {
  const queryClient = useQueryClient()
  const [timeSupport, setTimeSupport] = useState('')
  const { data, error } = useQuery({
    queryKey: ['stance-trajectories', corpusId],
    queryFn: () => fetchStanceTrajectories(corpusId),
    retry: false,
  })
  const create = useMutation({
    mutationFn: () => {
      const parsed = timeSupport.trim() === '' ? undefined : Number(timeSupport)
      return createStanceTrajectoryRun(
        corpusId,
        Number.isFinite(parsed) ? { time_support_seconds: parsed } : {},
      )
    },
    onSuccess: (result) => queryClient.setQueryData(['stance-trajectories', corpusId], result),
  })
  const nameOf = useMemo(() => {
    const names = new Map((data?.participants ?? []).map((item) => [item.id, item.display_name]))
    return (id: string) => names.get(id) ?? `Участник без имени (${id.slice(0, 6)})`
  }, [data?.participants])
  const observations = useMemo(
    () =>
      [...(data?.stance_events ?? []), ...(data?.epistemic_events ?? [])]
        .filter((event) => event.occurred_at)
        .sort((a, b) => a.occurred_at.localeCompare(b.occurred_at)),
    [data?.epistemic_events, data?.stance_events],
  )
  const observationPage = usePagedItems(observations)
  const candidatePage = usePagedItems(data?.agreement_graph.comparison_candidates ?? [])
  const unclear = useMore(data?.unresolved_observations ?? [], 5, 20)

  const ruleField = (
    <label>
      Наибольший разрыв, секунд
      <input
        className="vw-in"
        inputMode="numeric"
        min="0"
        type="number"
        placeholder="Не задан"
        value={timeSupport}
        onChange={(event) => setTimeSupport(event.target.value)}
      />
    </label>
  )

  if (error && !data)
    return (
      <MethodEmpty
        label={LABEL}
        title="Позиции ещё не собирали"
        text="Покажет, кто и когда высказался за или против. Там, где человек молчал, останется пропуск."
        kind="stances"
        caption="Точка — высказанная позиция. Пустое место — об этом не говорили."
        action={
          <RunButton primary pending={create.isPending} onRun={() => create.mutate()}>
            Собрать позиции
          </RunButton>
        }
      >
        <MethodError error={create.error} />
        {/not found|has not been built/i.test(error.message) ? null : (
          <p className="mt-error" role="alert">
            {error.message}
          </p>
        )}
        <div className="vw-form">{ruleField}</div>
        <p className="ov-note">Разрыв нужен только для сравнения людей друг с другом. Его можно не задавать.</p>
        <AnalysisPreflight corpusId={corpusId} runType="stance-trajectories" />
      </MethodEmpty>
    )
  if (!data) return <MethodLoading label={LABEL}>Загружаем позиции…</MethodLoading>

  const graph = data.agreement_graph
  const miss = graph.missingness
  const declared = graph.time_support_policy.policy !== 'UNDECLARED'

  /* People by month. A month without a position is unknown, not neutral. */
  const stances = data.stance_events.filter((event) => event.occurred_at)
  const months = calendarMonths(stances.map((event) => event.occurred_at.slice(0, 7)))
  const people = [...new Set(stances.map((event) => event.holder_id))]
    .map((id) => ({ id, events: stances.filter((event) => event.holder_id === id) }))
    .sort((a, b) => b.events.length - a.events.length)
  const signs = SIGN_ORDER.filter((sign) => stances.some((event) => signOf(event) === sign))
  const countOf = (sign: { name: string }) => stances.filter((event) => signOf(event) === sign).length
  const byId = new Map(observations.map((event) => [event.id, event]))
  const changes = data.trajectories.flatMap((trajectory) =>
    trajectory.transitions.map((transition) => ({ trajectory, transition })),
  )
  const repeated = data.trajectories.filter((trajectory) => trajectory.observations > 1).length

  return (
    <MethodPage
      label={LABEL}
      title="Позиции"
      lead="К чему относился участник и когда это видно в тексте. Между наблюдениями программа ничего не предполагает."
    >
      <MethodError error={create.error} />
      <MethodFigure
        title={
          <>
            {stances.length
              ? `${countRu(stances.length, 'позиция', 'позиции', 'позиций')}: ${signs.map((sign) => `${intRu(countOf(sign))} ${sign.name.toLowerCase()}`).join(', ')}`
              : 'Отношение никто прямо не высказал'}{' '}
            <MethodTip tip="stanceTrajectories" />
          </>
        }
        sub="Каждый знак — реплика с выраженным отношением. Штриховка — месяц, где человек отношения не высказал."
        cap="Каждая реплика относится к своему утверждению, поэтому знаки в одной строке нельзя читать как смену мнения. Последнее «за» не переносится вперёд."
      >
        {stances.length ? (
          <>
            <ScrollArea className="ov-table-wrap" label="Позиции участников по месяцам">
              <table className="st-grid" style={{ minWidth: months.length > 9 ? 170 + months.length * 60 : undefined }}>
                <thead>
                  <tr>
                    <th scope="col">
                      <span className="sr-only">Участник</span>
                    </th>
                    {months.map((month) => (
                      <th key={month} scope="col" title={monthRu(month)}>
                        {monthShortRu(month)}
                        {months.length > 12 ? ` ${month.slice(2, 4)}` : ''}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {people.map((person) => (
                    <tr key={person.id}>
                      <th scope="row">{nameOf(person.id)}</th>
                      {months.map((month) => {
                        const here = person.events.filter((event) => event.occurred_at.startsWith(month))
                        return (
                          <td key={month}>
                            {here.length ? (
                              <div className="st-cell">
                                {here.map((event) => {
                                  const label = `${signOf(event).name}, ${dayRu(event.occurred_at)}${event.source_text ? `: ${excerptRu(event.source_text, 120)}` : ''}`
                                  return event.source_message_id ? (
                                    <button
                                      key={event.id}
                                      type="button"
                                      title={label}
                                      aria-label={label}
                                      onClick={() => onOpenEvidence(event.source_message_id as string)}
                                    >
                                      <Sign kind={signOf(event).glyph} />
                                    </button>
                                  ) : (
                                    <span key={event.id} title={label}>
                                      <Sign kind={signOf(event).glyph} />
                                    </span>
                                  )
                                })}
                              </div>
                            ) : (
                              <div className="st-cell none">
                                <span className="sr-only">не высказывался</span>
                              </div>
                            )}
                          </td>
                        )
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollArea>
            <ul className="lab-key">
              {signs.map((sign) => (
                <li key={sign.name}>
                  <Sign kind={sign.glyph} /> {sign.name}
                </li>
              ))}
              <li>
                <span className="lab-cell unknown" aria-hidden="true" /> Не высказывался
              </li>
            </ul>
            <p className="ov-note">Нажмите на знак, чтобы открыть реплику.</p>
          </>
        ) : null}
      </MethodFigure>

      <div className="vw-two">
        <MethodSection
          rule={false}
          title={declared ? 'Согласие пар посчитано' : 'Согласие пар пока не считается'}
          sub={
            declared
              ? `Сравниваются позиции, между которыми прошло не больше ${spanRu(graph.time_support_policy.max_gap_seconds ?? 0)}.`
              : 'Сначала нужно решить, насколько далёкие по времени позиции ещё можно сравнивать.'
          }
        >
          <div className="vw-form">
            {ruleField}
            <button
              type="button"
              className="vw-btn"
              disabled={create.isPending || timeSupport.trim() === ''}
              onClick={() => create.mutate()}
            >
              {create.isPending ? 'Считаем…' : 'Построить с этим правилом'}
            </button>
          </div>
          <p className="ov-note">
            Значения по умолчанию нет намеренно: оно изменило бы результат незаметно.
          </p>
        </MethodSection>
        <MethodFigure
          title={
            miss.shared_target_candidate_pairs
              ? `Об одном и том же высказались: ${countRu(miss.shared_target_candidate_pairs, 'пара', 'пары', 'пар')}`
              : declared
                ? 'Сравнить нечего'
                : 'Даже с правилом сравнить нечего'
          }
          cap={
            miss.shared_target_candidate_pairs
              ? `Из них с понятным «за» или «против» у обоих: ${miss.signed_shared_target_candidate_pairs ?? '—'}.`
              : 'Никакие два участника не высказались об одной и той же точной формулировке.'
          }
        >
          <ul className="cap-rows st-rows">
            {(
              [
                ['Пригодные позиции', miss.eligible_stance_observations, ''],
                ['Спорные', miss.unresolved_or_disputed_stance_observations, 'none'],
                ['Без знака', miss.observed_unsigned_position_observations ?? 0, 'empty'],
                ['Пары с общей целью', miss.shared_target_candidate_pairs, 'accent'],
              ] as const
            ).map(([name, count, tone]) => (
              <li key={name}>
                <span>{name}</span>
                <span className="lab-units" aria-hidden="true">
                  {Array.from({ length: Math.min(count, 40) }, (_, index) => (
                    <i key={index} className={tone} />
                  ))}
                </span>
                <b>{intRu(count)}</b>
              </li>
            ))}
          </ul>
        </MethodFigure>
      </div>

      {candidatePage.total ? (
        <MethodSection
          title={`Пары об одном и том же: ${intRu(candidatePage.total)}`}
          sub="Совпало само утверждение. Сравнение засчитано, только если разрыв укладывается в правило."
        >
          <MethodTable
            head={['Утверждение', 'Один', 'Другой', 'Разрыв', 'Сравнение']}
            numeric={[3]}
            minWidth={760}
            rows={candidatePage.items.map((pair) => {
              const edge = graph.edges.find(
                (item) =>
                  item.left_event_id === pair.left_event_id && item.right_event_id === pair.right_event_id,
              )
              return {
                key: `${pair.left_event_id}:${pair.right_event_id}`,
                cells: [
                  <span className="mt-serif">{pair.target.text ?? pair.target.proposition_id}</span>,
                  `${nameOf(pair.left_holder_id)}: ${positionRu(pair.left_position).toLowerCase()}`,
                  `${nameOf(pair.right_holder_id)}: ${positionRu(pair.right_position).toLowerCase()}`,
                  spanRu(pair.gap_seconds),
                  edge
                    ? edge.alignment === 'ALIGNED'
                      ? 'согласны'
                      : 'расходятся'
                    : pair.position_support_status === 'UNSIGNED_OBSERVED_POSITION'
                      ? 'нет понятного «за» или «против»'
                      : declared
                        ? 'не засчитано: разрыв больше правила'
                        : 'правило не задано',
                ],
              }
            })}
          />
          <CollectionPagination label="пары" pagination={candidatePage} />
        </MethodSection>
      ) : null}

      {changes.length ? (
        <MethodSection
          title={`Повторные высказывания об одном: ${intRu(changes.length)}`}
          sub="Две соседние позиции одного человека об одном утверждении. Что было между ними, неизвестно."
        >
          <ul className="id-mentions">
            {changes.map(({ trajectory, transition }) => (
              <li key={`${transition.from_event_id}:${transition.to_event_id}`}>
                <SourceQuote
                  name={nameOf(trajectory.holder_id)}
                  text={trajectory.target.text ?? trajectory.target.proposition_id}
                />
                <div className="mt-quote">
                  <p>
                    <b>
                      {positionRu(transition.from_state.position ?? transition.from_state.polarity)} →{' '}
                      {positionRu(transition.to_state.position ?? transition.to_state.polarity).toLowerCase()}
                    </b>{' '}
                    через {spanRu(transition.elapsed_seconds)}
                  </p>
                  <p className="ov-note">
                    Первая позиция: {endState(transition.from_uncertainty)}. Вторая:{' '}
                    {endState(transition.to_uncertainty)}. Перенос вперёд не применялся.
                  </p>
                  <div className="vw-acts">
                    {[transition.from_event_id, transition.to_event_id].map((id, index) => {
                      const messageId = byId.get(id)?.source_message_id
                        ?? data.stance_events.find((event) => event.id === id)?.source_message_id
                      return messageId ? (
                        <button
                          key={id}
                          type="button"
                          className="ov-link"
                          onClick={() => onOpenEvidence(messageId)}
                        >
                          {index ? 'Вторая реплика' : 'Первая реплика'}
                        </button>
                      ) : null
                    })}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </MethodSection>
      ) : null}

      {data.unresolved_observations.length ? (
        <MethodSection
          title={`Спорные случаи: ${intRu(data.unresolved_observations.length)}`}
          sub="Реплика могла относиться к разным утверждениям. Программа показывает варианты и не выбирает."
        >
          <ul className="id-mentions">
            {unclear.shown.map((event) => (
              <li key={event.id}>
                <SourceQuote
                  name={nameOf(event.holder_id)}
                  at={event.occurred_at}
                  text={event.source_text}
                  messageId={event.source_message_id}
                  onOpenEvidence={onOpenEvidence}
                />
                {event.alternatives.length ? (
                  <ul className="st-options">
                    {event.alternatives.map((option) => (
                      <li key={option.target.comparison_key}>
                        <span className="mt-cap" style={{ width: `${(option.weight ?? 0) * 100}%` }} />
                        <span>
                          <b>{option.weight === null ? 'вес неизвестен' : numRu(option.weight, 1)}</b>{' '}
                          {option.target.text ?? option.target.proposition_id}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="ov-note">Вариантов программа не нашла.</p>
                )}
              </li>
            ))}
          </ul>
          <MoreButton list={unclear} />
        </MethodSection>
      ) : null}

      <MethodSection
        title="Все наблюдения"
        sub={`${countRu(data.trajectories.length, 'ряд', 'ряда', 'рядов')}: один человек и одно утверждение. Больше одного наблюдения в ${repeated} из них${repeated ? '' : ', поэтому смену мнения увидеть нельзя'}.`}
      >
        <MethodTable
          head={['Когда', 'Участник', 'Утверждение', 'Отношение', 'Уверенность', 'Источник']}
          numeric={[4]}
          minWidth={820}
          rows={observationPage.items.map((event) => {
            const stance = event.channel === 'STANCE'
            return {
              key: event.id,
              cells: [
                dateRu(event.occurred_at),
                nameOf(event.holder_id),
                <span className="mt-serif">
                  {event.target?.text ??
                    (stance ? 'к какому утверждению, неясно' : event.target?.proposition_id)}
                </span>,
                <>
                  {stance
                    ? signOf(event).name.toLowerCase()
                    : (POLARITY[event.polarity] ?? event.polarity)}
                  {!stance && event.attributed_source_id ? (
                    <div className="ov-note">
                      передаёт слова: {nameOf(event.attributed_source_id)}, не своя позиция
                    </div>
                  ) : null}
                </>,
                numRu(event.certainty),
                event.source_message_id ? (
                  <button
                    type="button"
                    className="ov-link"
                    onClick={() => onOpenEvidence(event.source_message_id as string)}
                  >
                    Открыть реплику
                  </button>
                ) : (
                  '—'
                ),
              ],
            }
          })}
        />
        <CollectionPagination label="наблюдения" pagination={observationPage} />
        <p className="ov-note">Уверенность задана правилом для каждого оборота речи. Это не вероятность.</p>
      </MethodSection>

      <MethodTrust
        value={data}
        report={data.validity_report}
        completedAt={data.run.completed_at}
        limits={[
          'Пропуск остаётся пропуском: не нейтральная позиция и не согласие.',
          'Коалиции и убеждение не выводятся.',
          'Группы одинаковых утверждений не проверены независимо.',
        ]}
        tech={[
          ['Метод', data.analysis_version],
          ['Перенос вперёд', data.state_specification.carry_forward_policy],
          ['Состояние идентичности', data.dependencies.semantic_identity_state_hash.slice(0, 12)],
          ['Коалиции', graph.coalition_status],
          ['Убеждение', graph.persuasion_status],
        ]}
      />
    </MethodPage>
  )
}
