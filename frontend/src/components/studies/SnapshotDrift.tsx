import { ArrowRight } from 'lucide-react'
import type { CSSProperties } from 'react'

import type { GroupPortraitResponse, MessageItem } from '../../api/types'
import { DotCiForestChart } from '../charts/D3ScientificCharts'
import { archiveTalks } from '../search/archiveTalks'
import { countRu, dayRu, intRu, pctFixedRu, ppRu } from '../ui/formatRu'
import { ScrollArea } from '../ui/ScrollArea'

/** More bars than this cannot be told apart, so the two snapshots are then shown as totals. */
const MAX_BARS = 400
const MAX_TALKS = 12
/** Up to this many conversations fit a phone without scrolling. */
const MAX_TALKS_PHONE = 5

type Bar = 'same' | 'unknown' | 'added' | 'edited' | 'absent'

function Ribbon({
  talks,
  bar,
  count,
  label,
}: {
  talks: ReturnType<typeof archiveTalks<MessageItem>>
  bar: (id: string) => Bar
  count: (ids: string[]) => string
  label: string
}) {
  const columns = (gap: string, min: (length: number) => number) =>
    talks
      .map(({ messages: { length } }) => `minmax(${min(length)}px, ${Math.max(length, 4)}fr)`)
      .join(` ${gap} `)
  const wide = columns('52px', (length) => Math.max(72, length * 4))
  return (
    <ScrollArea className="lg-scroll" label={label}>
      <div
        className="lg-talks st-ribbon"
        role="img"
        aria-label={label}
        style={
          {
            '--wide': wide,
            '--narrow': talks.length <= MAX_TALKS_PHONE ? columns('8px', () => 48) : wide,
          } as CSSProperties
        }
        data-fits={talks.length <= MAX_TALKS_PHONE || undefined}
      >
        {talks.map((talk, index) => [
          index ? (
            <span key={`gap-${talk.from}`} className="lg-gap">
              {talk.gapDays} дн.
            </span>
          ) : null,
          <div key={talk.from}>
            <div className="lg-bars">
              {talk.messages.map((message) => (
                <i key={message.id} className={bar(message.id)} />
              ))}
            </div>
            <b>{dayRu(talk.from)}</b>
            <span>{count(talk.messages.map((message) => message.id))}</span>
          </div>,
        ])}
      </div>
    </ScrollArea>
  )
}

/** What the archive gained after the study was pinned. */
export function AddedMessagesFigure({
  pinned,
  latest,
  latestMessages,
  editedIds,
}: {
  pinned: GroupPortraitResponse
  latest: GroupPortraitResponse
  latestMessages?: MessageItem[]
  editedIds: string[]
}) {
  const before = pinned.reply_activity?.message_outcomes
  const after = latest.reply_activity?.message_outcomes
  const old = new Map(before?.map((row) => [row.message_id, row.state]))
  const now = new Map(after?.map((row) => [row.message_id, row.state]))
  const talks = before && after && latestMessages ? archiveTalks(latestMessages) : []
  const drawn =
    latestMessages !== undefined &&
    talks.length > 0 &&
    talks.length <= MAX_TALKS &&
    latestMessages.length <= MAX_BARS

  const pinnedTotal = pinned.coverage.total_messages
  const latestTotal = latest.coverage.total_messages
  const exact = Boolean(before && after)
  const added = exact ? [...now.keys()].filter((id) => !old.has(id)).length : null
  const removed = exact ? [...old.keys()].filter((id) => !now.has(id)).length : 0
  const edited = new Set(editedIds)
  const editedNumbers = (latestMessages ?? [])
    .filter((message) => edited.has(message.id))
    .map((message) => `№ ${message.external_id}`)
  const replies = (n: number) => countRu(n, 'реплика', 'реплики', 'реплик')
  const delta = latestTotal - pinnedTotal

  const heading = (portrait: GroupPortraitResponse, current: boolean) => (
    <div className="st-snap">
      <b>{portrait.snapshot_id.slice(0, 8)}</b>
      <span className={current ? 'vw-chip acc' : 'vw-chip past'}>
        {current ? 'текущий' : 'закреплён'}
      </span>
      <span>{replies(portrait.coverage.total_messages)}</span>
    </div>
  )

  return (
    <section className="st-fig" aria-label="Что добавилось после закреплённого снимка">
      <header>
        <h2>
          {added === null
            ? delta === 0
              ? 'Число реплик в снимках одинаковое'
              : `В новом снимке реплик ${delta > 0 ? 'больше' : 'меньше'} на ${intRu(Math.abs(delta))}`
            : added === 0
              ? 'Новых реплик после закрепления нет'
              : `После закрепления добавилось: ${replies(added)}`}
        </h2>
        <p>
          Старый снимок не переписан: новый лежит рядом.
          {removed > 0 ? ` ${replies(removed)} из закреплённого снимка в новом нет.` : ''}
        </p>
      </header>
      {drawn ? (
        <>
          <div>
            {heading(pinned, false)}
            <Ribbon
              talks={talks}
              label={`Закреплённый снимок: ${replies(pinnedTotal)}`}
              bar={(id) => {
                const state = old.get(id)
                if (state === undefined) return 'absent'
                return state === 'unresolved_sender' ? 'unknown' : 'same'
              }}
              count={(ids) => {
                const n = ids.filter((id) => old.has(id)).length
                return n === 0 ? 'ещё не было' : replies(n)
              }}
            />
          </div>
          <div>
            {heading(latest, true)}
            <Ribbon
              talks={talks}
              label={`Текущий снимок: ${replies(latestTotal)}, добавлено ${added ?? 0}`}
              bar={(id) =>
                !old.has(id)
                  ? 'added'
                  : edited.has(id)
                    ? 'edited'
                    : now.get(id) === 'unresolved_sender'
                      ? 'unknown'
                      : 'same'
              }
              count={(ids) => replies(ids.length)}
            />
          </div>
          <div className="hx-key">
            {added ? (
              <>
                <span className="hx-key-item">
                  <i className="hx-mk" aria-hidden="true" /> Добавлено: {intRu(added)}
                </span>
                <span className="hx-key-item">
                  <i className="hx-mk provisional" aria-hidden="true" /> Ещё не было
                </span>
              </>
            ) : null}
            {editedNumbers.length > 0 ? (
              <span className="hx-key-item">
                <i className="hx-mk ink" aria-hidden="true" /> Доказательства, текст которых
                изменился: {editedNumbers.join(', ')}
              </span>
            ) : null}
            {[...old.values(), ...now.values()].includes('unresolved_sender') ? (
              <span className="hx-key-item">
                <i className="hx-mk unknown" aria-hidden="true" /> Автор неизвестен
              </span>
            ) : null}
          </div>
        </>
      ) : (
        <div className="st-totals">
          {([pinned, latest] as const).map((portrait, index) => (
            <div key={portrait.snapshot_id}>
              {heading(portrait, index === 1)}
              <span
                className={index === 1 ? 'st-total now' : 'st-total'}
                style={{
                  width: `${(portrait.coverage.total_messages / Math.max(pinnedTotal, latestTotal, 1)) * 100}%`,
                }}
              />
            </div>
          ))}
        </div>
      )}
    </section>
  )
}

