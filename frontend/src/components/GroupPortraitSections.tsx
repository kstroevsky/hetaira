import { ArrowRight, BookmarkPlus, Link2 } from 'lucide-react'
import type { ReactNode } from 'react'

import type {
  EvidenceBasketItem,
  GroupDiscoveryLead,
  GroupPortraitResponse,
  InterpretationLens,
  PortraitTurnCard,
  SourceAnchorRef,
} from '../api/types'
import { CollapsibleFold, RangeBar } from './ui/EpistemicMarks'
import { pluralRu } from './ui/pluralRu'
import { ScrollArea } from './ui/ScrollArea'

type NavigatePlacement = (
  viewType: 'group' | 'participant' | 'pair' | 'idea',
  subjectId: string | null,
  lens: InterpretationLens | '',
) => void

type SectionProps = {
  data: GroupPortraitResponse
  lens: InterpretationLens | ''
  lensLabels: Record<InterpretationLens, string>
  onOpenAnchor: (anchor: SourceAnchorRef) => void
  onNavigatePlacement: NavigatePlacement
}

const integer = new Intl.NumberFormat('ru-RU')
const percent = new Intl.NumberFormat('ru-RU', {
  style: 'percent',
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})

const people = (n: number) => `${integer.format(n)} ${pluralRu(n, 'человек', 'человека', 'человек')}`
const messages = (n: number) =>
  `${integer.format(n)} ${pluralRu(n, 'реплика', 'реплики', 'реплик')}`

function span(values: number[]): string {
  const low = Math.min(...values)
  const high = Math.max(...values)
  return low === high ? integer.format(low) : `${integer.format(low)}–${integer.format(high)}`
}

/** «4 реплики», «13–16 реплик»: the noun agrees with the last number. */
function spanOf(values: number[], one: string, few: string, many: string): string {
  return `${span(values)} ${pluralRu(Math.max(...values), one, few, many)}`
}

function eachSent(values: number[]): string {
  const low = Math.min(...values)
  const high = Math.max(...values)
  return low === high
    ? `по ${integer.format(low)} ${pluralRu(low, 'сообщению', 'сообщения', 'сообщений')}`
    : `от ${integer.format(low)} до ${integer.format(high)} ${pluralRu(high, 'сообщения', 'сообщений', 'сообщений')}`
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0] ?? '')
    .join('')
    .toUpperCase()
}

function TwoBars({ rows }: { rows: Array<{ label: string; title?: string; value: number }> }) {
  const top = Math.max(...rows.map((row) => row.value), 1)
  return (
    <dl className="ov-two">
      {rows.map((row, index) => (
        <div key={row.label}>
          <dt title={row.title ?? row.label}>{row.label}</dt>
          <span aria-hidden="true">
            <i
              className={index === 0 ? 'accent' : undefined}
              style={{ width: `${(row.value / top) * 100}%` }}
            />
          </span>
          <dd>{integer.format(row.value)}</dd>
        </div>
      ))}
    </dl>
  )
}

/** Small picture beside a lead, drawn only from numbers the portrait already carries. */
function LeadFigure({ lead, data }: { lead: GroupDiscoveryLead; data: GroupPortraitResponse }) {
  const subject = lead.target_subject_id
  if (lead.target_view === 'participant') {
    const row = data.attention_and_roles.participants.find((p) => p.participant_id === subject)
    if (!row) return null
    return (
      <TwoBars
        rows={[
          { label: 'ответил(а)', value: row.replies_sent },
          { label: 'получил(а)', value: row.replies_received },
        ]}
      />
    )
  }
  if (lead.target_view === 'pair') {
    const pair = data.active_pairs_preview.find((p) => p.pair_key === subject)
    if (!pair) return null
    const a = pair.participant_a.display_name
    const b = pair.participant_b.display_name
    return (
      <TwoBars
        rows={[
          { label: `${a} →`, title: `${a} → ${b}`, value: pair.a_to_b_replies },
          { label: `${b} →`, title: `${b} → ${a}`, value: pair.b_to_a_replies },
        ]}
      />
    )
  }
  if (lead.target_view === 'idea') {
    const thread = data.continuing_threads_preview.find((t) => t.thread_key === subject)
    if (!thread || thread.episode_count < 1) return null
    const shown = Math.min(thread.episode_count, 8)
    return (
      <div className="ov-visits">
        <span aria-hidden="true">
          {Array.from({ length: shown }, (_, index) => (
            <i key={index} />
          ))}
        </span>
        <small>
          {messages(thread.turn_count)}, {integer.format(thread.episode_count)}{' '}
          {pluralRu(thread.episode_count, 'эпизод', 'эпизода', 'эпизодов')}
        </small>
      </div>
    )
  }
  const welcome = data.cultural_and_social_entries.first_observed_welcomes.find(
    (w) => lead.lens === 'cultural' && w.participant_id === subject,
  )
  if (!welcome) return null
  const more = welcome.replies_count - 1
  return (
    <div className="ov-faces">
      <span className="acc" title={welcome.participant_name}>
        {initials(welcome.participant_name)}
      </span>
      <hr aria-hidden="true" />
      <span title={welcome.first_reply_turn.sender_name}>
        {initials(welcome.first_reply_turn.sender_name)}
      </span>
      {more > 0 ? <small>и ещё {integer.format(more)}</small> : null}
    </div>
  )
}

