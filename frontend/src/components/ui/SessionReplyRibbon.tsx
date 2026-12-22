import { useMemo } from 'react'

import type { MessageItem } from '../../api/types'

export type RibbonSession = {
  id: number
  label: string
  dateShort: string
  gapDaysBefore: number | null
  messages: Array<{
    msg: MessageItem
    status: 'replied-early' | 'replied-late' | 'unanswered' | 'unknown'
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
  return `${d.getDate()} ${MONTH_RU[d.getMonth()]}`
}

export function buildRibbonSessions(
  messages: MessageItem[],
  splitAtIso: string | null | undefined,
  censorWindowHours = 24,
): {
  sessions: RibbonSession[]
  early: { total: number; replied: number; unanswered: number; unknown: number }
  late: { total: number; replied: number; unanswered: number; unknown: number }
} {
  if (messages.length === 0) {
    return {
      sessions: [],
      early: { total: 0, replied: 0, unanswered: 0, unknown: 0 },
      late: { total: 0, replied: 0, unanswered: 0, unknown: 0 },
    }
  }

  const sorted = [...messages].sort(
    (a, b) => new Date(a.sent_at).getTime() - new Date(b.sent_at).getTime(),
  )
  const lastTs = new Date(sorted[sorted.length - 1].sent_at).getTime()
  const censorCutoff = lastTs - censorWindowHours * 60 * 60 * 1000

  const splitTs = splitAtIso
    ? new Date(splitAtIso).getTime()
    : new Date(sorted[Math.floor(sorted.length / 2)].sent_at).getTime()

  const early = { total: 0, replied: 0, unanswered: 0, unknown: 0 }
  const late = { total: 0, replied: 0, unanswered: 0, unknown: 0 }
  const sessions: RibbonSession[] = []

  let prevTs: number | null = null
  for (const msg of sorted) {
    const ts = new Date(msg.sent_at).getTime()
    const isNewSession = prevTs === null || ts - prevTs > SESSION_GAP_MS
    if (isNewSession) {
      const gapDays =
        prevTs !== null ? Math.max(1, Math.round((ts - prevTs) / (24 * 60 * 60 * 1000))) : null
      sessions.push({
        id: sessions.length + 1,
        label: formatDayRu(msg.sent_at),
        dateShort: msg.sent_at.slice(0, 10),
        gapDaysBefore: gapDays,
        messages: [],
      })
    }
    prevTs = ts

    const isLate = ts >= splitTs
    const bucket = isLate ? late : early
    let status: 'replied-early' | 'replied-late' | 'unanswered' | 'unknown'
    let statusLabel: string

    if (!msg.sender_id) {
      status = 'unknown'
      statusLabel = 'Автор неизвестен — в расчёт не входит'
    } else if (msg.reply_count > 0) {
      status = isLate ? 'replied-late' : 'replied-early'
      statusLabel = `Ответ есть (${msg.reply_count})`
      bucket.total += 1
      bucket.replied += 1
    } else if (ts >= censorCutoff && msg === sorted[sorted.length - 1]) {
      status = 'unknown'
      statusLabel = 'Неизвестно (край снимка, правостороннее цензурирование)'
      bucket.total += 1
      bucket.unknown += 1
    } else {
      status = 'unanswered'
      statusLabel = 'Явного ответа нет'
      bucket.total += 1
      bucket.unanswered += 1
    }

    sessions[sessions.length - 1].messages.push({
      msg,
      status,
      tooltip: `#${msg.external_id} · ${msg.sender_name} (${formatDayRu(msg.sent_at)}): ${statusLabel}`,
    })
  }

  return { sessions, early, late }
}

type SessionReplyRibbonProps = {
  messages: MessageItem[]
  splitAtIso?: string | null
  censorWindowHours?: number
  onSelectMessage?: (messageId: string) => void
}

export function SessionReplyRibbon({
  messages,
  splitAtIso,
  censorWindowHours = 24,
  onSelectMessage,
}: SessionReplyRibbonProps) {
  const { sessions, early, late } = useMemo(
    () => buildRibbonSessions(messages, splitAtIso, censorWindowHours),
    [messages, splitAtIso, censorWindowHours],
  )

  if (sessions.length === 0) return null

  // For very large snapshots (>300 messages), downsample visual strokes cleanly while keeping session proportions
  const colTemplate = sessions
    .flatMap((ses, idx) => {
      const part = `minmax(24px, ${Math.max(ses.messages.length, 4)}fr)`
      return idx < sessions.length - 1 ? [part, '58px'] : [part]
    })
    .join(' ')

  const splitDateLabel = splitAtIso ? formatDayRu(splitAtIso) : 'середины архива'
  const earlyNoPct = early.total > 0 ? Math.round((early.unanswered / early.total) * 100) : 0
  const lateNoPct = late.total > 0 ? Math.round((late.unanswered / late.total) * 100) : 0

  return (
    <div className="hx-ribbon-wrap">
      <div
        className="hx-rib"
        style={{ gridTemplateColumns: colTemplate }}
        role="img"
        aria-label={`Лента отклика по ${sessions.length} сессиям и ${messages.length} репликам`}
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
                {ses.messages.slice(0, 120).map(({ msg, status, tooltip }) => (
                  <button
                    key={msg.id}
                    type="button"
                    className={`hx-tick ${status}`}
                    title={tooltip}
                    aria-label={tooltip}
                    onClick={() => onSelectMessage?.(msg.id)}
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

      {early.total > 0 && late.total > 0 ? (
        <div className="hx-rib-brackets">
          <div className="hx-rib-bracket early">
            <p>
              <strong className="mono-num">
                {early.unanswered} из {early.total}
              </strong>{' '}
              <span>без ответа, это {earlyNoPct} %</span>
            </p>
            <small>
              До {splitDateLabel}. Ответ есть у {early.replied}, неизвестно {early.unknown}
            </small>
          </div>
          <div className="hx-rib-bracket late">
            <p>
              <strong className="mono-num">
                {late.unanswered} из {late.total}
              </strong>{' '}
              <span>без ответа, это {lateNoPct} %</span>
            </p>
            <small>
              После {splitDateLabel}. Ответ есть у {late.replied}, неизвестно {late.unknown}
            </small>
          </div>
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
