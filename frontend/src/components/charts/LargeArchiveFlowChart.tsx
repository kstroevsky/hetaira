import { scaleBand, scaleLinear } from 'd3-scale'
import { useEffect, useMemo, useRef, useState } from 'react'

export type FlowBucket = {
  label: string
  answered: number
  unanswered: number
  unknown: number
  isAfterSplit?: boolean
  isMissingGap?: boolean
}

type ThemePalette = {
  accent: string
  early: string
  hole: string
  ink: string
  ink2: string
  ink3: string
  line: string
  line2: string
  surface: string
  wash: string
}

function readThemePalette(): ThemePalette {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return {
      accent: '#0a6a72',
      early: '#5d7484',
      hole: '#fdfdfd',
      ink: '#15232b',
      ink2: '#485a64',
      ink3: '#5a6e79',
      line: '#dde3e6',
      line2: '#c5cfd4',
      surface: '#ffffff',
      wash: '#e6f1f2',
    }
  }
  const s = getComputedStyle(document.documentElement)
  const g = (v: string, fb: string) => s.getPropertyValue(v).trim() || fb
  return {
    accent: g('--accent', '#0a6a72'),
    early: g('--early', '#5d7484'),
    hole: g('--hole', '#fdfdfd'),
    ink: g('--ink', '#15232b'),
    ink2: g('--ink-2', '#485a64'),
    ink3: g('--ink-3', '#5a6e79'),
    line: g('--line', '#dde3e6'),
    line2: g('--line-2', '#c5cfd4'),
    surface: g('--surface', '#ffffff'),
    wash: g('--wash', '#e6f1f2'),
  }
}

function makeHatchPattern(ctx: CanvasRenderingContext2D, lineColor: string, bgColor: string) {
  const tile = document.createElement('canvas')
  tile.width = 8
  tile.height = 8
  const tctx = tile.getContext('2d')
  if (!tctx) return lineColor
  tctx.fillStyle = bgColor
  tctx.fillRect(0, 0, 8, 8)
  tctx.strokeStyle = lineColor
  tctx.lineWidth = 1.15
  tctx.beginPath()
  tctx.moveTo(-2, 8)
  tctx.lineTo(8, -2)
  tctx.moveTo(0, 10)
  tctx.lineTo(10, 0)
  tctx.stroke()
  return ctx.createPattern(tile, 'repeat') ?? lineColor
}

/**
 * Interactive 100k+ Archive Zoom-Out Flow Chart built on native HiDPI HTML5 <canvas> + d3-scale.
 * Zero third-party chart runtime overhead, instant Light/Dark reactivity, crisp Retina rendering.
 * Epistemic grammar:
 * - Upward solid bars = answered messages (slate before split, teal after split)
 * - Upward diagonally hatched stack = unknown / unresolved author
 * - Downward hollow-outlined bars = unanswered messages below the zero baseline
 * - Interactive hover inspection strip, click selection, and pan/zoom window for dense timelines.
 */
