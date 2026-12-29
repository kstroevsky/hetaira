import { useMemo, useState } from 'react'

import type { MessageItem, ReplyActivity, ReplyActivityState } from '../../api/types'
import { LargeArchiveFlowChart } from '../charts/LargeArchiveFlowChart'
import { ScrollArea } from './ScrollArea'

export type RibbonSession = {
  id: number
  label: string
  gapDaysBefore: number | null
  messages: Array<{
    msg: MessageItem
    status: 'replied-early' | 'replied-late' | 'unanswered' | 'unknown'
    stateLabel: string
    tooltip: string
  }>
}

const SESSION_GAP_MS = 8 * 60 * 60 * 1000
const MONTH_RU = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
]

function formatDayRu(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10)
  return `${d.getUTCDate()} ${MONTH_RU[d.getUTCMonth()]} ${d.getUTCFullYear()}`
}

export type PeriodReplyTotals = {
  before: { eligible: number; confirmed: number; unresolved: number }
  after: { eligible: number; confirmed: number; unresolved: number }
}

const STATE_LABEL: Record<ReplyActivityState, string> = {
  answered: 'Ответ есть',
  unanswered: 'Явного ответа нет',
  outcome_unknown: 'Неизвестно, был ли ответ',
  unresolved_sender: 'Автор не установлен, в расчёт не входит',
}

/** Null when the loaded messages do not cover every message of the snapshot. */
function buildRibbonSessions(
  messages: MessageItem[],
  outcomes: ReplyActivity['message_outcomes'],
  splitAtIso: string | null | undefined,
): RibbonSession[] | null {
  if (!outcomes) return null
  const byId = new Map(messages.map((msg) => [msg.id, msg]))
  const splitTs = splitAtIso ? new Date(splitAtIso).getTime() : null
  const sessions: RibbonSession[] = []
  let prevTs: number | null = null
  for (const { message_id: id, state } of outcomes) {
    const msg = byId.get(id)
    if (!msg) return null
    const ts = new Date(msg.sent_at).getTime()
    if (prevTs === null || ts - prevTs > SESSION_GAP_MS) {
      sessions.push({
        id: sessions.length + 1,
        label: formatDayRu(msg.sent_at),
        gapDaysBefore:
          prevTs === null ? null : Math.max(1, Math.round((ts - prevTs) / 86_400_000)),
        messages: [],
      })
    }
    prevTs = ts
    const status =
      state === 'answered'
        ? splitTs !== null && ts < splitTs
          ? 'replied-early'
          : 'replied-late'
        : state === 'unanswered'
          ? 'unanswered'
          : 'unknown'
    sessions[sessions.length - 1].messages.push({
      msg,
      status,
      stateLabel: STATE_LABEL[state],
      tooltip: `#${msg.external_id} · ${msg.sender_name} (${formatDayRu(msg.sent_at)}): ${STATE_LABEL[state]}`,
    })
  }
  return sessions
}

type RibbonItem = RibbonSession['messages'][number]

type SessionReplyRibbonProps = {
  activity: ReplyActivity
  /** Messages of the same snapshot; leave out when they belong to another one. */
  messages?: MessageItem[]
  splitAtIso?: string | null
  totals?: PeriodReplyTotals | null
  onSelectMessage?: (messageId: string) => void
  onOpenMessage?: (messageId: string) => void
}

