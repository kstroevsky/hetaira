import { Lock, X } from 'lucide-react'
import { useEffect, useId, useRef, type FormEvent, type ReactNode } from 'react'

const FOCUSABLE =
  'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]'

/** Modal window: header, scrolling body, footer that says what is still missing. */
export function Dialog({
  title,
  subtitle,
  size = 'md',
  busy = false,
  why,
  actions,
  onClose,
  onSubmit,
  children,
}: {
  title: string
  subtitle?: string
  size?: 'sm' | 'md' | 'lg'
  /** While a request runs the window cannot be closed. */
  busy?: boolean
  why?: ReactNode
  actions: ReactNode
  onClose: () => void
  onSubmit?: (event: FormEvent) => void
  children: ReactNode
}) {
  const titleId = useId()
  const boxRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = busy ? () => {} : onClose

  useEffect(() => {
    const opener = document.activeElement
    boxRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        closeRef.current()
        return
      }
      const box = boxRef.current
      if (event.key !== 'Tab' || !box) return
      const items = Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
        (item) => item.tabIndex >= 0 && item.getClientRects().length > 0,
      )
      if (!items.length) return
      const active = document.activeElement
      const outside = !box.contains(active) || active === box
      if (event.shiftKey && (outside || active === items[0])) {
        event.preventDefault()
        items[items.length - 1].focus()
      } else if (!event.shiftKey && (!box.contains(active) || active === items.at(-1))) {
        event.preventDefault()
        items[0].focus()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
    }
  }, [])

  const inner = (
    <>
      <header>
        <div>
          <h2 id={titleId}>{title}</h2>
          {subtitle ? <p>{subtitle}</p> : null}
        </div>
        <button
          type="button"
          className="dl-icon"
          aria-label="Закрыть"
          disabled={busy}
          onClick={() => closeRef.current()}
        >
          <X aria-hidden="true" size={18} />
        </button>
      </header>
      <div className="dl-body">{children}</div>
      <footer>
        <span className="dl-why" role="status">
          {why}
        </span>
        {actions}
      </footer>
    </>
  )

  return (
    <div
      className="dl-back"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) closeRef.current()
      }}
    >
      <div
        ref={boxRef}
        className={`dl ${size}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        {onSubmit ? <form onSubmit={onSubmit}>{inner}</form> : inner}
      </div>
    </div>
  )
}

/** Label above a control. The hint stays out of the control's name. */
export function Field({
  label,
  hint,
  full = false,
  children,
}: {
  label: string
  hint?: ReactNode
  full?: boolean
  children: ReactNode
}) {
  return (
    <div className={full ? 'dl-field full' : 'dl-field'}>
      <label>
        <span>{label}</span>
        {children}
      </label>
      {hint ? <small>{hint}</small> : null}
    </div>
  )
}

export function CheckField({
  label,
  note,
  checked,
  disabled,
  onChange,
}: {
  label: string
  note?: string
  checked: boolean
  disabled?: boolean
  onChange: (checked: boolean) => void
}) {
  const noteId = useId()
  return (
    <div className="dl-check">
      <label>
        <input
          type="checkbox"
          checked={checked}
          disabled={disabled}
          aria-describedby={note ? noteId : undefined}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span>{label}</span>
      </label>
      {note ? <small id={noteId}>{note}</small> : null}
    </div>
  )
}

export function DialogTabs<T extends string>({
  label,
  value,
  tabs,
  onChange,
}: {
  label: string
  value: T
  tabs: Array<{ id: T; label: string; disabled?: boolean }>
  onChange: (id: T) => void
}) {
  return (
    <div
      className="dl-tabs"
      role="tablist"
      aria-label={label}
      onKeyDown={(event) => {
        const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
        const open = tabs.filter((tab) => !tab.disabled)
        if (!step || open.length < 2) return
        event.preventDefault()
        const at = open.findIndex((tab) => tab.id === value)
        const next = open[(at + step + open.length) % open.length]
        onChange(next.id)
        const buttons = event.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]')
        buttons[tabs.indexOf(next)]?.focus()
      }}
    >
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          aria-selected={tab.id === value}
          tabIndex={tab.id === value ? 0 : -1}
          disabled={tab.disabled}
          onClick={() => onChange(tab.id)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  )
}

export function LocalOnlyNote() {
  return (
    <div className="dl-lock">
      <Lock aria-hidden="true" size={20} />
      <div>
        <b>LOCAL ONLY</b>
        {/* Hetaira may be open on another device, so the note names where the file goes. */}
        Файл попадёт только на компьютер, где запущена Hetaira. Внешний API для нового корпуса
        отключён.
      </div>
    </div>
  )
}
