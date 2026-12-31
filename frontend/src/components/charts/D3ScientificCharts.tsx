import { max, min } from 'd3-array'
import { scaleLinear, scalePoint } from 'd3-scale'
import { area, curveStepAfter, line } from 'd3-shape'
import { useMemo, useState } from 'react'

import { MarkHint } from '../ui/MarkHint'
import { numRu } from '../ui/methodLabels'
import { ScrollArea } from '../ui/ScrollArea'

export type DotCiRow = {
  id: string
  label: string
  sublabel?: string
  value: number
  low?: number | null
  high?: number | null
  valueText: string
  tone?: 'accent' | 'con' | 'pro' | 'ink' | 'muted'
  detail?: string
}

/**
 * Interactive Dot-and-CI Forest Chart powered by d3-scale.
 * Solid circle = interval available (or explicit solid mode); hollow circle = point-only diagnostic (epistemic honesty).
 */
export function DotCiForestChart({
  rows,
  minValue,
  maxValue,
  zeroValue = 0,
  axisTicks,
  solidWithoutCi = false,
  ariaLabel,
}: {
  rows: DotCiRow[]
  minValue?: number
  maxValue?: number
  zeroValue?: number
  /** `short` replaces the label on a phone, where long words would overlap. */
  axisTicks?: Array<{ value: number; label: string; short?: string }>
  solidWithoutCi?: boolean
  ariaLabel: string
}) {
  const [hoveredId, setHoveredId] = useState<string | null>(null)

  const { scale, loBound, hiBound, ticks } = useMemo(() => {
    const allVals: number[] = [zeroValue]
    for (const r of rows) {
      allVals.push(r.value)
      if (typeof r.low === 'number') allVals.push(r.low)
      if (typeof r.high === 'number') allVals.push(r.high)
    }
    const rawMin = minValue ?? Math.min(...allVals)
    const rawMax = maxValue ?? Math.max(...allVals)
    const span = Math.max(0.01, rawMax - rawMin)
    const pad = minValue === undefined && maxValue === undefined ? span * 0.1 : 0
    const lo = rawMin - pad
    const hi = rawMax + pad
    const sc = scaleLinear().domain([lo, hi]).range([0, 100]).clamp(true)
    const resolvedTicks: Array<{ value: number; label: string; short?: string }> =
      axisTicks ??
      sc.ticks(4).map((t) => ({
        value: t,
        label: t === 0 ? '0' : t > 0 ? `+${Number(t.toFixed(2))}` : `${Number(t.toFixed(2))}`,
      }))
    return { scale: sc, loBound: lo, hiBound: hi, ticks: resolvedTicks }
  }, [rows, minValue, maxValue, zeroValue, axisTicks])

  if (rows.length === 0) return null

  const zeroPct = scale(zeroValue)
  const colorVar = (tone?: DotCiRow['tone']) => {
    if (tone === 'accent') return 'var(--accent)'
    if (tone === 'con') return 'var(--con)'
    if (tone === 'pro') return 'var(--pro)'
    if (tone === 'muted') return 'var(--ink-3)'
    return 'var(--ink-2)'
  }

  const activeRow = rows.find((r) => r.id === hoveredId) ?? null

  return (
    <div className="hx-dci-wrap" role="group" aria-label={ariaLabel}>
      <div className="hx-dci-grid">
        {rows.map((row) => {
          const hasCi = typeof row.low === 'number' && typeof row.high === 'number'
          const xPct = scale(row.value)
          const loPct = hasCi ? scale(row.low!) : xPct
          const hiPct = hasCi ? scale(row.high!) : xPct
          const col = colorVar(row.tone)
          const isSolid = hasCi || solidWithoutCi

          return (
            <div
              key={row.id}
              className={`hx-dci-row${hoveredId === row.id ? ' active' : ''}`}
              onMouseEnter={() => setHoveredId(row.id)}
              onMouseLeave={() => setHoveredId(null)}
            >
              <span className="hx-dci-lbl">
                <span>{row.label}</span>
                {row.sublabel ? <small>{row.sublabel}</small> : null}
              </span>
              <span className="hx-dci-track">
                <span className="hx-dci-zero" style={{ left: `${zeroPct}%` }} />
                {hasCi ? (
                  <span
                    className="hx-dci-ci"
                    style={{
                      left: `${Math.min(loPct, hiPct)}%`,
                      width: `${Math.max(0.6, Math.abs(hiPct - loPct))}%`,
                      background: col,
                    }}
                  />
                ) : null}
                <span
                  className={`hx-dci-dot${isSolid ? ' solid' : ' hollow'}`}
                  style={{
                    left: `${xPct}%`,
                    ...(isSolid ? { background: col } : { borderColor: col }),
                  }}
                />
              </span>
              <span className={`hx-dci-val${isSolid ? '' : ' muted'}`}>{row.valueText}</span>
            </div>
          )
        })}

        <span />
        <span className="hx-dci-axis" aria-hidden="true">
          {ticks
            .filter((t) => t.value >= loBound - 1e-6 && t.value <= hiBound + 1e-6)
            .map((t, idx) => (
              <span key={`${t.value}-${idx}`} style={{ left: `${scale(t.value)}%` }}>
                {t.short ? (
                  <>
                    <span className="hx-tick-long">{t.label}</span>
                    <span className="hx-tick-short">{t.short}</span>
                  </>
                ) : (
                  t.label
                )}
              </span>
            ))}
        </span>
        <span />
      </div>

      {/* Always here, so pointing at a mark does not move the page. */}
      <div className="hx-chart-hover-strip" role="status">
        {activeRow ? (
          <>
            <b>{activeRow.label}</b>: <span className="hx-num">{activeRow.valueText}</span>
            {typeof activeRow.low === 'number' && typeof activeRow.high === 'number'
              ? ` · интервал от ${numRu(activeRow.low, 3)} до ${numRu(activeRow.high, 3)}`
              : ' · точечная диагностика без доверительного интервала'}
            {activeRow.detail ? ` · ${activeRow.detail}` : ''}
          </>
        ) : (
          <MarkHint on="на строку" what="точное значение" opens={false} />
        )}
      </div>
    </div>
  )
}

