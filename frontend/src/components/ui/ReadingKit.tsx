import { Bookmark, FileText, Search, X } from 'lucide-react'
import type { ReactNode } from 'react'

import type { InterpretationLens } from '../../api/types'
import { ALL_LENSES, LENS_LABELS } from './lenses'

/** Search box above a list. */
export function ListSearch({
  label,
  clearLabel,
  placeholder,
  value,
  onChange,
}: {
  label: string
  clearLabel: string
  placeholder: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <div className="vw-search">
      <Search aria-hidden="true" size={16} />
      <input
        type="search"
        aria-label={label}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      {value ? (
        <button type="button" aria-label={clearLabel} onClick={() => onChange('')}>
          <X aria-hidden="true" size={15} />
        </button>
      ) : null}
    </div>
  )
}

/** Lenses filter saved conclusions only, so the row lives beside them. */
export function LensRow({
  label,
  lens,
  counts,
  onChange,
}: {
  label: string
  lens: InterpretationLens | ''
  /** Left out while unknown: a lens is not called empty before the answer arrives. */
  counts?: Partial<Record<string, number>>
  onChange: (lens: InterpretationLens | '') => void
}) {
  return (
    <div className="ov-lens" role="group" aria-label={label}>
      <button type="button" aria-pressed={lens === ''} onClick={() => onChange('')}>
        Все линзы
      </button>
      {ALL_LENSES.map((item) => {
        const count = counts ? (counts[item] ?? 0) : null
        return (
          <button
            key={item}
            type="button"
            aria-pressed={lens === item}
            className={count === 0 ? 'zero' : undefined}
            onClick={() => onChange(item)}
          >
            {LENS_LABELS[item]}
            {count === null ? null : <span aria-hidden="true">{count}</span>}
          </button>
        )
      })}
    </div>
  )
}

/** One message: who, when, a label, the words themselves, and what can be done with them. */
export function QuoteItem({
  name,
  onName,
  meta,
  tag,
  text,
  note,
  onOpen,
  pins = [],
  current = false,
  children,
}: {
  name: string
  onName?: () => void
  meta?: ReactNode
  tag?: ReactNode
  text: ReactNode
  note?: ReactNode
  onOpen?: () => void
  pins?: Array<{ label: string; onPin: () => void }>
  /** This message is the one open beside the list. */
  current?: boolean
  children?: ReactNode
}) {
  return (
    <li className="vw-quote" aria-current={current || undefined}>
      <div className="vw-by">
        {onName ? (
          <button type="button" className="vw-name" onClick={onName}>
            {name}
          </button>
        ) : (
          <b>{name}</b>
        )}
        {meta ? <span>{meta}</span> : null}
        {tag}
      </div>
      <blockquote>{text || '(сообщение без текста)'}</blockquote>
      {note ? <p className="vw-quote-note">{note}</p> : null}
      {onOpen || pins.length > 0 || children ? (
        <div className="vw-links">
          {onOpen ? (
            <button type="button" className="ov-link" onClick={onOpen}>
              <FileText aria-hidden="true" size={15} />
              Открыть источник
            </button>
          ) : null}
          {pins.map((pin) => (
            <button key={pin.label} type="button" className="ov-link" onClick={pin.onPin}>
              <Bookmark aria-hidden="true" size={15} />
              {pin.label}
            </button>
          ))}
          {children}
        </div>
      ) : null}
    </li>
  )
}
