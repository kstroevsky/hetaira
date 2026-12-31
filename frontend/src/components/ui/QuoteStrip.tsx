import type { ReactNode } from 'react'

/**
 * Quote under a chart. Its height is fixed, so pointing at a mark never moves the page. Long quotes
 * are cut to two lines; opening the mark shows the full message. `floating` shows nothing until a
 * mark is active and then lies over what follows the chart; the hint then belongs in the key.
 */
export function QuoteStrip({
  quote,
  hint,
  floating = false,
}: {
  quote: { head: ReactNode; text: string } | null
  hint?: string
  floating?: boolean
}) {
  return (
    <div
      className={`hx-chart-hover-strip hx-quote-strip${floating ? ' hx-quote-float' : ''}${quote ? ' on' : ''}`}
    >
      {quote ? (
        <>
          <div className="hx-quote-strip-head">{quote.head}</div>
          <p className="hx-quote-strip-text">{quote.text || '(сообщение без текста)'}</p>
        </>
      ) : hint ? (
        <p className="hx-quote-strip-hint">{hint}</p>
      ) : null}
    </div>
  )
}
