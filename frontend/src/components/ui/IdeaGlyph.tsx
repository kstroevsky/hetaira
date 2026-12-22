import { TRANSITION_META } from './ideaTransitions'

/** The sign of one transition, drawn inside an existing svg. */
export function IdeaGlyph({
  kind,
  x,
  y,
  s = 9.5,
}: {
  kind: string
  x: number
  y: number
  s?: number
}) {
  const color = TRANSITION_META[kind]?.color ?? 'var(--ink)'
  if (kind === 'objection') {
    return <path d={`M${x} ${y - s}L${x + s} ${y}L${x} ${y + s}L${x - s} ${y}Z`} fill={color} />
  }
  if (kind === 'endorsement') {
    return (
      <rect
        x={x - s + 1.5}
        y={y - s + 1.5}
        width={2 * s - 3}
        height={2 * s - 3}
        rx={2.2}
        fill={color}
      />
    )
  }
  if (kind === 'unresolved_branch') {
    return (
      <circle
        cx={x}
        cy={y}
        r={s - 1.5}
        fill="var(--hole)"
        stroke={color}
        strokeWidth="2.4"
        strokeDasharray="3.5 2.5"
      />
    )
  }
  if (kind === 'revision') {
    return (
      <>
        <circle cx={x} cy={y} r={s - 1.8} fill="var(--hole)" stroke={color} strokeWidth="2.5" />
        <circle cx={x} cy={y} r={2.8} fill={color} />
      </>
    )
  }
  if (kind === 'first_observed') {
    return (
      <>
        <circle cx={x} cy={y} r={s - 0.6} fill="var(--hole)" stroke={color} strokeWidth="1.5" />
        <circle cx={x} cy={y} r={s - 3.3} fill={color} />
      </>
    )
  }
  if (kind === 'distinction') {
    return (
      <>
        <circle cx={x} cy={y} r={s - 0.5} fill={color} />
        <path
          d={`M${x - 3.5} ${y}h7M${x} ${y - 3.5}v7`}
          stroke="var(--hole)"
          strokeWidth="1.8"
          strokeLinecap="round"
        />
      </>
    )
  }
  if (kind === 'qualification' || kind === 'context' || kind === 'repetition' || kind === 'reuse_without_endorsement') {
    return <circle cx={x} cy={y} r={s - 3.3} fill={color} />
  }
  return <circle cx={x} cy={y} r={s - 1.2} fill={color} />
}
