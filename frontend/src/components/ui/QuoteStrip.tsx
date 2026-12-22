import type { ReactNode } from 'react'

/**
 * Quote under a chart. It is always present and has a fixed height, so pointing at a mark never
 * moves the page. Long quotes are cut to two lines; opening the mark shows the full message.
 */
export function QuoteStrip({
  quote,
  hint,
}: {
  quote: { head: ReactNode; text: string } | null
  hint: string
}) {
  return (
    <div className="hx-chart-hover-strip hx-quote-strip">
      {quote ? (
        <>
          <div className="hx-quote-strip-head">{quote.head}</div>
          <p className="hx-quote-strip-text">{quote.text || '(сообщение без текста)'}</p>
        </>
      ) : (
        <p className="hx-quote-strip-hint">{hint}</p>
      )}
    </div>
  )
}
