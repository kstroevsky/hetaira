import type { ReactNode } from 'react'

export type GhostKind =
  | 'graph'
  | 'dynamics'
  | 'arguments'
  | 'linguistics'
  | 'annotations'
  | 'stances'
  | 'outcomes'
  | 'knowledge'
  | 'states'
  | 'networks'
  | 'identity'
  | 'statistics'
  | 'experiments'

/**
 * Calm editorial workbench header matching Claude Design Artifact (`s-methods.js: page()`).
 */
export function MethodPageHeader({
  title,
  crumb,
  lead,
  statusBadge,
  actions,
}: {
  title: string
  crumb?: string
  lead: string
  statusBadge?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="hx-method-head">
      <div className="hx-method-head-copy">
        <div className="hx-method-crumb">
          <span>Методы и проверка</span>
          <span aria-hidden="true">/</span>
          <span>{crumb ?? title}</span>
          {statusBadge}
        </div>
        <h1>{title}</h1>
        <p className="hx-method-lead">{lead}</p>
      </div>
      {actions ? <div className="hx-method-head-actions">{actions}</div> : null}
    </header>
  )
}

/**
 * Dashed-outline preview illustration for uncomputed method empty states (`viz.js: ghost()`).
 */
export function GhostPreviewSvg({ kind }: { kind: GhostKind }) {
  const dashProps = {
    fill: 'none',
    stroke: 'var(--line-2)',
    strokeWidth: 2,
    strokeDasharray: '5 4',
  }

  return (
    <svg viewBox="0 0 440 200" className="hx-ghost-svg" aria-hidden="true">
      {kind === 'graph' ? (
        <>
          {[0, 1, 2, 3].map((i) => (
            <line key={i} x1="20" x2="420" y1={30 + i * 44} y2={30 + i * 44} stroke="var(--line)" />
          ))}
          {[
            [40, 0],
            [90, 2],
            [135, 1],
            [185, 3],
            [235, 0],
            [290, 2],
            [340, 1],
            [395, 0],
          ].map((q, i, arr) => (
            <g key={i}>
              {i > 0 ? (
                <path
                  d={`M${arr[i - 1][0]} ${30 + arr[i - 1][1] * 44}L${q[0]} ${30 + q[1] * 44}`}
                  {...dashProps}
                />
              ) : null}
              <circle
                cx={q[0]}
                cy={30 + q[1] * 44}
                r="7"
                fill="var(--hole)"
                stroke="var(--ink-3)"
                strokeWidth="1.8"
              />
            </g>
          ))}
        </>
      ) : kind === 'dynamics' ? (
        <>
          <path d="M20 20H80V60H130V120H230V140H420" {...dashProps} />
          <path d="M20 180H430M20 180V10" stroke="var(--line-2)" />
        </>
      ) : kind === 'arguments' ? (
        <>
          {[
            [60, 40],
            [60, 140],
            [250, 90],
            [390, 40],
            [390, 140],
          ].map((q, i) => (
            <rect key={i} x={q[0] - 46} y={q[1] - 20} width="92" height="40" rx="6" {...dashProps} />
          ))}
          <path d="M108 48L202 82M108 132L202 98M298 82L342 52" {...dashProps} />
        </>
      ) : kind === 'annotations' ? (
        <>
          {[0, 1, 2].map((i) => (
            <g key={i}>
              <rect x="20" y={16 + i * 58} width="250" height="44" rx="6" {...dashProps} />
              <rect x="292" y={16 + i * 58} width="58" height="44" rx="6" {...dashProps} />
              <rect x="362" y={16 + i * 58} width="58" height="44" rx="6" {...dashProps} />
            </g>
          ))}
          <text x="321" y="193" textAnchor="middle" fontSize="16" fill="var(--ink-3)">
            A
          </text>
          <text x="391" y="193" textAnchor="middle" fontSize="16" fill="var(--ink-3)">
            B
          </text>
        </>
      ) : kind === 'stances' || kind === 'outcomes' ? (
        <>
          {[0, 1, 2, 3].map((i) => (
            <g key={i}>
              <line x1="20" x2="420" y1={30 + i * 44} y2={30 + i * 44} stroke="var(--line)" />
              {[40, 150, 270, 390].map((x, j) =>
                (i + j) % 3 ? <circle key={j} cx={x} cy={30 + i * 44} r="8" {...dashProps} /> : null,
              )}
            </g>
          ))}
        </>
      ) : kind === 'knowledge' ? (
        <>
          {[0, 1, 2].map((i) =>
            [0, 1, 2, 3, 4, 5].map((j) => (
              <rect
                key={`${i}-${j}`}
                x={20 + j * 68}
                y={20 + i * 58}
                width="56"
                height="44"
                rx="4"
                {...dashProps}
              />
            )),
          )}
        </>
      ) : kind === 'states' ? (
        <>
          {[0, 1, 2, 3].map((i) => (
            <path
              key={i}
              d={`M20 ${50 + i * 40}C100 ${20 + i * 44},180 ${74 + i * 30},260 ${40 + i * 40}S380 ${60 + i * 34},420 ${44 + i * 38}`}
              {...dashProps}
            />
          ))}
        </>
      ) : kind === 'networks' || kind === 'identity' ? (
        <>
          {[
            [0, 1],
            [1, 2],
            [0, 2],
            [1, 3],
            [3, 4],
            [4, 5],
            [3, 5],
          ].map((e, i) => {
            const pts = [
              [80, 50],
              [150, 120],
              [60, 150],
              [250, 60],
              [330, 130],
              [390, 50],
            ]
            return (
              <line
                key={i}
                x1={pts[e[0]][0]}
                y1={pts[e[0]][1]}
                x2={pts[e[1]][0]}
                y2={pts[e[1]][1]}
                {...dashProps}
              />
            )
          })}
          {[
            [80, 50],
            [150, 120],
            [60, 150],
            [250, 60],
            [330, 130],
            [390, 50],
          ].map((q, i) => (
            <circle
              key={i}
              cx={q[0]}
              cy={q[1]}
              r="13"
              fill="var(--hole)"
              stroke="var(--ink-3)"
              strokeWidth="1.8"
            />
          ))}
        </>
      ) : (
        <>
          <line x1="220" x2="220" y1="10" y2="180" stroke="var(--ink-3)" />
          {[60, 40, 90, 30].map((w, i) => (
            <g key={i}>
              <line
                x1={200 - w + i * 50}
                x2={200 + w + i * 40}
                y1={30 + i * 42}
                y2={30 + i * 42}
                {...dashProps}
              />
              <circle
                cx={205 + i * 40}
                cy={30 + i * 42}
                r="7"
                fill="var(--hole)"
                stroke="var(--ink-3)"
                strokeWidth="1.8"
              />
            </g>
          ))}
        </>
      )}
    </svg>
  )
}