export type SurvivalPoint = {
  timeMinutes: number
  survival: number
  ciLow?: number | null
  ciHigh?: number | null
}

/**
 * Interactive Kaplan-Meier step-function survival curve powered by d3-scale + d3-shape (curveStepAfter).
 */
export function KaplanMeierCurveChart({
  points,
  medianMinutes,
  ariaLabel,
}: {
  points: SurvivalPoint[]
  medianMinutes?: number | null
  ariaLabel: string
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const chart = useMemo(() => {
    if (points.length === 0) return null
    const sorted = [...points].sort((a, b) => a.timeMinutes - b.timeMinutes)
    const series: SurvivalPoint[] =
      sorted[0].timeMinutes > 0
        ? [{ timeMinutes: 0, survival: 1, ciLow: 1, ciHigh: 1 }, ...sorted]
        : sorted

    const W = 620
    const H = 290
    const L = 64
    const R = 24
    const T = 18
    const B = 56
    const maxT = Math.max(1, max(series, (d) => d.timeMinutes) ?? 10)
    const x = scaleLinear().domain([0, maxT * 1.08]).range([L, W - R])
    const y = scaleLinear().domain([0, 1]).range([H - B, T])

    const lineGen = line<SurvivalPoint>()
      .x((d) => x(d.timeMinutes))
      .y((d) => y(d.survival))
      .curve(curveStepAfter)

    const hasCi = series.some((d) => typeof d.ciLow === 'number' && typeof d.ciHigh === 'number')
    const areaGen = hasCi
      ? area<SurvivalPoint>()
          .x((d) => x(d.timeMinutes))
          .y0((d) => y(typeof d.ciLow === 'number' ? d.ciLow : d.survival))
          .y1((d) => y(typeof d.ciHigh === 'number' ? d.ciHigh : d.survival))
          .curve(curveStepAfter)
      : null

    return {
      W,
      H,
      L,
      R,
      T,
      B,
      series,
      x,
      y,
      xTicks: x.ticks(6),
      linePath: lineGen(series) ?? '',
      areaPath: areaGen ? areaGen(series) ?? '' : '',
    }
  }, [points])

  if (!chart) return null

  const activePt = hoverIdx !== null ? chart.series[hoverIdx] : null

  return (
    <div className="hx-km-wrap">
      <ScrollArea label={ariaLabel}>
        <svg viewBox={`0 0 ${chart.W} ${chart.H}`} className="hx-km-svg" role="img" aria-label={ariaLabel}>
          {[0, 0.25, 0.5, 0.75, 1].map((s) => (
            <g key={s}>
              <line x1={chart.L} x2={chart.W - chart.R} y1={chart.y(s)} y2={chart.y(s)} stroke="var(--line)" />
              <text x={chart.L - 8} y={chart.y(s) + 6} textAnchor="end" fontSize="17" fill="var(--ink-3)">
                {Math.round(s * 100)}%
              </text>
            </g>
          ))}

          {chart.areaPath ? <path d={chart.areaPath} fill="var(--wash)" opacity="0.85" /> : null}
          <path d={chart.linePath} fill="none" stroke="var(--accent)" strokeWidth="2.8" />

          {typeof medianMinutes === 'number' && !Number.isNaN(medianMinutes) ? (
            <g>
              <line
                x1={chart.x(medianMinutes)}
                x2={chart.x(medianMinutes)}
                y1={chart.y(0.5)}
                y2={chart.y(0)}
                stroke="var(--ink)"
                strokeDasharray="3 3"
              />
              <circle cx={chart.x(medianMinutes)} cy={chart.y(0.5)} r={4.5} fill="var(--ink)" />
              <text
                x={Math.min(chart.x(medianMinutes) + 10, chart.W - 180)}
                y={chart.y(0.5) - 8}
                fontSize="17"
                fontWeight="600"
                fill="var(--ink)"
              >
                половина: {numRu(medianMinutes, 0)} мин
              </text>
            </g>
          ) : null}

          {chart.xTicks.map((t) => (
            <text key={t} x={chart.x(t)} y={chart.H - 32} textAnchor="middle" fontSize="17" fill="var(--ink-3)">
              {t}
            </text>
          ))}
          <text x={(chart.L + chart.W - chart.R) / 2} y={chart.H - 7} textAnchor="middle" fontSize="17" fill="var(--ink-3)">
            минут после реплики
          </text>

          {/* Interactive points */}
          {chart.series.map((pt, idx) => (
            <circle
              key={`${pt.timeMinutes}-${idx}`}
              cx={chart.x(pt.timeMinutes)}
              cy={chart.y(pt.survival)}
              r={hoverIdx === idx ? 5.5 : 3.2}
              fill={hoverIdx === idx ? 'var(--accent)' : 'var(--surface)'}
              stroke="var(--accent)"
              strokeWidth="2"
              style={{ cursor: 'pointer' }}
              onMouseEnter={() => setHoverIdx(idx)}
              onMouseLeave={() => setHoverIdx(null)}
            >
              <title>
                {numRu(pt.timeMinutes, 1)} мин, ждут ответа {numRu(pt.survival * 100, 1)} %
              </title>
            </circle>
          ))}
        </svg>
      </ScrollArea>

      <div className="hx-chart-hover-strip" role="status">
        {activePt ? (
          <>
            Через <b>{numRu(activePt.timeMinutes, 1)} мин</b> всё ещё ждут ответа{' '}
            <b className="hx-num">{numRu(activePt.survival * 100, 1)} %</b>
            {typeof activePt.ciLow === 'number' && typeof activePt.ciHigh === 'number'
              ? `, интервал от ${numRu(activePt.ciLow * 100, 1)} до ${numRu(activePt.ciHigh * 100, 1)} %`
              : ''}
          </>
        ) : (
          <MarkHint on="на точку" what="точное значение" opens={false} />
        )}
      </div>
    </div>
  )
}

/* WCAG contrast helper for Light/Dark heatmaps */
function srgbLin(c: number): number {
  const v = c / 255
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
}
function hexRgb(hex: string): [number, number, number] {
  return [
    parseInt(hex.slice(1, 3), 16),
    parseInt(hex.slice(3, 5), 16),
    parseInt(hex.slice(5, 7), 16),
  ]
}
function lum(rgb: [number, number, number]): number {
  return 0.2126 * srgbLin(rgb[0]) + 0.7152 * srgbLin(rgb[1]) + 0.0722 * srgbLin(rgb[2])
}
function cr(a: number, b: number): number {
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}
function heatShade(ratio: number, tone: 'accent' | 'pro', isDark: boolean) {
  const palette = {
    accent: isDark ? '#3fa9ab' : '#0a6a72',
    pro: isDark ? '#639af0' : '#2660b4',
  }
  const acc = hexRgb(palette[tone])
  const surf = hexRgb(isDark ? '#18242b' : '#ffffff')
  const onL = lum(hexRgb(isDark ? '#08191c' : '#ffffff'))
  const inkL = lum(hexRgb(isDark ? '#e4ecee' : '#15232b'))
  let k = (14 + Math.max(0, Math.min(1, ratio)) * 86) / 100
  const mixL = (t: number) =>
    lum([acc[0] * t + surf[0] * (1 - t), acc[1] * t + surf[1] * (1 - t), acc[2] * t + surf[2] * (1 - t)])
  while (Math.max(cr(onL, mixL(k)), cr(inkL, mixL(k))) < 4.55 && k < 1) {
    k = Math.min(1, k + 0.02)
  }
  const bgL = mixL(k)
  return {
    pct: `${Math.round(k * 100)}%`,
    fg: cr(onL, bgL) >= cr(inkL, bgL) ? 'var(--on)' : 'var(--ink)',
  }
}

/**
 * WCAG-shaded matrix heatmap (null cells render hatched = unknown/empty month).
 * The cells open nothing, so it is a plain table: no stops for Tab except the scrolling itself.
 */
export function InteractiveHeatmapGrid({
  rows,
  cols,
  values,
  tone = 'accent',
  formatCell,
  ariaLabel,
  minColumnWidth = 40,
}: {
  rows: string[]
  cols: string[]
  values: Array<Array<number | null>>
  tone?: 'accent' | 'pro'
  formatCell?: (v: number) => string
  ariaLabel: string
  /** Wide enough for the column names. */
  minColumnWidth?: number
}) {
  const [hoverCell, setHoverCell] = useState<{ r: number; c: number; v: number | null } | null>(null)
  const maxVal = Math.max(
    1,
    ...values.flatMap((row) => row.filter((v): v is number => typeof v === 'number' && !Number.isNaN(v))),
  )
  const formatted = (v: number) => (formatCell ? formatCell(v) : v)

  return (
    <div className="hx-hmat-wrap">
      <ScrollArea className="hx-hmat-scroll" label={ariaLabel}>
        <div
          className="hx-hmat named"
          style={{
            gridTemplateColumns: `minmax(120px, 1.4fr) repeat(${cols.length}, minmax(${minColumnWidth}px, 1fr))`,
          }}
          role="table"
          aria-label={ariaLabel}
          onMouseLeave={() => setHoverCell(null)}
        >
          <div className="hx-dm-row" role="row">
            <span className="hx-hmat-row-lbl" role="columnheader" />
            {cols.map((c, idx) => (
              <span key={idx} className="hx-hmat-col" role="columnheader">
                {c}
              </span>
            ))}
          </div>

          {rows.map((r, ri) => (
            <div className="hx-dm-row" key={ri} role="row">
              <span className="hx-hmat-row-lbl" role="rowheader" title={r}>
                {r}
              </span>
              {cols.map((_, ci) => {
                const v = values[ri]?.[ci] ?? null
                const point = () => setHoverCell({ r: ri, c: ci, v })
                if (v === null) {
                  return (
                    <span key={ci} role="cell" className="hx-hmat-cell hatched" onMouseEnter={point}>
                      <span className="sr-only">нет данных</span>
                    </span>
                  )
                }
                const light = v > 0 ? heatShade(v / maxVal, tone, false) : null
                const dark = v > 0 ? heatShade(v / maxVal, tone, true) : null
                return (
                  <span
                    key={ci}
                    role="cell"
                    className={`hx-hmat-cell${v > 0 ? ` hx-hc tone-${tone}` : ' zero'}`}
                    style={
                      light && dark
                        ? ({
                            '--k': light.pct,
                            '--kt': light.fg,
                            '--kd': dark.pct,
                            '--kdt': dark.fg,
                          } as React.CSSProperties)
                        : undefined
                    }
                    onMouseEnter={point}
                  >
                    {v > 0 ? (
                      formatted(v)
                    ) : (
                      <>
                        <span aria-hidden="true">·</span>
                        <span className="sr-only">0</span>
                      </>
                    )}
                  </span>
                )
              })}
            </div>
          ))}
        </div>
      </ScrollArea>

      {/* Always here, so pointing at a cell does not move the page. */}
      <p className="hx-chart-hover-strip">
        {hoverCell ? (
          <>
            <b>{rows[hoverCell.r]}</b> · {cols[hoverCell.c]}:{' '}
            {hoverCell.v === null ? 'нет данных' : formatted(hoverCell.v)}
          </>
        ) : (
          <MarkHint on="на клетку" what="её строку и столбец" opens={false} />
        )}
      </p>
    </div>
  )
}

export type LineSeriesDef = {
  id: string
  label: string
  tone: 'accent' | 'con' | 'pro' | 'ink'
  dashed?: boolean
  values: number[]
}

const MIN_LINE_SPAN = 0.05

/**
 * Interactive Multi-Series Line Trajectory Chart built with d3-scale (scalePoint + scaleLinear) & d3-shape (line).
 * Pure SVG + CSS design tokens -> instant Dark/Light reactivity, crosshair hover strip, zero external runtime.
 */
export function MultiSeriesLineChart({
  labels,
  series,
  ariaLabel,
  yUnit,
}: {
  labels: string[]
  series: LineSeriesDef[]
  ariaLabel: string
  yUnit?: string
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const chart = useMemo(() => {
    const W = 740
    const H = 224
    const L = 52
    const R = 18
    const T = 20
    const B = 36
    const allVals = series.flatMap((s) => s.values).filter((v) => Number.isFinite(v))
    const loRaw = min(allVals) ?? 0
    const hiRaw = max(allVals) ?? 1
    const rawSpan = Math.max(0, hiRaw - loRaw)
    // Never zoom in further than this, or noise around zero would look like a trend.
    const shownSpan = Math.max(MIN_LINE_SPAN, rawSpan) * 1.28
    const pad = (shownSpan - rawSpan) / 2
    const x = scalePoint<number>()
      .domain(labels.map((_, i) => i))
      .range([L, W - R])
      .padding(0.25)
    const y = scaleLinear()
      .domain([loRaw - pad, hiRaw + pad])
      .range([H - B, T])
      .nice()
    const pathGen = line<number>()
      .x((_, i) => x(i) ?? L)
      .y((v) => y(v))
    const yTicks = y.ticks(4)
    // As many decimals as the step needs, so two ticks never get the same label.
    const step = yTicks.length > 1 ? yTicks[1] - yTicks[0] : 1
    const yDecimals = Math.max(0, -Math.floor(Math.log10(step) + 1e-9))
    return { W, H, L, R, T, B, x, y, yTicks, pathGen, yDecimals }
  }, [labels, series])

  if (labels.length === 0 || series.length === 0) return null

  const toneColor = (tone: LineSeriesDef['tone']) => {
    if (tone === 'con') return 'var(--con)'
    if (tone === 'pro') return 'var(--pro)'
    if (tone === 'ink') return 'var(--ink)'
    return 'var(--accent)'
  }

  const labelStep = Math.max(1, Math.ceil(labels.length / 8))
  const activeIdx = hoverIdx ?? labels.length - 1

  return (
    <div className="hx-d3-chart">
      <div className="hx-line-legend">
        {series.map((s) => (
          <span key={s.id} className="hx-line-legend-item">
            <i
              style={{
                borderTop: `2.5px ${s.dashed ? 'dashed' : 'solid'} ${toneColor(s.tone)}`,
              }}
            />
            {s.label}
          </span>
        ))}
      </div>

      <svg
        viewBox={`0 0 ${chart.W} ${chart.H}`}
        className="hx-d3-svg"
        role="img"
        aria-label={ariaLabel}
      >
        {chart.yTicks.map((tick) => {
          const py = chart.y(tick)
          return (
            <g key={tick}>
              <line
                x1={chart.L}
                x2={chart.W - chart.R}
                y1={py}
                y2={py}
                stroke={tick === 0 ? 'var(--line-2)' : 'var(--line)'}
                strokeDasharray={tick === 0 ? undefined : '2 3'}
              />
              <text
                x={chart.L - 8}
                y={py + 4}
                textAnchor="end"
                fontSize="12"
                fill="var(--ink-3)"
                style={{ fontVariantNumeric: 'tabular-nums' }}
              >
                {tick.toFixed(chart.yDecimals)}
              </text>
            </g>
          )
        })}

        {yUnit ? (
          <text x={chart.L} y={12} fontSize="12" fill="var(--ink-3)">
            {yUnit}
          </text>
        ) : null}

        {hoverIdx !== null && chart.x(hoverIdx) !== undefined ? (
          <line
            x1={chart.x(hoverIdx)}
            x2={chart.x(hoverIdx)}
            y1={chart.T}
            y2={chart.H - chart.B}
            stroke="var(--line-2)"
            strokeDasharray="3 3"
          />
        ) : null}

        {series.map((s) => {
          const d = chart.pathGen(s.values) ?? ''
          const color = toneColor(s.tone)
          return (
            <g key={s.id}>
              <path
                d={d}
                fill="none"
                stroke={color}
                strokeWidth={s.dashed ? 2 : 2.5}
                strokeDasharray={s.dashed ? '6 4' : undefined}
              />
              {s.values.map((v, idx) => {
                const cx = chart.x(idx) ?? chart.L
                const cy = chart.y(v)
                const isHover = hoverIdx === idx
                return (
                  <circle
                    key={`${s.id}-${idx}`}
                    cx={cx}
                    cy={cy}
                    r={isHover ? 5.5 : 3.5}
                    fill={isHover ? color : 'var(--surface)'}
                    stroke={color}
                    strokeWidth="2"
                  />
                )
              })}
            </g>
          )
        })}

        {labels.map((lbl, idx) => {
          const cx = chart.x(idx) ?? chart.L
          const colW = labels.length > 1 ? (chart.W - chart.L - chart.R) / labels.length : chart.W - chart.L - chart.R
          return (
            <g key={`${lbl}-${idx}`}>
              {idx % labelStep === 0 || idx === labels.length - 1 ? (
                <text
                  x={cx}
                  y={chart.H - 12}
                  textAnchor="middle"
                  fontSize="12"
                  fill="var(--ink-3)"
                >
                  {lbl}
                </text>
              ) : null}
              <rect
                x={cx - colW / 2}
                y={chart.T}
                width={Math.max(16, colW)}
                height={chart.H - chart.T - chart.B}
                fill="transparent"
                style={{ cursor: 'crosshair' }}
                onMouseEnter={() => setHoverIdx(idx)}
                onMouseLeave={() => setHoverIdx(null)}
              />
            </g>
          )
        })}
      </svg>

      <div className="hx-chart-hover-strip" role="status">
        <b>{labels[activeIdx]}</b>
        {series.map((s) => (
          <span key={s.id}>
            {' · '}
            {s.label}: <b className="hx-num">{s.values[activeIdx]?.toFixed(3) ?? '—'}</b>
          </span>
        ))}
      </div>
    </div>
  )
}
