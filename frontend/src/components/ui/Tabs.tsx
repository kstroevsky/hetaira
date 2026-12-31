/** Underlined tabs: one Tab stop, the arrow keys move between them. */
export function Tabs<T extends string>({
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
      className="hx-tabs"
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