/** Titles state only what the counts show; every other lead keeps the server's wording. */
function leadTitle(lead: GroupDiscoveryLead, data: GroupPortraitResponse): string {
  if (lead.target_view === 'participant') {
    const row = data.attention_and_roles.participants.find(
      (p) => p.participant_id === lead.target_subject_id,
    )
    if (row && row.replies_sent > row.replies_received) {
      return `${row.display_name}: больше ответов другим, чем полученных`
    }
    if (row && row.replies_sent < row.replies_received) {
      return `${row.display_name}: больше полученных ответов, чем своих`
    }
  }
  if (lead.target_view === 'pair') {
    const pair = data.active_pairs_preview.find((p) => p.pair_key === lead.target_subject_id)
    if (pair) {
      return `Самая активная пара: ${pair.participant_a.display_name} и ${pair.participant_b.display_name}`
    }
  }
  return lead.title
}

export function PortraitLeads({
  data,
  lens,
  lensLabels,
  onOpenAnchor,
  onNavigatePlacement,
}: SectionProps) {
  if (data.discovery_leads.length === 0) return null
  const openLead = (lead: GroupDiscoveryLead): (() => void) | null => {
    const { source_anchor: anchor, target_view: view } = lead
    if (view === 'source') return anchor ? () => onOpenAnchor(anchor) : null
    if (view === 'group') return null
    return () => onNavigatePlacement(view, lead.target_subject_id, lens)
  }
  return (
    <ul
      className={lens ? 'ov-leads ov-leads-full' : 'ov-leads'}
      aria-label="Точки входа для исследования"
    >
      {data.discovery_leads.map((lead) => {
        const open = openLead(lead)
        const title = leadTitle(lead, data)
        const figure = <LeadFigure lead={lead} data={data} />
        return (
          <li key={lead.lead_id}>
            <div>
              <span>{lensLabels[lead.lens]}</span>
              <h3>
                {open && !lens ? (
                  <button type="button" onClick={open}>
                    {title}
                  </button>
                ) : (
                  title
                )}
              </h3>
              {lens || !open ? <p>{lead.summary}</p> : null}
              {lens ? <p className="ov-why">{lead.why_worth_checking}</p> : null}
              {lens && open ? (
                <button type="button" className="ov-link" onClick={open}>
                  {lead.target_view === 'source' ? 'Открыть исходный обмен' : 'Перейти к разбору'}
                  <ArrowRight aria-hidden="true" size={15} />
                </button>
              ) : null}
            </div>
            {figure}
          </li>
        )
      })}
    </ul>
  )
}

function Turn({
  name,
  note,
  excerpt,
  openLabel,
  onOpen,
  onPin,
}: {
  name: string
  note: ReactNode
  excerpt: string
  openLabel: string
  onOpen: () => void
  onPin?: () => void
}) {
  return (
    <li>
      <div className="ov-by">
        <b>{name}</b>
        <span>{note}</span>
      </div>
      <blockquote>{excerpt}</blockquote>
      <div className="ov-by">
        <button type="button" className="ov-link" onClick={onOpen}>
          {openLabel}
          <ArrowRight aria-hidden="true" size={15} />
        </button>
        {onPin ? (
          <button type="button" className="ov-link" onClick={onPin}>
            <BookmarkPlus aria-hidden="true" size={15} />В доказательства
          </button>
        ) : null}
      </div>
    </li>
  )
}

