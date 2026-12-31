import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import type { ReplyActivityDay } from '../../api/types'

/**
 * Pure TypeScript band & linear scale helpers replacing `d3-scale` on the landing chart
 * (removes the 41 KB `d3-vendor` chunk from cold-boot `<link rel="modulepreload">`).
 */
function makeBandScale(count: number, rangeStart: number, rangeEnd: number, paddingInner: number) {
  const n = Math.max(0, count)
  const span = Math.max(0, rangeEnd - rangeStart)
  const step = n > 0 ? span / Math.max(1, n - paddingInner) : 0
  const bw = step * (1 - paddingInner)
  const fn = (i: number): number | undefined => {
    if (i < 0 || i >= n) return undefined
    return rangeStart + i * step
  }
  fn.bandwidth = () => bw
  return fn
}

function niceStep(span: number, targetCount: number): number {
  if (span <= 0 || targetCount <= 0) return 1
  const raw = span / targetCount
  const mag = 10 ** Math.floor(Math.log10(raw))
  const norm = raw / mag
  if (norm >= 7.5) return 10 * mag
  if (norm >= 3.5) return 5 * mag
  if (norm >= 1.5) return 2 * mag
  return mag
}

function makeLinearScale(d0: number, d1: number, r0: number, r1: number) {
  const step = niceStep(Math.max(1e-9, d1 - d0), 5)
  const minD = Math.floor(d0 / step) * step
  const maxD = Math.ceil(d1 / step) * step
  const spanD = Math.max(1e-9, maxD - minD)
  const spanR = r1 - r0
  const fn = (val: number): number => r0 + ((val - minD) / spanD) * spanR
  fn.ticks = (count = 5): number[] => {
    const s = niceStep(spanD, count)
    const out: number[] = []
    const start = Math.ceil(minD / s) * s
    for (let v = start; v <= maxD + s * 1e-6; v += s) {
      const clean = Math.abs(v) < 1e-9 ? 0 : Math.round(v * 1e6) / 1e6
      out.push(clean)
      if (out.length > 64) break
    }
    return out
  }
  return fn
}
import {
  MIN_WINDOW_DAYS,
  archiveWindow,
  axisLabel,
  bucketLabel,
  bucketSummary,
  bucketTotal,
  buildBuckets,
  chooseUnit,
  formatDay,
  fromEpochDay,
  locateSplit,
  placeWindow,
  revealBucket,
  toEpochPosition,
  zoomWindow,
  type FlowUnit,
  type FlowWindow,
} from './replyActivity'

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
  const size = 6
  const tile = document.createElement('canvas')
  tile.width = size
  tile.height = size
  const tctx = tile.getContext('2d')
  if (!tctx) return lineColor
  tctx.fillStyle = bgColor
  tctx.fillRect(0, 0, size, size)
  tctx.strokeStyle = lineColor
  tctx.lineWidth = 1.15
  tctx.beginPath()
  // The same diagonal in the neighbouring tiles keeps the line unbroken across tile edges.
  for (const shift of [-size, 0, size]) {
    tctx.moveTo(shift - 1, size + 1)
    tctx.lineTo(shift + size + 1, -1)
  }
  tctx.stroke()
  return ctx.createPattern(tile, 'repeat') ?? lineColor
}

const MARGIN = { left: 46, right: 16, top: 22, bottom: 36 }
const ZOOM_STEP = 0.6
const UNIT_WORD: Record<FlowUnit, { bar: string; genitive: string }> = {
  day: { bar: 'день', genitive: 'дня' },
  week: { bar: 'неделя', genitive: 'недели' },
  month: { bar: 'месяц', genitive: 'месяца' },
}

/**
 * Replies per day over the whole archive, drawn on <canvas> with d3-scale.
 * Up, solid = answered (slate before the split, teal after); up, hatched = unknown;
 * down, outlined = no reply; empty baseline = no messages in the archive.
 * The canvas is decorative for assistive tech: a native range input over it is the one
 * keyboard and screen-reader control, so arrows, Home/End and PageUp/PageDown are built in.
 */
