import { CircleHelp, Play } from 'lucide-react'
import { useContext, type ReactNode } from 'react'

import type { ValidityReport } from '../../api/types'
import { ArtifactDetails } from '../ArtifactDetails'
import { GhostPreviewSvg, type GhostKind } from '../charts/MethodChrome'
import { dateRu } from './formatRu'
import { OpenGuideContext } from './openGuide'
import type { MoreList } from './useMore'
import { SkeletonDetail } from './Skeleton'
import { ScrollArea } from './ScrollArea'

export function MethodPage({
  label,
  title,
  lead,
  action,
  children,
}: {
  label: string
  title: string
  lead: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <main className="vw-page mt-page" aria-label={label}>
      <div className="vw-main">
        <header className="vw-head">
          <div>
            <h1>{title}</h1>
            <p className="vw-lead">{lead}</p>
          </div>
          {action}
        </header>
        {children}
      </div>
    </main>
  )
}

export function RunButton({
  pending,
  blocked,
  onRun,
  children,
  pendingLabel = 'Считаем…',
  primary = false,
}: {
  pending: boolean
  blocked?: boolean
  onRun: () => void
  children: ReactNode
  pendingLabel?: string
  primary?: boolean
}) {
  return (
    <button
      type="button"
      className={`vw-btn${primary ? ' primary' : ''}`}
      onClick={onRun}
      disabled={pending || blocked}
    >
      <Play size={15} aria-hidden="true" /> {pending ? pendingLabel : children}
    </button>
  )
}

export function MethodError({ error }: { error: Error | null }) {
  return error ? (
    <p className="mt-error" role="alert">
      Расчёт не выполнен: {error.message}
    </p>
  ) : null
}

export function MethodFigure({
  title,
  sub,
  cap,
  children,
}: {
  title: ReactNode
  sub?: ReactNode
  cap?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="hx-fig">
      <header>
        <h2>{title}</h2>
        {sub ? <p>{sub}</p> : null}
      </header>
      {children}
      {cap ? <p className="hx-cap">{cap}</p> : null}
    </section>
  )
}

export function MethodSection({
  title,
  sub,
  rule = true,
  children,
}: {
  title: ReactNode
  sub?: ReactNode
  rule?: boolean
  children: ReactNode
}) {
  return (
    <section className={`ov-sec${rule ? ' vw-rule' : ''}`}>
      <header>
        <h2>{title}</h2>
        {sub ? <p className="ov-note">{sub}</p> : null}
      </header>
      {children}
    </section>
  )
}

/** Hatched: the value is not known, which is different from zero. */
export function NotAvailable({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mt-unknown">
      <div>
        <h3>{title}</h3>
        <p>{children}</p>
      </div>
    </div>
  )
}

export function Fold({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <details className="vw-more">
      <summary>{title}</summary>
      <div className="mt-fold">{children}</div>
    </details>
  )
}

export function MoreButton({ list }: { list: MoreList }) {
  return list.next ? (
    <button type="button" className="vw-btn sm" onClick={list.showMore}>
      {list.next === list.rest ? `Показать остальные: ${list.rest}` : `Показать ещё ${list.next} из ${list.rest}`}
    </button>
  ) : null
}