function turnToBasketItem(
  turn: PortraitTurnCard,
  role: 'support' | 'exception',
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

function ParticipantTable({
  data,
  lens,
  onNavigatePlacement,
}: Pick<SectionProps, 'data' | 'lens' | 'onNavigatePlacement'>) {
  const rows = data.attention_and_roles.participants
  const total = data.attention_and_roles.total_active_resolved_participants
  return (
    <>
      <p>
        Сплошная часть шкалы известна точно. Штриховка показывает, насколько доля может вырасти
        из-за неизвестных ответов.
      </p>
      <ScrollArea className="ov-table-wrap" label="Участники: сообщения и ответы">
        <table className="ov-table named">
          <thead>
            <tr>
              <th scope="col">Участник</th>
              <th scope="col" className="num">Сообщ.</th>
              <th scope="col" className="num">Вопросы</th>
              <th scope="col" className="num">Ответы другим / полученные</th>
              <th scope="col">Доля реплик с откликом</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const low = row.incoming_reply_rate_confirmed
              const high =
                row.unresolved_outcome_messages > 0 ? row.incoming_reply_rate_upper_bound : null
              const linked = row.linked_accounts_count ?? 0
              return (
                <tr key={row.participant_id}>
                  <td>
                    <button
                      type="button"
                      className="ov-link"
                      onClick={() => onNavigatePlacement('participant', row.participant_id, lens)}
                    >
                      {row.display_name}
                    </button>
                    {linked > 0 ? (
                      <small title={`Отмечено связанных аккаунтов: ${linked}`}>
                        <Link2 aria-hidden="true" size={13} /> +{linked} акк.
                      </small>
                    ) : null}
                  </td>
                  <td className="num">{integer.format(row.messages_sent)}</td>
                  <td className="num">{integer.format(row.questions_asked)}</td>
                  <td className="num">
                    {integer.format(row.replies_sent)} / {integer.format(row.replies_received)}
                  </td>
                  <td>
                    {low === null ? (
                      '—'
                    ) : (
                      <div className="ov-rate">
                        <RangeBar
                          value={low}
                          upperBound={high ?? undefined}
                          label={`Доля отклика ${row.display_name}`}
                        />
                        <span>
                          {high !== null && high > low
                            ? `${percent.format(low).replace(/\s?%/, '')}–${percent.format(high)}`
                            : percent.format(low)}
                        </span>
                      </div>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </ScrollArea>
      {total > rows.length ? (
        <p>
          Показаны {integer.format(rows.length)} из {integer.format(total)}: у них больше всего
          сообщений.
        </p>
      ) : null}
    </>
  )
}

export function PortraitPeopleRows({
  data,
  lens,
  onOpenAnchor,
  onNavigatePlacement,
  onPinEvidence,
  findings,
}: Omit<SectionProps, 'lensLabels'> & {
  onPinEvidence?: (item: EvidenceBasketItem) => void
  findings?: ReactNode
}) {
  const { participants, total_active_resolved_participants: total } = data.attention_and_roles
  const {
    first_observed_welcomes: welcomes,
    joint_multi_person_exchanges: joint,
    unanswered_questions: questions,
    newcomers_without_reply: silentNewcomers,
    newcomers_total: newcomersTotal,
    newcomers_answered_within_24h: newcomersAnswered,
    newcomers_outcome_unknown: newcomersUnknown,
  } = data.cultural_and_social_entries
  const newcomers =
    silentNewcomers && newcomersTotal && newcomersAnswered !== undefined && newcomersUnknown !== undefined
      ? {
          rows: silentNewcomers,
          total: newcomersTotal,
          answered: newcomersAnswered,
          unknown: newcomersUnknown,
          silent: newcomersTotal - newcomersAnswered - newcomersUnknown,
        }
      : null
  const threads = data.continuing_threads_preview
  const sent = participants.map((row) => row.messages_sent)
  const accounts = `${integer.format(total)} ${pluralRu(total, 'аккаунт', 'аккаунта', 'аккаунтов')}`
  const sentTakeaway =
    total > participants.length
      ? `${accounts}, от самого активного ${messages(Math.max(...sent))}`
      : total > 1
        ? `${accounts}, у каждого ${eachSent(sent)}`
        : accounts

  return (
    <section className="ov-sec" aria-label="Люди и выводы">
      <h2>Люди и выводы</h2>
      <div className="ov-rows">
        <CollapsibleFold
          title="Участники"
          takeaway={participants.length ? sentTakeaway : 'нет сообщений от установленных авторов'}
        >
          {participants.length ? (
            <ParticipantTable data={data} lens={lens} onNavigatePlacement={onNavigatePlacement} />
          ) : (
            <p>В этом снимке нет сообщений, автор которых установлен.</p>
          )}
        </CollapsibleFold>

        {joint.length ? (
          <CollapsibleFold
            title="Общие обмены"
            takeaway={`${integer.format(joint.length)} ${pluralRu(joint.length, 'цепочка', 'цепочки', 'цепочек')} по ${spanOf(joint.map((je) => je.turn_count), 'реплике', 'реплики', 'реплик')}, в каждой ${spanOf(joint.map((je) => je.distinct_participants_count), 'человек', 'человека', 'человек')}`}
          >
            <p>Каждая цепочка считается как единое совместное событие, а не как набор пар.</p>
            <ul className="ov-turns">
              {joint.map((je) => (
                <Turn
                  key={je.anchor_message_id}
                  name={`${people(je.distinct_participants_count)}, ${messages(je.turn_count)}`}
                  note={je.participant_names.join(', ')}
                  excerpt={je.excerpt}
                  openLabel="Открыть цепочку"
                  onOpen={() => onOpenAnchor(je.source_anchor)}
                />
              ))}
            </ul>
          </CollapsibleFold>
        ) : null}

        {welcomes.length ? (
          <CollapsibleFold
            title="Первые реплики"
            takeaway={`на ${integer.format(welcomes.length)} ${pluralRu(welcomes.length, 'самую раннюю', 'самые ранние', 'самых ранних')} уже ответили`}
          >
            <ul className="ov-turns">
              {welcomes.map((w) => (
                <Turn
                  key={w.opening_turn.message_id}
                  name={w.participant_name}
                  note={`ответов: ${integer.format(w.replies_count)}`}
                  excerpt={w.opening_turn.excerpt}
                  openLabel="Открыть источник"
                  onOpen={() => onOpenAnchor(w.opening_turn.source_anchor)}
                  onPin={
                    onPinEvidence
                      ? () => onPinEvidence(turnToBasketItem(w.opening_turn, 'support'))
                      : undefined
                  }
                />
              ))}
            </ul>
            <p>Первые в границах снимка. Дата вступления в чат неизвестна.</p>
          </CollapsibleFold>
        ) : null}

        {newcomers ? (
          <CollapsibleFold
            title="Новички без ответа"
            takeaway={`${integer.format(newcomers.silent)} из ${integer.format(newcomers.total)} не получили ответа за 24 часа`}
          >
            <p>
              Новички — те, кто впервые написал позже чем через 90 дней после начала архива. Ответ за
              24 часа получили {integer.format(newcomers.answered)}, исход неизвестен у{' '}
              {integer.format(newcomers.unknown)}.
            </p>
            {newcomers.rows.length ? (
              <ul className="ov-turns">
                {newcomers.rows.map((n) => (
                  <Turn
                    key={n.opening_turn.message_id}
                    name={n.participant_name}
                    note={`с ${new Date(n.first_message_at).toLocaleDateString('ru-RU')}, ${messages(n.messages_in_first_7_days)} за первые 7 дней`}
                    excerpt={n.opening_turn.excerpt}
                    openLabel="Открыть источник"
                    onOpen={() => onOpenAnchor(n.opening_turn.source_anchor)}
                    onPin={
                      onPinEvidence
                        ? () => onPinEvidence(turnToBasketItem(n.opening_turn, 'exception'))
                        : undefined
                    }
                  />
                ))}
              </ul>
            ) : (
              <p>Таких новичков в этом снимке нет.</p>
            )}
            {newcomers.silent > newcomers.rows.length ? (
              <p>
                Показаны самые недавние: {integer.format(newcomers.rows.length)} из{' '}
                {integer.format(newcomers.silent)}.
              </p>
            ) : null}
            <p>Считаются только ответы кнопкой «Ответить». Дата вступления неизвестна: взято первое сообщение.</p>
          </CollapsibleFold>
        ) : null}

        {questions.length ? (
          <CollapsibleFold
            title="Вопросы без ответа"
            takeaway={`${integer.format(questions.length)}, явного ответа в снимке нет`}
          >
            <p>Молчание ≠ отказ: ответить могли вне чата или без функции «Ответить».</p>
            <ul className="ov-turns">
              {questions.map((q) => (
                <Turn
                  key={q.message_id}
                  name={q.sender_name}
                  note={q.sent_at ? new Date(q.sent_at).toLocaleDateString('ru-RU') : 'без даты'}
                  excerpt={q.excerpt}
                  openLabel="Открыть контекст"
                  onOpen={() => onOpenAnchor(q.source_anchor)}
                  onPin={
                    onPinEvidence
                      ? () => onPinEvidence(turnToBasketItem(q, 'exception'))
                      : undefined
                  }
                />
              ))}
            </ul>
          </CollapsibleFold>
        ) : null}

        {threads.length ? (
          <CollapsibleFold
            title="Активные ветки"
            takeaway={`${integer.format(threads.length)} ${pluralRu(threads.length, 'спор или идея', 'спора или идеи', 'споров и идей')} с продолжением`}
          >
            <ul className="ov-turns">
              {threads.map((t) => (
                <li key={t.id} className="ov-by">
                  <button
                    type="button"
                    className="ov-link"
                    onClick={() => onNavigatePlacement('idea', t.thread_key, lens)}
                  >
                    {t.title}
                  </button>
                  <span>{messages(t.turn_count)}</span>
                </li>
              ))}
            </ul>
          </CollapsibleFold>
        ) : null}

        {findings}
      </div>
    </section>
  )
}