export function SessionReplyRibbon({
  activity,
  messages,
  splitAtIso,
  totals,
  onSelectMessage,
  onOpenMessage,
}: SessionReplyRibbonProps) {
  const sessions = useMemo(
    () => buildRibbonSessions(messages ?? [], activity.message_outcomes, splitAtIso),
    [messages, activity.message_outcomes, splitAtIso],
  )
  const [hovered, setHovered] = useState<RibbonItem | null>(null)
  const [viewMode, setViewMode] = useState<'auto' | 'messages' | 'days'>('auto')

  if (activity.days.length === 0) return null

  const messageCount = activity.message_outcomes?.length ?? 0
  const byDay =
    sessions === null ||
    viewMode === 'days' ||
    (viewMode === 'auto' && (messageCount > 180 || sessions.length > 12))

  const colTemplate = (sessions ?? [])
    .flatMap((ses, idx, all) => {
      const part = `minmax(24px, ${Math.max(ses.messages.length, 4)}fr)`
      return idx < all.length - 1 ? [part, '58px'] : [part]
    })
    .join(' ')

  const splitDateLabel = splitAtIso ? formatDayRu(splitAtIso) : 'середины архива'
  const periods = totals
    ? ([
        ['early', 'До', totals.before],
        ['late', 'После', totals.after],
      ] as const)
    : []

  return (
    <div className="hx-ribbon-wrap">
      {sessions !== null ? (
        <div className="hx-ribbon-mode-row">
          <div className="hx-seg-inline" role="group" aria-label="Что показывает столбик">
            <button
              type="button"
              className={!byDay ? 'active' : ''}
              aria-pressed={!byDay}
              onClick={() => setViewMode('messages')}
            >
              По репликам
            </button>
            <button
              type="button"
              className={byDay ? 'active' : ''}
              aria-pressed={byDay}
              onClick={() => setViewMode('days')}
            >
              По дням
            </button>
          </div>
        </div>
      ) : null}

      {byDay || sessions === null ? (
        <LargeArchiveFlowChart
          days={activity.days}
          splitAtIso={splitAtIso}
          height={220}
          ariaLabel="Ответы по времени: выберите период"
          onOpenMessage={onOpenMessage}
        />
      ) : (
        <ScrollArea className="hx-rib-scroll" label="Лента реплик">
          <div
            className="hx-rib"
            style={{ gridTemplateColumns: colTemplate }}
            role="group"
            aria-label={`Лента отклика: реплик ${messageCount}, сессий ${sessions.length}`}
          >
            {sessions.map((ses, idx) => (
              <div key={ses.id} style={{ display: 'contents' }}>
                {idx > 0 ? (
                  <div className="hx-rib-gap" aria-hidden="true">
                    <span>{ses.gapDaysBefore} дн.</span>
                  </div>
                ) : null}
                <div className="hx-rib-ses">
                  <div className="hx-rib-ticks">
                    {ses.messages.map((item) => (
                      <button
                        key={item.msg.id}
                        type="button"
                        className={`hx-tick ${item.status}${hovered?.msg.id === item.msg.id ? ' focused' : ''}`}
                        title={item.tooltip}
                        aria-label={item.tooltip}
                        onMouseEnter={() => setHovered(item)}
                        onMouseLeave={() => setHovered(null)}
                        onFocus={() => setHovered(item)}
                        onBlur={() => setHovered(null)}
                        onClick={() => onSelectMessage?.(item.msg.id)}
                      />
                    ))}
                  </div>
                  <div className="hx-rib-meta">
                    <b>{ses.label}</b>
                    <span>{ses.messages.length} репл.</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </ScrollArea>
      )}

      {hovered && !byDay ? (
        <div className="hx-chart-hover-strip hx-quote-strip">
          <b>{hovered.msg.sender_name}</b> · № {hovered.msg.external_id} ·{' '}
          <span>{formatDayRu(hovered.msg.sent_at)}</span> ·{' '}
          <span className="hx-chip">{hovered.stateLabel}</span>
          <p className="hx-quote-strip-text">{hovered.msg.text || '(сообщение без текста)'}</p>
        </div>
      ) : null}

      {periods.length > 0 ? (
        <div className="hx-rib-brackets">
          {periods.map(([tone, word, p]) => {
            const unanswered = p.eligible - p.confirmed - p.unresolved
            return (
              <div key={tone} className={`hx-rib-bracket ${tone}`}>
                <p>
                  <strong className="mono-num">
                    {unanswered.toLocaleString('ru-RU')} из {p.eligible.toLocaleString('ru-RU')}
                  </strong>{' '}
                  <span>
                    без ответа
                    {p.eligible > 0 ? `, это ${Math.round((unanswered / p.eligible) * 100)} %` : ''}
                  </span>
                </p>
                <small>
                  {word} {splitDateLabel}. Ответ есть у {p.confirmed.toLocaleString('ru-RU')},
                  неизвестно {p.unresolved.toLocaleString('ru-RU')}
                </small>
              </div>
            )
          })}
        </div>
      ) : null}

      <div className="hx-key" aria-label="Обозначения ленты откликов">
        <span className="hx-key-item">
          <i className="hx-mk early" aria-hidden="true" />
          <i className="hx-mk" style={{ marginLeft: '-4px' }} aria-hidden="true" />
          Ответ есть: раньше и позже
        </span>
        <span className="hx-key-item">
          <i className="hx-mk absent" aria-hidden="true" /> Ответа нет (провал под линию)
        </span>
        <span className="hx-key-item">
          <i className="hx-mk unknown" aria-hidden="true" /> Неизвестно / без автора
        </span>
      </div>
    </div>
  )
}
