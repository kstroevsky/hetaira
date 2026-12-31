import { useLayoutEffect, useMemo, useRef, useState } from 'react'

import type { MessageItem, ReplyActivity, ReplyActivityState } from '../../api/types'
import { LargeArchiveFlowChart } from '../charts/LargeArchiveFlowChart'
import { QuoteStrip } from './QuoteStrip'
import { ScrollArea } from './ScrollArea'

export type RibbonSession = {
  id: number
  label: string
  gapDaysBefore: number | null
  words: string[]
  messages: Array<{
    msg: MessageItem
    early: boolean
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
  { message_outcomes: outcomes, talk_words: talkWords }: ReplyActivity,
  splitAtIso: string | null | undefined,
): RibbonSession[] | null {
  if (!outcomes) return null
  const wordsByFirst = new Map(talkWords?.map((talk) => [talk.first_message_id, talk.words]))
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
        words: wordsByFirst.get(id) ?? [],
        messages: [],
      })
    }
    prevTs = ts
    const early = splitTs !== null && ts < splitTs
    const status =
      state === 'answered'
        ? early
          ? 'replied-early'
          : 'replied-late'
        : state === 'unanswered'
          ? 'unanswered'
          : 'unknown'
    sessions[sessions.length - 1].messages.push({
      msg,
      early,
      status,
      stateLabel: STATE_LABEL[state],
      tooltip: `#${msg.external_id} · ${msg.sender_name} (${formatDayRu(msg.sent_at)}): ${STATE_LABEL[state]}`,
    })
  }
  return sessions
}

type RibbonItem = RibbonSession['messages'][number]

/** Narrower than this, the numbers under a bracket no longer fit on their lines. */
const MIN_BRACKET_PX = 190

/**
 * Puts the ends of the two brackets under the marks of their periods. Without a usable place for
 * both, the numbers stay two equal columns.
 */
function alignBrackets(rib: HTMLElement, brackets: HTMLElement, earlyCount: number) {
  const marks = rib.querySelectorAll('.hx-tick')
  const last = marks.length - 1
  let columns = ''
  let gap = ''
  if (earlyCount > 0 && earlyCount <= last) {
    const left = rib.getBoundingClientRect().left
    const earlyEnd = marks[earlyCount - 1].getBoundingClientRect().right - left
    const lateStart = marks[earlyCount].getBoundingClientRect().left - left
    const lateWidth = marks[last].getBoundingClientRect().right - left - lateStart
    if (earlyEnd >= MIN_BRACKET_PX && lateWidth >= MIN_BRACKET_PX && lateStart > earlyEnd) {
      columns = `${earlyEnd}px ${lateWidth}px`
      gap = `${lateStart - earlyEnd}px`
    }
  }
  brackets.classList.toggle('aligned', columns !== '')
  brackets.style.gridTemplateColumns = columns
  brackets.style.columnGap = gap
}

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
    () => buildRibbonSessions(messages ?? [], activity, splitAtIso),
    [messages, activity, splitAtIso],
  )
  const [hovered, setHovered] = useState<RibbonItem | null>(null)
  const [viewMode, setViewMode] = useState<'auto' | 'messages' | 'days'>('auto')
  const ribRef = useRef<HTMLDivElement>(null)
  const bracketsRef = useRef<HTMLDivElement>(null)

  const messageCount = activity.message_outcomes?.length ?? 0
  const byDay =
    sessions === null ||
    viewMode === 'days' ||
    (viewMode === 'auto' && (messageCount > 180 || sessions.length > 12))

  const earlyCount = (sessions ?? []).reduce(
    (total, ses) => total + ses.messages.filter((item) => item.early).length,
    0,
  )
  useLayoutEffect(() => {
    const rib = ribRef.current
    const brackets = bracketsRef.current
    if (byDay || !rib || !brackets) return
    const align = () => alignBrackets(rib, brackets, earlyCount)
    align()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(align)
    observer.observe(rib)
    return () => observer.disconnect()
  }, [byDay, earlyCount, sessions, totals])

  if (activity.days.length === 0) return null

  const colTemplate = (sessions ?? [])
    .flatMap((ses, idx, all) => {
      const part = `minmax(24px, ${Math.max(ses.messages.length, 4)}fr)`
      return idx < all.length - 1 ? [part, '58px'] : [part]
    })
    .join(' ')

  const splitDateLabel = splitAtIso ? formatDayRu(splitAtIso) : 'середины архива'
  // A boundary set after the last message of its day leaves that whole day in the earlier period
  const splitDay = splitAtIso?.slice(0, 10)
  const onSplitDay = (sessions ?? [])
    .flatMap((ses) => ses.messages)
    .filter((item) => item.msg.sent_at.slice(0, 10) === splitDay)
  const wholeDayEarly = onSplitDay.length > 0 && onSplitDay.every((item) => item.early)
  const periods = totals
    ? ([
        ['early', wholeDayEarly ? 'По' : 'До', totals.before],
        ['late', 'После', totals.after],
      ] as const)
    : []
  const brackets =
    periods.length > 0 ? (
      <div className="hx-rib-brackets" ref={byDay ? undefined : bracketsRef} key={String(byDay)}>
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
    ) : null
  const hasWords = !byDay && (sessions ?? []).some((ses) => ses.words.length > 0)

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
            ref={ribRef}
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
                    <b>
                      {onSelectMessage ? (
                        <button
                          type="button"
                          aria-label={`Открыть разговор: ${ses.label}`}
                          onClick={() => onSelectMessage(ses.messages[0].msg.id)}
                        >
                          {ses.label}
                        </button>
                      ) : (
                        ses.label
                      )}
                    </b>
                    {ses.words.length > 0 ? (
                      <span className="hx-rib-words">{ses.words.join(', ')}</span>
                    ) : null}
                    <span>{ses.messages.length} репл.</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
          {brackets}
        </ScrollArea>
      )}

      {!byDay ? (
        <QuoteStrip
          floating
          quote={
            hovered && {
              head: (
                <>
                  <b>{hovered.msg.sender_name}</b> · № {hovered.msg.external_id} ·{' '}
                  <span>{formatDayRu(hovered.msg.sent_at)}</span> ·{' '}
                  <span className="hx-chip">{hovered.stateLabel}</span>
                </>
              ),
              text: hovered.msg.text,
            }
          }
        />
      ) : (
        brackets
      )}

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
        {!byDay ? (
          <span className="hx-key-hint">
            <span className="hx-hint-mouse">
              Наведите на черту, чтобы прочитать реплику; нажмите, чтобы открыть
            </span>
            <span className="hx-hint-touch">Нажмите на дату, чтобы открыть разговор</span>
          </span>
        ) : null}
        {hasWords ? (
          <span className="hx-rib-words-note">
            Слова под датой звучат в этом разговоре чаще, чем в других. Это подсказка, а не тема.
          </span>
        ) : null}
      </div>
    </div>
  )
}
