import { Check, Pause, X } from 'lucide-react'

type Decision = 'confirmed' | 'disputed' | 'rejected'

const BUTTONS = [
  ['confirmed', 'Подтвердить', Check],
  ['disputed', 'Оспорить', Pause],
  ['rejected', 'Отклонить', X],
] as const

/** Three answers of a reviewer about one guess. `what` names the guess for a screen reader. */
export function ReviewButtons({
  what,
  disabled,
  onDecide,
}: {
  what?: string
  disabled?: boolean
  onDecide: (decision: Decision) => void
}) {
  return (
    <span className="mt-review">
      {BUTTONS.map(([decision, name, Icon]) => (
        <button
          key={decision}
          type="button"
          className="vw-btn sm"
          aria-label={what ? `${name}: ${what}` : name}
          title={name}
          disabled={disabled}
          onClick={() => onDecide(decision)}
        >
          <Icon size={15} aria-hidden="true" />
        </button>
      ))}
    </span>
  )
}
