import type { ComparisonArtifactRead, KitagawaStratumDetail } from '../api/types'
import { unitSquares } from './charts/unitSquares'
import { UnitSquares } from './ui/EpistemicMarks'
import { intRu, pctFixedRu, ppRu } from './ui/formatRu'

type Counts = { eligible: number; confirmed: number; unresolved: number }
type Group = { key: string; label: string; before: Counts | null; after: Counts | null }

/** Below this a shift is shown as none: it would not be visible on the bar either. */
const NEAR_ZERO = 0.5

function readGroups({ before_strata, after_strata }: ComparisonArtifactRead['slices']): Group[] {
  const groups = new Map<string, Group>()
  const read = (rows: Array<Record<string, unknown>>, side: 'before' | 'after') => {
    for (const row of rows) {
      const key = String(row.stratum_key ?? '')
      const group = groups.get(key) ?? {
        key,
        label: String(row.label ?? key),
        before: null,
        after: null,
      }
      group[side] = {
        eligible: Number(row.eligible ?? 0),
        confirmed: Number(row.confirmed ?? 0),
        unresolved: Number(row.unresolved ?? 0),
      }
      groups.set(key, group)
    }
  }
  read(before_strata ?? [], 'before')
  read(after_strata ?? [], 'after')
  return [...groups.values()]
}

const parts = (c: Counts) => [c.confirmed, c.unresolved, c.eligible - c.confirmed - c.unresolved]

function groupsTitle(strata: KitagawaStratumDetail[]): string {
  const up = strata.filter((s) => s.rate_diff_pp >= NEAR_ZERO).length
  const down = strata.filter((s) => s.rate_diff_pp <= -NEAR_ZERO).length
  const where = strata.length === 1 ? '' : ' во всех группах'
  if (strata.length > 0 && up === strata.length) return `Доля выросла${where}`
  if (strata.length > 0 && down === strata.length) return `Доля снизилась${where}`
  if (up === 0 && down === 0) return 'Доля почти не изменилась'
  return 'В разных группах доля изменилась по-разному'
}

type Reason = {
  question: string
  detail?: string
  answer: string
  text: string
  low: number
  high: number
  range?: boolean
}

function Reasons({ rows }: { rows: Reason[] }) {
  const min = Math.min(0, ...rows.map((row) => row.low))
  const max = Math.max(0, ...rows.map((row) => row.high))
  const span = Math.max(max - min, 1)
  const at = (value: number) => ((value - min) / span) * 100
  const bar = (from: number, to: number, className?: string) => (
    <i className={className} style={{ left: `${at(from)}%`, width: `${at(to) - at(from)}%` }} />
  )
  return (
    <ol className="cf-asks">
      {rows.map((row) => {
        const flat = !row.range && Math.abs(row.high + row.low) < NEAR_ZERO
        return (
          <li key={row.question}>
            <div>
              <b>{row.question}</b>
              {row.detail ? <span>{row.detail}</span> : null}
            </div>
            <strong>{row.answer}</strong>
            <div className="cf-scale">
              <span>{row.text}</span>
              <div aria-hidden="true">
                <s style={{ left: `${at(0)}%` }} />
                {flat ? (
                  <i className="none" style={{ left: `${at(0)}%` }} />
                ) : row.range ? (
                  <>
                    {row.low > 0 ? bar(0, row.low) : row.high < 0 ? bar(row.high, 0) : null}
                    {bar(row.low, row.high, 'unknown')}
                  </>
                ) : (
                  bar(row.low, row.high)
                )}
              </div>
            </div>
          </li>
        )
      })}
    </ol>
  )
}

