import type { ReactNode } from 'react'

import { dateTimeRu } from './formatRu'

/** A reply in its own words, with the way back to the conversation. */
export function SourceQuote({
  text,
  name,
  at,
  messageId,
  onOpenEvidence,
  children,
}: {
  text: string | null | undefined
  name?: string
  at?: string | null
  messageId?: string | null
  onOpenEvidence?: (messageId: string) => void
  children?: ReactNode
}) {
  return (
    <div className="mt-quote">
      {name || at ? (
        <div className="vw-by">
          {name ? <b>{name}</b> : null}
          {at ? <span>{dateTimeRu(at)}</span> : null}
        </div>
      ) : null}
      <blockquote>{text || 'Текст не сохранён'}</blockquote>
      {children}
      {messageId && onOpenEvidence ? (
        <button type="button" className="ov-link" onClick={() => onOpenEvidence(messageId)}>
          Открыть реплику
        </button>
      ) : null}
    </div>
  )
}

type Run = { id: string; snapshot_id: string; completed_at?: string | null }

const runName = (run: Run) =>
  `${run.completed_at ? dateTimeRu(run.completed_at) : `Расчёт ${run.id.slice(0, 8)}`}, снимок ${run.snapshot_id.slice(0, 8)}`

/**
 * Earlier runs of one method. Shown only when there is something to choose from.
 * An empty value is the latest snapshot, which may have no run yet (`current` is then null).
 */
export function RunPicker({
  runs,
  current,
  selected,
  onSelect,
  error,
}: {
  runs: Run[]
  current: Run | null
  selected: string
  onSelect: (id: string) => void
  error?: Error | null
}) {
  const missing = current && !runs.some((run) => run.id === current.id) ? current : null
  const useful = current
    ? runs.length > 1 || (runs.length === 1 && missing) || selected
    : runs.length > 0 || selected
  return (
    <>
      {error ? (
        <p className="mt-error" role="alert">
          Список расчётов не загрузился: {error.message}
        </p>
      ) : null}
      {useful ? (
        <div className="vw-pickers">
          <label>
            Какой расчёт показать
            <select
              value={current ? selected || current.id : selected}
              onChange={(event) => onSelect(event.target.value)}
            >
              {current ? null : <option value="">Последний снимок (ещё не считали)</option>}
              {missing ? <option value={missing.id}>{runName(missing)}</option> : null}
              {!current && selected && !runs.some((run) => run.id === selected) ? (
                <option value={selected}>Расчёт {selected.slice(0, 8)}</option>
              ) : null}
              {runs.map((run) => (
                <option key={run.id} value={run.id}>
                  {runName(run)}
                </option>
              ))}
            </select>
          </label>
          {selected ? (
            <button type="button" className="vw-btn" onClick={() => onSelect('')}>
              К последнему снимку
            </button>
          ) : null}
        </div>
      ) : null}
    </>
  )
}
