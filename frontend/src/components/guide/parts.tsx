import { ArrowRight } from 'lucide-react'
import type { CSSProperties, ReactNode } from 'react'

import { ScrollArea } from '../ui/ScrollArea'

/** A framed picture: the heading is the finding, the caption says what to keep in mind. */
export function Figure({
  title,
  lead,
  aside,
  caption,
  children,
}: {
  title: string
  lead?: string
  aside?: ReactNode
  caption?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="gd-fig" aria-label={title}>
      <header>
        <h2>{title}</h2>
        {aside}
        {lead ? <p>{lead}</p> : null}
      </header>
      {children}
      {caption ? <p className="gd-cap">{caption}</p> : null}
    </section>
  )
}

export function GoTo({ children, onClick }: { children: string; onClick: () => void }) {
  return (
    <button type="button" className="ov-link" onClick={onClick}>
      <ArrowRight aria-hidden="true" size={15} />
      {children}
    </button>
  )
}

/** Countable squares: filled, then unknown, then empty. */
export function Units({
  full = 0,
  unknown = 0,
  empty = 0,
  tone = '',
  size = '',
}: {
  full?: number
  unknown?: number
  empty?: number
  tone?: '' | 'early' | 'ink'
  size?: '' | 'big'
}) {
  return (
    <div
      className={`gd-units ${tone} ${size}`}
      role="img"
      aria-label={[
        `закрашено ${full}`,
        unknown ? `неизвестно ${unknown}` : '',
        empty ? `пусто ${empty}` : '',
      ]
        .filter(Boolean)
        .join(', ')}
    >
      {Array.from({ length: full + unknown + empty }, (_, i) => (
        <i key={i} className={i < full ? '' : i < full + unknown ? 'u' : 'n'} />
      ))}
    </div>
  )
}

export function Key({ items }: { items: Array<[mark: string, text: string]> }) {
  return (
    <div className="hx-key">
      {items.map(([mark, text]) => (
        <span key={text} className="hx-key-item">
          <i className={`hx-mk ${mark}`} aria-hidden="true" />
          {text}
        </span>
      ))}
    </div>
  )
}

/** The made-up archive that every chapter draws: 89 replies in five conversations. */
const TALKS = [
  { day: '10 ноября', size: 16, gap: 0 },
  { day: '18 января', size: 18, gap: 69 },
  { day: '22 марта', size: 14, gap: 63 },
  { day: '12 апреля', size: 28, gap: 21 },
  { day: '4 мая', size: 13, gap: 22 },
]
const NO_AUTHOR = new Set([22, 28, 34, 62])

type Bar = '' | 'added' | 'edited' | 'unknown' | 'absent'

export function ExampleRibbon({
  label,
  bar,
  note = (_talk, size) => `${size} реплик`,
}: {
  label: string
  /** Colour of a reply by its number and conversation; replies without an author are hatched. */
  bar: (reply: number, talk: number) => Bar
  note?: (talk: number, size: number) => string
}) {
  const columns = (gap: string, min: number) =>
    TALKS.map(({ size }) => `minmax(${min}px, ${size}fr)`).join(` ${gap} `)
  return (
    <ScrollArea className="lg-scroll" label={label}>
      <div
        className="lg-talks st-ribbon"
        role="img"
        aria-label={label}
        data-fits
        style={{ '--wide': columns('52px', 72), '--narrow': columns('8px', 48) } as CSSProperties}
      >
        {TALKS.map(({ day, size, gap }, index) => {
          const start = TALKS.slice(0, index).reduce((sum, talk) => sum + talk.size, 1)
          return [
            index ? (
              <span key={`gap-${day}`} className="lg-gap">
                {gap} дн.
              </span>
            ) : null,
            <div key={day}>
              <div className="lg-bars">
                {Array.from({ length: size }, (_, i) => {
                  const kind = bar(start + i, index + 1)
                  return (
                    <i
                      key={i}
                      className={kind !== 'absent' && NO_AUTHOR.has(start + i) ? 'unknown' : kind}
                    />
                  )
                })}
              </div>
              <b>{day}</b>
              <span>{note(index + 1, size)}</span>
            </div>,
          ]
        })}
      </div>
    </ScrollArea>
  )
}