export function MethodTable({
  head,
  rows,
  numeric = [],
  minWidth = 520,
}: {
  head: string[]
  rows: Array<{ key: string; cells: ReactNode[] }>
  /** Indexes of number columns. */
  numeric?: number[]
  minWidth?: number
}) {
  const cls = (index: number) => (numeric.includes(index) ? 'num' : undefined)
  return (
    <ScrollArea className="ov-table-wrap" label={`Таблица: ${head[0].toLowerCase()} и ещё ${head.length - 1}`}>
      <table className={numeric.length ? 'ov-table named' : 'ov-table'} style={{ minWidth }}>
        <thead>
          <tr>
            {head.map((name, index) => (
              <th key={name} scope="col" className={cls(index)}>
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>
              {row.cells.map((cell, index) => (
                <td key={head[index]} className={cls(index)}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </ScrollArea>
  )
}

const EXECUTION: Record<string, string> = {
  completed: 'Завершён',
  running: 'Идёт',
  failed: 'Завершился ошибкой',
  cancelled: 'Остановлен',
}
const SOURCE_REVIEW: Record<string, string> = {
  unassessed: 'Не оценивалась',
  reviewed: 'Проверен',
}
const SCIENTIFIC: Record<string, string> = {
  unassessed: 'Не оценена',
  provisional: 'Предварительно: вне научных выводов',
  validated: 'Подтверждена',
}

/** Three separate answers: the run finished, the source was reviewed, the method was validated. */
export function MethodTrust({
  value,
  report,
  completedAt,
  run,
  limits,
  tech = [],
  children,
}: {
  value: unknown
  report?: ValidityReport
  completedAt?: string | null
  /** For a page that sums up many runs instead of one. */
  run?: { text: string; done: boolean }
  limits: string[]
  tech?: Array<[string, ReactNode]>
  children?: ReactNode
}) {
  const openGuide = useContext(OpenGuideContext)
  const execution = report?.execution_status ?? 'unassessed'
  const steps = [
    {
      name: 'Расчёт',
      done: run ? run.done : execution === 'completed',
      text:
        run?.text ?? `${EXECUTION[execution] ?? 'Не оценён'}${execution === 'completed' && completedAt ? ` ${dateRu(completedAt)}` : ''}`,
    },
    {
      name: 'Проверка источника',
      text: SOURCE_REVIEW[report?.source_review_status ?? 'unassessed'] ?? report?.source_review_status,
      done: report?.source_review_status === 'reviewed',
    },
    {
      name: 'Научная валидность',
      text: SCIENTIFIC[report?.scientific_validity ?? 'unassessed'] ?? report?.scientific_validity,
      done: report?.scientific_validity === 'validated',
    },
  ]
  return (
    <section className="ov-sec vw-rule">
      <div className="ov-sec-head">
        <h2>Насколько этому можно верить</h2>
        {openGuide ? (
          <button type="button" className="ov-link" onClick={openGuide}>
            <CircleHelp size={15} aria-hidden="true" /> Словарь с рисунками
          </button>
        ) : null}
      </div>
      <div className="vw-two">
        <ol className="mt-steps" aria-label="Статусы проверки">
          {steps.map((step) => (
            <li key={step.name} className={step.done ? 'done' : undefined}>
              <b>{step.name}</b>
              {step.text}
            </li>
          ))}
        </ol>
        <ul className="mt-limits">
          {limits.map((limit) => (
            <li key={limit}>{limit}</li>
          ))}
        </ul>
      </div>
      <Fold title="Технические сведения">
        {tech.length ? (
          <dl className="ov-dl">
            {tech.map(([name, text]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{text}</dd>
              </div>
            ))}
          </dl>
        ) : null}
        {children}
        <ArtifactDetails value={value} />
      </Fold>
    </section>
  )
}

export function MethodEmpty({
  label,
  title,
  text,
  action,
  kind,
  caption,
  children,
}: {
  label: string
  title: string
  text: string
  action: ReactNode
  kind: GhostKind
  caption: string
  children?: ReactNode
}) {
  return (
    <main className="vw-page mt-page" aria-label={label}>
      <div className="vw-main">
        <div className="mt-empty">
          <div>
            <h1>{title}</h1>
            <p className="vw-lead">{text}</p>
            {action}
            {children}
          </div>
          <figure>
            <GhostPreviewSvg kind={kind} />
            <figcaption>{caption}</figcaption>
          </figure>
        </div>
      </div>
    </main>
  )
}

export function MethodLoading({ label, children }: { label: string; children: string }) {
  return (
    <main className="vw-page mt-page" aria-label={label}>
      <div className="vw-main">
        <SkeletonDetail label={children} />
      </div>
    </main>
  )
}