export function LargeArchiveFlowChart({
  buckets,
  height = 240,
  ariaLabel,
  onSelectBucket,
}: {
  buckets: FlowBucket[]
  height?: number
  ariaLabel: string
  onSelectBucket?: (bucketIndex: number) => void
}) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const [width, setWidth] = useState(760)
  const [themeTick, setThemeTick] = useState(0)
  const [hoverRelIdx, setHoverRelIdx] = useState<number | null>(null)
  const [range, setRange] = useState<[number, number]>([0, Math.max(0, buckets.length - 1)])

  const safeBuckets = useMemo(() => buckets.slice(0, 600), [buckets])

  useEffect(() => {
    setRange([0, Math.max(0, safeBuckets.length - 1)])
    setHoverRelIdx(null)
  }, [safeBuckets.length])

  const startIdx = Math.max(0, Math.min(range[0], Math.max(0, safeBuckets.length - 1)))
  const endIdx = Math.max(startIdx, Math.min(range[1], Math.max(0, safeBuckets.length - 1)))
  const visible = useMemo(
    () => safeBuckets.slice(startIdx, endIdx + 1),
    [safeBuckets, startIdx, endIdx],
  )

  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return
    const obs = new MutationObserver(() => setThemeTick((t) => t + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => obs.disconnect()
  }, [])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const measure = () => {
      const next = Math.max(280, Math.floor(el.clientWidth || 760))
      setWidth((prev) => (Math.abs(prev - next) >= 2 ? next : prev))
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    let raf = 0
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(measure)
    })
    ro.observe(el)
    return () => {
      cancelAnimationFrame(raf)
      ro.disconnect()
    }
  }, [])

  const margin = { left: 46, right: 16, top: 18, bottom: 32 }

  const scales = useMemo(() => {
    const innerW = Math.max(120, width - margin.left - margin.right)
    const innerH = Math.max(80, height - margin.top - margin.bottom)
    const maxUp = Math.max(1, ...visible.map((b) => b.answered + b.unknown))
    const maxDown = Math.max(1, ...visible.map((b) => b.unanswered))
    const pad = Math.max(1, Math.ceil(Math.max(maxUp, maxDown) * 0.12))
    const x = scaleBand<number>()
      .domain(visible.map((_, i) => i))
      .range([margin.left, margin.left + innerW])
      .paddingInner(visible.length > 60 ? 0.12 : 0.24)
      .paddingOuter(0.08)
    const y = scaleLinear()
      .domain([-(maxDown + pad), maxUp + pad])
      .range([margin.top + innerH, margin.top])
      .nice()
    return { x, y, innerW, innerH }
  }, [visible, width, height, margin.left, margin.right, margin.top, margin.bottom])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas || visible.length === 0) return
    if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const dpr = Math.min(2, window.devicePixelRatio || 1)
    canvas.width = Math.round(width * dpr)
    canvas.height = Math.round(height * dpr)
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, width, height)

    const t = readThemePalette()
    const { x, y } = scales
    const zeroY = Math.round(y(0)) + 0.5
    const hatch = makeHatchPattern(ctx, t.ink3, t.surface)

    // Horizontal grid & Y axis labels
    ctx.font = '11.5px "IBM Plex Mono", ui-monospace, monospace'
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    for (const tick of y.ticks(5)) {
      const py = Math.round(y(tick)) + 0.5
      ctx.strokeStyle = tick === 0 ? t.line2 : t.line
      ctx.lineWidth = tick === 0 ? 1.25 : 1
      ctx.beginPath()
      ctx.moveTo(margin.left, py)
      ctx.lineTo(width - margin.right, py)
      ctx.stroke()

      ctx.fillStyle = t.ink3
      ctx.fillText(String(Math.abs(tick)), margin.left - 8, py)
    }

    const bw = Math.max(2, Math.min(30, x.bandwidth()))
    const bwOffset = (x.bandwidth() - bw) / 2

    visible.forEach((b, i) => {
      const rawX = x(i)
      if (rawX === undefined) return
      const bx = rawX + bwOffset

      // Hover band highlight
      if (hoverRelIdx === i) {
        ctx.fillStyle = t.wash
        ctx.globalAlpha = 0.65
        ctx.fillRect(rawX - 2, margin.top, x.bandwidth() + 4, height - margin.top - margin.bottom)
        ctx.globalAlpha = 1
      }

      if (b.isMissingGap || b.answered + b.unanswered + b.unknown === 0) {
        ctx.strokeStyle = t.line2
        ctx.setLineDash([3, 3])
        ctx.beginPath()
        ctx.moveTo(bx + bw / 2, margin.top + 8)
        ctx.lineTo(bx + bw / 2, height - margin.bottom - 8)
        ctx.stroke()
        ctx.setLineDash([])
        return
      }

      // Upward answered solid bar
      if (b.answered > 0) {
        const yTop = y(b.answered)
        ctx.fillStyle = b.isAfterSplit ? t.accent : t.early
        ctx.fillRect(bx, yTop, bw, Math.max(1, zeroY - yTop))
      }

      // Upward unknown diagonally hatched bar stacked on top
      if (b.unknown > 0) {
        const yBase = y(b.answered)
        const yTop = y(b.answered + b.unknown)
        const h = Math.max(2, yBase - yTop)
        ctx.fillStyle = hatch
        ctx.fillRect(bx, yTop, bw, h)
        ctx.strokeStyle = t.ink3
        ctx.lineWidth = 1
        ctx.strokeRect(bx + 0.5, yTop + 0.5, Math.max(1, bw - 1), Math.max(1, h - 1))
      }

      // Downward unanswered hollow-outlined bar
      if (b.unanswered > 0) {
        const yBot = y(-b.unanswered)
        const h = Math.max(2, yBot - zeroY)
        ctx.fillStyle = t.hole
        ctx.fillRect(bx, zeroY, bw, h)
        ctx.strokeStyle = t.ink3
        ctx.lineWidth = 1.35
        ctx.strokeRect(bx + 0.5, zeroY + 0.5, Math.max(1, bw - 1), Math.max(1, h - 1))
      }
    })

    // X axis labels (evenly thinned so labels never collide)
    const maxLabels = Math.max(2, Math.floor((width - margin.left - margin.right) / 68))
    const step = Math.max(1, Math.ceil(visible.length / maxLabels))
    ctx.fillStyle = t.ink3
    ctx.font = '11.5px "IBM Plex Sans", system-ui, sans-serif'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    visible.forEach((b, i) => {
      if (i % step !== 0 && i !== visible.length - 1) return
      const rawX = x(i)
      if (rawX === undefined) return
      const cx = rawX + x.bandwidth() / 2
      if (cx < margin.left + 12 || cx > width - margin.right - 12) return
      ctx.fillText(b.label.slice(0, 12), cx, height - margin.bottom + 8)
    })
  }, [visible, width, height, scales, hoverRelIdx, themeTick, margin.left, margin.right, margin.top, margin.bottom])

  const locateBucket = (clientX: number): number | null => {
    const canvas = canvasRef.current
    if (!canvas || visible.length === 0) return null
    const rect = canvas.getBoundingClientRect()
    const px = clientX - rect.left
    if (px < margin.left || px > width - margin.right) return null
    const ratio = (px - margin.left) / Math.max(1, width - margin.left - margin.right)
    const idx = Math.floor(ratio * visible.length)
    return Math.max(0, Math.min(visible.length - 1, idx))
  }

  const zoomWindow = (factor: number) => {
    const total = safeBuckets.length
    if (total <= 12) return
    const curSpan = endIdx - startIdx + 1
    const nextSpan = Math.max(12, Math.min(total, Math.round(curSpan * factor)))
    const center = Math.round((startIdx + endIdx) / 2)
    let lo = Math.max(0, center - Math.floor(nextSpan / 2))
    const hi = Math.min(total - 1, lo + nextSpan - 1)
    lo = Math.max(0, hi - nextSpan + 1)
    setRange([lo, hi])
  }

  if (safeBuckets.length === 0) return null

  const activeBucket =
    hoverRelIdx !== null ? visible[hoverRelIdx] : visible[visible.length - 1]
  const activeTotal = activeBucket
    ? activeBucket.answered + activeBucket.unanswered + activeBucket.unknown
    : 0
  const isZoomed = startIdx > 0 || endIdx < safeBuckets.length - 1

  return (
    <div ref={wrapRef} className="hx-flow-canvas-wrap">
      <div className="hx-flow-canvas-stage" style={{ height }}>
        <canvas
          ref={canvasRef}
          role="img"
          aria-label={ariaLabel}
          style={{ width: '100%', height: `${height}px`, display: 'block', cursor: onSelectBucket ? 'pointer' : 'crosshair' }}
          onMouseMove={(e) => setHoverRelIdx(locateBucket(e.clientX))}
          onMouseLeave={() => setHoverRelIdx(null)}
          onClick={(e) => {
            const rel = locateBucket(e.clientX)
            if (rel !== null && onSelectBucket) onSelectBucket(startIdx + rel)
          }}
        />
      </div>

      {safeBuckets.length > 24 ? (
        <div className="hx-flow-zoom-bar" aria-label="Масштаб временного окна">
          <span className="hx-flow-zoom-meta">
            Окно: {visible[0]?.label} — {visible[visible.length - 1]?.label} ({visible.length} из{' '}
            {safeBuckets.length})
          </span>
          <div className="hx-flow-zoom-actions">
            <button type="button" onClick={() => zoomWindow(0.6)}>
              Приблизить +
            </button>
            <button type="button" onClick={() => zoomWindow(1.6)} disabled={!isZoomed}>
              Отдалить −
            </button>
            {isZoomed ? (
              <button type="button" onClick={() => setRange([0, safeBuckets.length - 1])}>
                Весь период
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {activeBucket ? (
        <div className="hx-chart-hover-strip" role="status">
          <b>{activeBucket.label}</b>:{' '}
          {activeBucket.isMissingGap || activeTotal === 0 ? (
            <span>нет сообщений в экспорте</span>
          ) : (
            <>
              <span className="hx-num">{activeTotal.toLocaleString('ru-RU')}</span> сообщ. · ответ
              есть <b className="hx-num">{activeBucket.answered.toLocaleString('ru-RU')}</b> · ответа
              нет <b className="hx-num">{activeBucket.unanswered.toLocaleString('ru-RU')}</b> (
              {((activeBucket.unanswered / activeTotal) * 100).toFixed(1)}%)
              {activeBucket.unknown > 0
                ? ` · неизвестно ${activeBucket.unknown.toLocaleString('ru-RU')}`
                : ''}
            </>
          )}
        </div>
      ) : null}
    </div>
  )
}