/** One square per case, then the three reasons a difference of averages may be false. */
export function ComparisonFigure({ comparison }: { comparison: ComparisonArtifactRead }) {
  const { computed_result: result, slices, unit } = comparison
  if (result.status === 'unavailable') {
    return (
      <section className="cl-compare" aria-label="Количественное сравнение и разложение">
        <h4>{comparison.question}</h4>
        <p className="ov-note">Сравнение недоступно ({result.reason}).</p>
      </section>
    )
  }

  const kit = result.kitagawa_decomposition
  const bounds = result.missingness_bounds
  const strata = kit?.common_strata ?? []
  const groups = readGroups(slices)
  const cells = groups.flatMap((group) => [group.before, group.after])
  const scaled = unitSquares(
    cells.flatMap((cell) => (cell ? parts(cell) : [0, 0, 0])),
    160,
  )
  const total = result.total_change_pp ?? 0
  const within = kit?.within_context_change_pp ?? 0
  const composition = kit?.composition_change_pp ?? 0
  const cases = cells.reduce((sum, cell) => sum + (cell?.eligible ?? 0), 0)
  const moved = [...strata].sort(
    (a, b) =>
      Math.abs(b.weight_after_pp - b.weight_before_pp) -
      Math.abs(a.weight_after_pp - a.weight_before_pp),
  )[0]

  const cell = (counts: Counts | null, index: number, early: boolean) => {
    if (!counts) return <span className="ov-note">нет данных</span>
    const [yes, unknown, no] = scaled.squares.slice(index * 3, index * 3 + 3)
    const text = `${intRu(counts.confirmed)} из ${intRu(counts.eligible)}`
    const doubt = counts.unresolved > 0 ? `, неизвестно ${intRu(counts.unresolved)}` : ''
    return (
      <div className="cf-cell">
        <span>
          <b>{text}</b>
          {doubt}
        </span>
        <UnitSquares
          early={early}
          label={`Подтверждено ${text}${doubt}`}
          items={[
            ...Array.from({ length: yes }, () => ({ kind: 'solid' as const })),
            ...Array.from({ length: unknown }, () => ({ kind: 'hatched' as const })),
            ...Array.from({ length: no }, () => ({ kind: 'hollow' as const })),
          ]}
        />
      </div>
    )
  }

  const reasons: Reason[] = []
  if (kit?.status === 'available') {
    reasons.push(
      {
        question: 'Изменилась ли доля внутри одинаковых групп?',
        detail: 'Каждую группу сравнили с ней же.',
        answer:
          Math.abs(within) < NEAR_ZERO ? 'Почти нет' : within > 0 ? 'Да, выросла' : 'Да, снизилась',
        text: ppRu(within),
        low: Math.min(0, within),
        high: Math.max(0, within),
      },
      {
        question: 'Или просто сменился состав?',
        detail: moved
          ? `Группа «${moved.label}»: было ${pctFixedRu(moved.weight_before_pp)} случаев, стало ${pctFixedRu(moved.weight_after_pp)}.`
          : undefined,
        answer:
          Math.abs(composition) < NEAR_ZERO
            ? 'Почти нет'
            : kit.direction_reversal
              ? 'Да, состав перевесил'
              : composition > 0 === total > 0
                ? Math.abs(within) < NEAR_ZERO
                  ? 'Да'
                  : 'Частично'
                : 'Нет, состав мешал сдвигу',
        text: ppRu(composition),
        low: Math.min(0, composition),
        high: Math.max(0, composition),
      },
    )
  }
  if (bounds) {
    const unknown = bounds.decisive_unresolved_count
    reasons.push({
      question: 'А если неизвестные случаи сложатся хуже всего?',
      detail:
        unknown === 0
          ? 'Неизвестных случаев нет.'
          : cases > 0
            ? `Таких случаев ${intRu(unknown)} из ${intRu(cases)}.`
            : `Таких случаев ${intRu(unknown)}.`,
      answer: bounds.direction_ambiguous
        ? 'Направление не доказано'
        : unknown === 0
          ? 'Ничего не меняется'
          : bounds.diff_lower_pp > 0
            ? 'Рост остаётся'
            : 'Спад остаётся',
      text: `от ${ppRu(bounds.diff_lower_pp, false)} до ${ppRu(bounds.diff_upper_pp)}`,
      low: bounds.diff_lower_pp,
      high: bounds.diff_upper_pp,
      range: true,
    })
  }

  const dropped = [...(kit?.dropped_before_strata ?? []), ...(kit?.dropped_after_strata ?? [])]
  const labelOf = (key: string) => groups.find((group) => group.key === key)?.label ?? key
  return (
    <section className="cl-compare" aria-label="Количественное сравнение и разложение">
      <h4>{comparison.question}</h4>
      {groups.length > 0 ? (
        <>
          <p className="ov-note">
            {strata.length > 0 ? `${groupsTitle(strata)}. ` : ''}
            {scaled.perSquare > 1
              ? `Один квадрат — примерно ${intRu(scaled.perSquare)} случаев`
              : 'Один квадрат — один случай'}
            {unit ? ` (${unit})` : ''}. Закрашен — подтверждён, штриховка — неизвестно.
          </p>
          <div className="cf-groups">
            <span className="cf-corner" />
            <b>{slices.before_label}</b>
            <b>{slices.after_label}</b>
            {groups.map((group, index) => (
              <div key={group.key} className="cf-row">
                <b>{group.label}</b>
                {cell(group.before, index * 2, true)}
                {cell(group.after, index * 2 + 1, false)}
              </div>
            ))}
          </div>
        </>
      ) : null}
      <p className="cf-total">
        Вместе: {pctFixedRu(result.pooled_before_pp)} → {pctFixedRu(result.pooled_after_pp)}, разница{' '}
        <b>{ppRu(total)}</b>
      </p>
      {reasons.length > 0 ? (
        <>
          <h4>
            {Math.abs(total) < NEAR_ZERO
              ? 'Что может скрывать ровный итог'
              : `Можно ли верить ${total > 0 ? 'росту' : 'спаду'} на ${ppRu(Math.abs(total)).slice(1)}`}
          </h4>
          <Reasons rows={reasons} />
        </>
      ) : null}
      {kit && kit.status !== 'available' ? (
        <p className="ov-note">Общих групп нет, поэтому причины сдвига не разделить.</p>
      ) : null}
      {dropped.length > 0 ? (
        <p className="ov-note">
          В разложение не вошли: {dropped.map(labelOf).join(', ')}. Такие группы есть только в одном
          из периодов.
        </p>
      ) : null}
      {comparison.limitations.map((limitation) => (
        <p className="ov-note" key={limitation}>
          {limitation}
        </p>
      ))}
    </section>
  )
}
