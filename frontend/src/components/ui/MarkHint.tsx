/**
 * How to read a mark of a chart. With a mouse, pointing shows the quote and a click opens the
 * message. A finger cannot point: a tap opens the message at once, or shows the quote where there
 * is nothing to open. CSS shows the wording that fits the device's main pointer.
 */
export function MarkHint({
  on,
  what,
  opens = true,
}: {
  on: string
  what: string
  opens?: boolean
}) {
  return (
    <span className="hx-key-hint">
      <span className="hx-hint-mouse">
        {`Наведите ${on}, чтобы прочитать ${what}${opens ? '; нажмите, чтобы открыть' : ''}`}
      </span>
      <span className="hx-hint-touch">
        {`Нажмите ${on}, чтобы ${opens ? 'открыть' : 'прочитать'} ${what}`}
      </span>
    </span>
  )
}