/** The same measure counted on both snapshots, with the bounds left by unknown replies. */
export function ShiftFigure({
  pinned,
  latest,
  onOpenGuide,
}: {
  pinned: GroupPortraitResponse
  latest: GroupPortraitResponse
  onOpenGuide?: () => void
}) {
  const rows = [pinned, latest].flatMap((portrait, index) => {
    const result = portrait.period_comparison.all_participants?.result
    const bounds = result?.missingness_bounds
    if (!portrait.period_comparison.available || result?.total_change_pp == null || !bounds) return []
    return [
      {
        id: portrait.snapshot_id,
        label: `${portrait.snapshot_id.slice(0, 8)}, ${index ? 'текущий' : 'закреплён'}`,
        sublabel: `${pctFixedRu(result.pooled_before_pp)} → ${pctFixedRu(result.pooled_after_pp)}`,
        value: result.total_change_pp,
        low: bounds.diff_lower_pp,
        high: bounds.diff_upper_pp,
        valueText: ppRu(result.total_change_pp),
        tone: index ? ('accent' as const) : ('muted' as const),
      },
    ]
  })
  if (rows.length < 2) return null

  const low = Math.max(...rows.map((row) => row.low))
  const high = Math.min(...rows.map((row) => row.high))
  const overlap = low <= high
  const sameSplit = pinned.period_comparison.split_at === latest.period_comparison.split_at
  return (
    <section className="st-fig" aria-label="Сдвиг доли ответов в двух снимках">
      <header>
        <h2>
          {overlap ? 'Сдвиги в двух снимках не различить' : 'Сдвиги в двух снимках не совпадают'}
        </h2>
        {onOpenGuide ? (
          <button type="button" className="ov-link" onClick={onOpenGuide}>
            Как сравнивать снимки
            <ArrowRight aria-hidden="true" size={15} />
          </button>
        ) : null}
        <p>
          Доля реплик всей группы, на которые ответили: ранний период → поздний.
          {sameSplit
            ? ''
            : ' Граница периодов в снимках разная, поэтому это не одно число, измеренное дважды.'}
        </p>
      </header>
      <DotCiForestChart rows={rows} ariaLabel="Сдвиг доли ответов, процентные пункты" />
      <p className="ov-note">
        {overlap
          ? `Границы пересекаются: от ${ppRu(low, false)} до ${ppRu(high)} подходит обоим снимкам. Говорить о перемене нельзя.`
          : 'Границы учитывают только реплики с неизвестным ответом. Случайные колебания в них не входят, поэтому сама по себе разница ещё не доказывает перемену.'}
      </p>
    </section>
  )
}
