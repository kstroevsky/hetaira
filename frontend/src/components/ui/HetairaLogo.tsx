type HetairaLogoProps = {
  size?: number
  className?: string
}

/**
 * Hetaira Observatory monogram:
 * Three solid pillars (observed evidence L0→L2), teal horizontal bridge (alignment),
 * and one dashed pillar (provisional / unconfirmed boundary).
 */
export function HetairaLogo({ size = 26, className }: HetairaLogoProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 26 26"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <path
        d="M4 5v16M10 5v16M16 5v16"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <path d="M4 13h12" stroke="var(--accent)" strokeWidth="2.5" />
      <path
        d="M22 5v16"
        stroke="var(--ink-3)"
        strokeWidth="2.5"
        strokeLinecap="round"
        strokeDasharray="2.2 4.2"
      />
    </svg>
  )
}