export function LargeArchiveFlowChart({
  days,
  splitAtIso,
  height = 240,
  ariaLabel,
  onOpenMessage,
}: {
  days: ReplyActivityDay[]
  splitAtIso?: string | null
  height?: number
  ariaLabel: string
  onOpenMessage?: (messageId: string) => void
}) {
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const baseCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const paletteRef = useRef<ThemePalette | null>(null)
  const canvasLeftRef = useRef<number | null>(null)
  const hoveredIdxRef = useRef<number | null>(null)
  const selectedIdxRef = useRef<number>(0)
  const [width, setWidth] = useState(760)
  const [themeTick, setThemeTick] = useState(0)
  const [requestedView, setRequestedView] = useState<FlowWindow | null>(null)
  const [selectedDay, setSelectedDay] = useState<number | null>(null)
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null)

  const archive = useMemo(() => archiveWindow(days), [days])
  const view = requestedView
    ? placeWindow(archive, requestedView.from, requestedView.to - requestedView.from)
    : archive
  const totalDays = archive.to - archive.from
  const span = view.to - view.from
  const isZoomed = span < totalDays
  const plotWidth = Math.max(120, width - MARGIN.left - MARGIN.right)
  const unit = chooseUnit(span, plotWidth)
  const buckets = useMemo(() => buildBuckets(days, unit), [days, unit])
  const firstIdx = Math.max(
    0,
    buckets.findIndex((b) => b.endDay > view.from),
  )
  let lastIdx = firstIdx
  while (lastIdx + 1 < buckets.length && buckets[lastIdx + 1].startDay < view.to) lastIdx += 1
  const visible = useMemo(
    () => buckets.slice(firstIdx, lastIdx + 1),
    [buckets, firstIdx, lastIdx],
  )
  // The cursor never leaves the visible window, so the details line always describes a drawn bar.
  const cursorDay = Math.min(view.to - 1, Math.max(view.from, selectedDay ?? archive.to - 1))
  const selectedIdx = Math.max(
    0,
    buckets.findIndex((b) => cursorDay >= b.startDay && cursorDay < b.endDay),
  )
  const split = splitAtIso ? toEpochPosition(splitAtIso) : null

  const [dpr, setDpr] = useState(() =>
    typeof window !== 'undefined' ? Math.min(3, window.devicePixelRatio || 1) : 1,
  )

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`)
    const update = () => setDpr(Math.min(3, window.devicePixelRatio || 1))
    query.addEventListener?.('change', update)
    window.addEventListener('resize', update)
    return () => {
      query.removeEventListener?.('change', update)
      window.removeEventListener('resize', update)
    }
  }, [dpr])

  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return
    const obs = new MutationObserver(() => setThemeTick((t) => t + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => obs.disconnect()
  }, [])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const measure = () => {
      const next = Math.max(240, Math.floor(el.clientWidth || 760))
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

  const scales = useMemo(() => {
    const maxUp = Math.max(
      1,
      ...visible.map((b) => b.answered + b.outcomeUnknown + b.unresolvedSender),
    )
    const maxDown = Math.max(1, ...visible.map((b) => b.unanswered))
    const x = makeBandScale(
      visible.length,
      MARGIN.left,
      MARGIN.left + plotWidth,
      visible.length > 60 ? 0.12 : 0.24,
    )
    const y = makeLinearScale(-maxDown * 1.1, maxUp * 1.1, height - MARGIN.bottom, MARGIN.top)
    return { x, y }
  }, [visible, plotWidth, height])

  hoveredIdxRef.current = hoveredIdx
  selectedIdxRef.current = selectedIdx

  const compositeOverlay = useCallback(
    (hover: number | null, sel: number) => {
      const canvas = canvasRef.current
      const offscreen = baseCanvasRef.current
      if (!canvas || !offscreen || visible.length === 0) return
      if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return
      const ctx = canvas.getContext('2d')
      if (!ctx) return

      const effectiveDpr = Math.min(3, window.devicePixelRatio || dpr)
      const pixelW = Math.round(width * effectiveDpr)
      const pixelH = Math.round(height * effectiveDpr)
      if (canvas.width !== pixelW || canvas.height !== pixelH) {
        canvas.width = pixelW
        canvas.height = pixelH
      }
      ctx.setTransform(effectiveDpr, 0, 0, effectiveDpr, 0, 0)
      ctx.clearRect(0, 0, width, height)

      const t = paletteRef.current ?? readThemePalette()
      const { x } = scales
      const plotBottom = height - MARGIN.bottom
      const band = (idx: number, alpha: number) => {
        const left = x(idx - firstIdx)
        if (left === undefined) return
        ctx.globalAlpha = alpha
        ctx.fillStyle = t.wash
        ctx.fillRect(left - 1, MARGIN.top, x.bandwidth() + 2, plotBottom - MARGIN.top)
        ctx.globalAlpha = 1
      }
      if (hover !== null && hover !== sel) band(hover, 0.6)
      band(sel, 1)
      ctx.drawImage(offscreen, 0, 0, width, height)
    },
    [visible.length, firstIdx, width, height, scales, dpr],
  )

  // Render the expensive static chart (gridlines, bars, hatch pattern, silence gaps, split, axes)
  // onto an offscreen canvas ONLY when data, layout, split, or theme actually change.
  useEffect(() => {
    if (visible.length === 0) return
    if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return
    const offscreen = baseCanvasRef.current ?? document.createElement('canvas')
    baseCanvasRef.current = offscreen
    const ctx = offscreen.getContext('2d')
    if (!ctx) return

    const effectiveDpr = Math.min(3, window.devicePixelRatio || dpr)
    const pixelW = Math.round(width * effectiveDpr)
    const pixelH = Math.round(height * effectiveDpr)
    if (offscreen.width !== pixelW || offscreen.height !== pixelH) {
      offscreen.width = pixelW
      offscreen.height = pixelH
    }
    ctx.setTransform(effectiveDpr, 0, 0, effectiveDpr, 0, 0)
    ctx.clearRect(0, 0, width, height)

    const t = readThemePalette()
    paletteRef.current = t
    const { x, y } = scales
    const plotBottom = height - MARGIN.bottom
    const zeroY = Math.round(y(0)) + 0.5
    const hatch = makeHatchPattern(ctx, t.ink3, t.surface)

    ctx.font = '12px "IBM Plex Mono", ui-monospace, monospace'
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    for (const tick of y.ticks(5).filter(Number.isInteger)) {
      const py = Math.round(y(tick)) + 0.5
      ctx.strokeStyle = tick === 0 ? t.line2 : t.line
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(MARGIN.left, py)
      ctx.lineTo(width - MARGIN.right, py)
      ctx.stroke()
      ctx.fillStyle = t.ink3
      ctx.fillText(Math.abs(tick).toLocaleString('ru-RU'), MARGIN.left - 8, py)
    }

    const bw = Math.max(1, Math.min(30, x.bandwidth()))
    const inset = (x.bandwidth() - bw) / 2
    visible.forEach((b, i) => {
      const bx = (x(i) ?? 0) + inset
      if (b.answered > 0) {
        const top = y(b.answered)
        ctx.fillStyle = split === null || b.startDay >= split ? t.accent : t.early
        ctx.fillRect(bx, top, bw, Math.max(1, zeroY - top))
      }
      const unknown = b.outcomeUnknown + b.unresolvedSender
      if (unknown > 0) {
        const top = y(b.answered + unknown)
        const h = Math.max(2, y(b.answered) - top)
        ctx.fillStyle = hatch
        ctx.fillRect(bx, top, bw, h)
        ctx.strokeStyle = t.ink3
        ctx.strokeRect(bx + 0.5, top + 0.5, Math.max(1, bw - 1), Math.max(1, h - 1))
      }
      if (b.unanswered > 0) {
        const h = Math.max(2, y(-b.unanswered) - zeroY)
        ctx.fillStyle = t.hole
        ctx.fillRect(bx, zeroY, bw, h)
        ctx.strokeStyle = t.ink3
        ctx.strokeRect(bx + 0.5, zeroY + 0.5, Math.max(1, bw - 1), Math.max(1, h - 1))
      }
    })

    ctx.font = '12px "IBM Plex Sans", system-ui, sans-serif'
    ctx.fillStyle = t.ink3
    ctx.textAlign = 'center'
    for (let i = 0; i < visible.length; i += 1) {
      if (bucketTotal(visible[i]) > 0) continue
      let end = i
      while (end + 1 < visible.length && bucketTotal(visible[end + 1]) === 0) end += 1
      const left = x(i) ?? 0
      const right = (x(end) ?? 0) + x.bandwidth()
      const length = `${visible[end].endDay - visible[i].startDay} дн.`
      const text = [`нет сообщений: ${length}`, length].find(
        (option) => right - left >= ctx.measureText(option).width + 12,
      )
      if (text) ctx.fillText(text, (left + right) / 2, zeroY - 12)
      i = end
    }

    const cut = locateSplit(visible, split)
    if (cut) {
      const px = Math.round((x(cut.index) ?? 0) + x.bandwidth() * cut.share) + 0.5
      ctx.strokeStyle = t.ink2
      ctx.beginPath()
      ctx.moveTo(px, MARGIN.top - 4)
      ctx.lineTo(px, plotBottom)
      ctx.stroke()
      ctx.fillStyle = t.ink2
      ctx.textAlign = px > width / 2 ? 'right' : 'left'
      ctx.fillText('граница периодов', px + (px > width / 2 ? -6 : 6), 9)
    }

    ctx.textAlign = 'center'
    ctx.textBaseline = 'top'
    ctx.fillStyle = t.ink3
    const step = Math.max(1, Math.ceil(visible.length / Math.max(2, Math.floor(plotWidth / 68))))
    let shownYear = 0
    for (let i = 0; i < visible.length; i += step) {
      const center = (x(i) ?? 0) + x.bandwidth() / 2
      const cx = Math.min(width - 28, Math.max(28, center))
      ctx.fillText(axisLabel(visible[i], unit), cx, plotBottom + 6)
      const year = fromEpochDay(visible[i].startDay).getUTCFullYear()
      if (year !== shownYear) ctx.fillText(String(year), cx, plotBottom + 20)
      shownYear = year
    }
    canvasLeftRef.current = null
    compositeOverlay(hoveredIdxRef.current, selectedIdxRef.current)
  }, [visible, width, height, plotWidth, scales, unit, split, themeTick, dpr, compositeOverlay])

  // Fast composite pass on hover/selection: draw 1-2 highlight bands underneath a single GPU blit
  // of the cached static chart — zero canvas reallocation or style reads on pointermove.
  useEffect(() => {
    compositeOverlay(hoveredIdx, selectedIdx)
  }, [compositeOverlay, hoveredIdx, selectedIdx])

  if (buckets.length === 0) return null

  const refreshCanvasLeft = () => {
    const canvas = canvasRef.current
    canvasLeftRef.current = canvas ? canvas.getBoundingClientRect().left : null
  }

  const locate = (clientX: number): number | null => {
    const canvas = canvasRef.current
    if (!canvas) return null
    if (canvasLeftRef.current === null) {
      canvasLeftRef.current = canvas.getBoundingClientRect().left
    }
    const px = clientX - canvasLeftRef.current
    if (px < MARGIN.left || px > MARGIN.left + plotWidth) return null
    const rel = Math.floor(((px - MARGIN.left) / plotWidth) * visible.length)
    return firstIdx + Math.min(visible.length - 1, rel)
  }

  const select = (idx: number) => {
    const bucket = buckets[idx]
    setHoveredIdx(null)
    setSelectedDay(Math.max(archive.from, bucket.startDay))
    if (isZoomed) setRequestedView(revealBucket(archive, view, bucket))
  }

  const zoom = (factor: number) => {
    setRequestedView(zoomWindow(archive, view, factor, cursorDay))
  }

  const selected = buckets[selectedIdx]
  const shown = (hoveredIdx !== null && buckets[hoveredIdx]) || selected
  const viewLabel = `${formatDay(view.from)} — ${formatDay(view.to - 1)}`

  return (
    <div ref={wrapRef} className="hx-flow-canvas-wrap">
      <div className="hx-flow-canvas-stage" style={{ height }}>
        <canvas
          ref={canvasRef}
          aria-hidden="true"
          style={{ width: '100%', height: `${height}px`, display: 'block', cursor: 'pointer' }}
          onPointerEnter={refreshCanvasLeft}
          onPointerMove={(e) => {
            if (e.pointerType === 'mouse') setHoveredIdx(locate(e.clientX))
          }}
          onPointerLeave={() => {
            canvasLeftRef.current = null
            setHoveredIdx(null)
          }}
          onClick={(e) => {
            refreshCanvasLeft()
            const idx = locate(e.clientX)
            if (idx !== null) select(idx)
          }}
        />
        <input
          type="range"
          className="sr-only"
          min={0}
          max={buckets.length - 1}
          step={1}
          value={selectedIdx}
          aria-label={ariaLabel}
          aria-valuetext={`${bucketLabel(selected, unit)}: ${bucketSummary(selected)}`}
          onChange={(e) => select(Number(e.target.value))}
        />
      </div>

      <div className="hx-flow-zoom-bar">
        <span className="hx-flow-zoom-meta">
          Столбик — {UNIT_WORD[unit].bar}. Показано: {viewLabel}
        </span>
        {totalDays > MIN_WINDOW_DAYS ? (
          <div className="hx-flow-zoom-actions" role="group" aria-label="Масштаб">
            <button type="button" onClick={() => zoom(ZOOM_STEP)} disabled={span <= MIN_WINDOW_DAYS}>
              Приблизить
            </button>
            <button type="button" onClick={() => zoom(1 / ZOOM_STEP)} disabled={!isZoomed}>
              Отдалить
            </button>
            <button type="button" onClick={() => setRequestedView(null)} disabled={!isZoomed}>
              Весь период
            </button>
          </div>
        ) : null}
        {isZoomed ? (
          <input
            type="range"
            className="hx-flow-pan"
            min={archive.from}
            max={archive.to - span}
            step={1}
            value={view.from}
            aria-label="Какой период показан"
            aria-valuetext={viewLabel}
            onChange={(e) =>
              setRequestedView(placeWindow(archive, Number(e.target.value), span))
            }
          />
        ) : null}
      </div>

      <div className="hx-chart-hover-strip hx-flow-strip">
        <span>
          <b>{bucketLabel(shown, unit)}</b>: {bucketSummary(shown)}
        </span>
        {onOpenMessage && selected.firstMessageId ? (
          <button
            type="button"
            className="secondary-small"
            onClick={() => selected.firstMessageId && onOpenMessage(selected.firstMessageId)}
          >
            Открыть первое сообщение {UNIT_WORD[unit].genitive}
          </button>
        ) : null}
      </div>
    </div>
  )
}
