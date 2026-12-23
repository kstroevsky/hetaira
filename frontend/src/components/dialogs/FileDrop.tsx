import { Upload } from 'lucide-react'
import { useState } from 'react'

/** Drop zone with a real file input inside its button. */
export function FileDrop({
  title,
  hint = 'или',
  button,
  accept,
  multiple = false,
  compact = false,
  disabled,
  onFiles,
}: {
  title: string
  hint?: string
  button: string
  /** Comma-separated extensions; a dropped file is checked against them as well. */
  accept: string
  multiple?: boolean
  compact?: boolean
  disabled?: boolean
  onFiles: (files: File[], rejected: string[]) => void
}) {
  const [over, setOver] = useState(false)
  const endings = accept.split(',').filter((part) => part.startsWith('.'))
  return (
    <div
      className={`dl-drop${compact ? ' compact' : ''}${over ? ' over' : ''}`}
      onDragOver={(event) => {
        event.preventDefault()
        if (!disabled) setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault()
        setOver(false)
        if (disabled) return
        const dropped = Array.from(event.dataTransfer.files).slice(0, multiple ? undefined : 1)
        const fits = (file: File) =>
          endings.some((ending) => file.name.toLowerCase().endsWith(ending))
        onFiles(
          dropped.filter(fits),
          dropped.filter((file) => !fits(file)).map((file) => file.name),
        )
      }}
    >
      {compact ? null : <Upload aria-hidden="true" size={26} strokeWidth={1.5} />}
      <b>{title}</b>
      <span>{hint}</span>
      <label className="vw-btn sm">
        {button}
        <input
          type="file"
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          onChange={(event) => {
            const files = Array.from(event.target.files ?? [])
            if (files.length) onFiles(files, [])
            /* The same file can then be chosen again after it was removed. */
            event.target.value = ''
          }}
        />
      </label>
    </div>
  )
}
