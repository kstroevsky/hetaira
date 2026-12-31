import type {
  EvidenceBasketItem,
  ParticipantSliceCompareResponse,
  ParticipantSliceSummary,
  PortraitTurnCard,
} from '../api/types'
import { CollapsibleFold, RangeBar, UnitSquares } from './ui/EpistemicMarks'
import { countRu, dateRu, pctRangeRu, ppRu } from './ui/formatRu'
import { QuoteItem } from './ui/ReadingKit'

function turnToBasketItem(
  turn: PortraitTurnCard,
  role: EvidenceBasketItem['role'],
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

export function TurnQuotes({
  turns,
  role,
  onOpen,
  onPin,
}: {
  turns: PortraitTurnCard[]
  role: EvidenceBasketItem['role']
  onOpen: (turn: PortraitTurnCard) => void
  onPin?: (item: EvidenceBasketItem) => void
}) {
  return (
    <ul className="vw-quotes">
      {turns.map((turn) => (
        <QuoteItem
          key={turn.message_id}
          name={turn.sender_name}
          meta={dateRu(turn.sent_at)}
          text={turn.excerpt}
          note={turn.role_note}
          onOpen={() => onOpen(turn)}
          pins={
            onPin
              ? [
                  {
                    label: role === 'exception' ? 'В исключения' : 'В доказательства',
                    onPin: () => onPin(turnToBasketItem(turn, role)),
                  },
                ]
              : []
          }
        />
      ))}
    </ul>
  )
}

/** Above this many messages one square per message stops being countable. */
const MAX_UNITS = 60

function Slice({
  slice,
  onOpenTurn,
  onPin,
}: {
  slice: ParticipantSliceSummary
  onOpenTurn: (turn: PortraitTurnCard) => void
  onPin?: (item: EvidenceBasketItem) => void
}) {
  const n = slice.eligible_messages
  const answered = slice.confirmed_replied_to
  const unknown = slice.unresolved_replied_to
  const low = slice.reply_rate_confirmed
  const high = unknown > 0 ? slice.reply_rate_upper_bound : low
  const align = slice.expressed_alignment
  const label = `${slice.label}: ответ получили ${answered} из ${n}, неизвестно ${unknown}`
  const examples = slice.representative_turns.length + slice.complicating_turns.length
  return (
    <div className="vw-slice">
      <header>
        <b>{slice.label}</b>
        {slice.sparse_warning && n > 0 ? (
          <span className="vw-chip warn">
            Разреженный срез: {countRu(n, 'реплика', 'реплики', 'реплик')}
          </span>
        ) : null}
        <strong>
          {low === null ? 'нет данных' : pctRangeRu(low * 100, high === null ? null : high * 100)}
        </strong>
      </header>
      {n === 0 ? null : n <= MAX_UNITS ? (
        <UnitSquares
          label={label}
          items={Array.from({ length: n }, (_, i) => ({
            kind: i < answered ? 'solid' : i < answered + unknown ? 'hatched' : 'hollow',
          }))}
        />
      ) : (
        <RangeBar value={low ?? 0} upperBound={high ?? undefined} label={label} />
      )}
      <p className="ov-note">
        {n === 0
          ? 'Здесь нет ни одной реплики.'
          : [
              countRu(n, 'реплика', 'реплики', 'реплик'),
              slice.median_chars !== null
                ? `обычная длина ${countRu(slice.median_chars, 'символ', 'символа', 'символов')}`
                : '',
              align.available && align.agreeing_count > 0 ? `согласие ${align.agreeing_count}` : '',
              align.available && align.disagreeing_count > 0
                ? `несогласие ${align.disagreeing_count}`
                : '',
              align.available && align.uncertain_or_repair_count > 0
                ? `уточнение ${align.uncertain_or_repair_count}`
                : '',
              align.available ? '' : 'согласие ещё не считали',
            ]
              .filter(Boolean)
              .join(', ')}
      </p>
      {examples > 0 ? (
        <details className="vw-more">
          <summary>{countRu(examples, 'пример', 'примера', 'примеров')} из этого среза</summary>
          <TurnQuotes
            turns={slice.representative_turns}
            role="support"
            onOpen={onOpenTurn}
            onPin={onPin}
          />
          <TurnQuotes
            turns={slice.complicating_turns}
            role="exception"
            onOpen={onOpenTurn}
            onPin={onPin}
          />
        </details>
      ) : null}
    </div>
  )
}

function ShiftAxis({
  value,
  low,
  high,
}: {
  value: number
  low: number | null
  high: number | null
}) {
  const reach = Math.max(10, ...[value, low, high].map((v) => Math.abs(v ?? 0))) * 1.15
  const at = (v: number) => 50 + (v / reach) * 50
  const banded = low !== null && high !== null && Math.abs(high - low) >= 0.05
  return (
    <div>
      <div
        className="vw-shift"
        role="img"
        aria-label={`Разница ${ppRu(value)}${banded ? `, с учётом неизвестных ответов от ${ppRu(low)} до ${ppRu(high)}` : ''}`}
      >
        <i className="zero" style={{ left: '50%' }} />
        {banded ? (
          <i className="band" style={{ left: `${at(low)}%`, width: `${at(high) - at(low)}%` }} />
        ) : null}
        <i className="dot" style={{ left: `${at(value)}%` }} />
      </div>
      <div className="vw-axis" aria-hidden="true">
        <span>ниже</span>
        <span>поровну</span>
        <span>выше</span>
      </div>
    </div>
  )
}

export function ParticipantSliceComparison({
  compare,
  onOpenTurn,
  onPin,
}: {
  compare: ParticipantSliceCompareResponse
  onOpenTurn: (turn: PortraitTurnCard) => void
  onPin?: (item: EvidenceBasketItem) => void
}) {
  const result = compare.comparison_available ? compare.reply_rate_comparison?.result : undefined
  const change = result?.total_change_pp ?? null
  const bounds = result?.missingness_bounds ?? null
  const within =
    result?.kitagawa_decomposition.status === 'available'
      ? result.kitagawa_decomposition.within_context_change_pp
      : null
  return (
    <div className="vw-wide">
      <div>
        <Slice slice={compare.slice_a} onOpenTurn={onOpenTurn} onPin={onPin} />
        <Slice slice={compare.slice_b} onOpenTurn={onOpenTurn} onPin={onPin} />
        <div className="hx-key">
          <span className="hx-key-item">
            <i className="hx-mk" aria-hidden="true" /> Получила ответ
          </span>
          <span className="hx-key-item">
            <i className="hx-mk unknown" aria-hidden="true" /> Неизвестно
          </span>
          <span className="hx-key-item">
            <i className="hx-mk absent" aria-hidden="true" /> Ответа нет
          </span>
        </div>
      </div>
      <div>
        <h3>Разница</h3>
        {change === null ? (
          <p className="ov-note" role="status">
            {compare.comparison_unavailable_reason ?? 'Количественное сравнение срезов недоступно.'}
          </p>
        ) : (
          <>
            <p className="ov-note">
              «{compare.slice_b.label}» минус «{compare.slice_a.label}»
            </p>
            <p className="vw-big">{ppRu(change)}</p>
            <ShiftAxis
              value={change}
              low={bounds?.diff_lower_pp ?? null}
              high={bounds?.diff_upper_pp ?? null}
            />
            {bounds && Math.abs(bounds.diff_upper_pp - bounds.diff_lower_pp) >= 0.05 ? (
              <p className="ov-note">
                Штриховка: где разница может быть на самом деле, если узнать все неизвестные
                ответы. От {ppRu(bounds.diff_lower_pp)} до {ppRu(bounds.diff_upper_pp)}
              </p>
            ) : null}
            {within !== null ? (
              <p className="ov-note">Среди реплик сопоставимой длины: {ppRu(within)}</p>
            ) : null}
          </>
        )}
        {compare.caveats.length > 0 ? (
          <CollapsibleFold title="Ограничения">
            {compare.caveats.map((caveat) => (
              <p className="ov-note" key={caveat}>
                {caveat}
              </p>
            ))}
          </CollapsibleFold>
        ) : null}
      </div>
    </div>
  )
}
