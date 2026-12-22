import { useEffect, useRef, useState } from 'react'

export type ChartThemeTokens = {
  isDark: boolean
  paper: string
  surface: string
  sunk: string
  hole: string
  ink: string
  ink2: string
  ink3: string
  line: string
  line2: string
  accent: string
  accent2: string
  wash: string
  early: string
  pro: string
  con: string
  warn: string
  err: string
  sans: string
  mono: string
}

function readThemeTokens(): ChartThemeTokens {
  if (typeof window === 'undefined' || typeof document === 'undefined') {
    return {
      isDark: false,
      paper: '#fbfcfc',
      surface: '#ffffff',
      sunk: '#f1f4f4',
      hole: '#ffffff',
      ink: '#15232b',
      ink2: '#3f4f59',
      ink3: '#586771',
      line: '#d8dfe1',
      line2: '#aebac0',
      accent: '#0a6a72',
      accent2: '#07525a',
      wash: '#e0f0ef',
      early: '#7b8a94',
      pro: '#2660b4',
      con: '#a64504',
      warn: '#754700',
      err: '#9f1f18',
      sans: 'Golos Text, system-ui, sans-serif',
      mono: 'IBM Plex Mono, monospace',
    }
  }
  const root = document.documentElement
  const cs = getComputedStyle(root)
  const pick = (name: string, fallback: string) => cs.getPropertyValue(name).trim() || fallback
  return {
    isDark: root.dataset.theme === 'dark',
    paper: pick('--paper', '#fbfcfc'),
    surface: pick('--surface', '#ffffff'),
    sunk: pick('--sunk', '#f1f4f4'),
    hole: pick('--hole', '#ffffff'),
    ink: pick('--ink', '#15232b'),
    ink2: pick('--ink-2', '#3f4f59'),
    ink3: pick('--ink-3', '#586771'),
    line: pick('--line', '#d8dfe1'),
    line2: pick('--line-2', '#aebac0'),
    accent: pick('--accent', '#0a6a72'),
    accent2: pick('--accent-2', '#07525a'),
    wash: pick('--wash', '#e0f0ef'),
    early: pick('--early', '#7b8a94'),
    pro: pick('--pro', '#2660b4'),
    con: pick('--con', '#a64504'),
    warn: pick('--warn', '#754700'),
    err: pick('--err', '#9f1f18'),
    sans: pick('--sans', 'Golos Text, system-ui, sans-serif'),
    mono: pick('--mono', 'IBM Plex Mono, monospace'),
  }
}

type EChartsModule = typeof import('echarts/core')
let echartsPromise: Promise<EChartsModule> | null = null

async function loadECharts(): Promise<EChartsModule> {
  if (!echartsPromise) {
    echartsPromise = (async () => {
      const [core, charts, components, renderers] = await Promise.all([
        import('echarts/core'),
        import('echarts/charts'),
        import('echarts/components'),
        import('echarts/renderers'),
      ])
      core.use([
        charts.BarChart,
        charts.LineChart,
        charts.HeatmapChart,
        charts.ScatterChart,
        charts.CustomChart,
        components.GridComponent,
        components.TooltipComponent,
        components.DataZoomComponent,
        components.VisualMapComponent,
        components.MarkLineComponent,
        components.MarkAreaComponent,
        components.LegendComponent,
        renderers.CanvasRenderer,
      ])
      return core
    })()
  }
  return echartsPromise
}

function supportsCanvas(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return false
  try {
    const c = document.createElement('canvas')
    return Boolean(c.getContext && c.getContext('2d'))
  } catch {
    return false
  }
}

export type EChartOptionBuilder = (tokens: ChartThemeTokens) => Record<string, unknown>

export type EChartCanvasProps = {
  buildOption: EChartOptionBuilder
  height?: number
  ariaLabel: string
  className?: string
  onPointClick?: (params: { dataIndex: number; seriesName?: string; name?: string; data?: unknown }) => void
}

/**
 * Lazy-loaded, tree-shaken Apache ECharts Canvas component.
 * Automatically re-themes when Light/Dark `data-theme` changes and resizes cleanly via rAF.
 * Safely degrades in jsdom test environments without triggering canvas errors.
 */
export function EChartCanvas({
  buildOption,
  height = 280,
  ariaLabel,
  className = '',
  onPointClick,
}: EChartCanvasProps) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<{
    setOption: (opt: Record<string, unknown>, notMerge?: boolean) => void
    resize: () => void
    dispose: () => void
    off: (ev: string) => void
    on: (ev: string, fn: (p: Record<string, unknown>) => void) => void
  } | null>(null)
  const [themeSeq, setThemeSeq] = useState(0)
  const [ready, setReady] = useState(false)
  const clickRef = useRef(onPointClick)
  clickRef.current = onPointClick

  // Observe Light/Dark theme toggles on <html data-theme="...">
  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return
    const obs = new MutationObserver(() => setThemeSeq((n) => n + 1))
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    return () => obs.disconnect()
  }, [])

  // Mount & dispose ECharts Canvas instance
  useEffect(() => {
    if (!supportsCanvas() || !hostRef.current) return
    let cancelled = false
    let ro: ResizeObserver | null = null
    let rafId = 0

    void loadECharts().then((echarts) => {
      if (cancelled || !hostRef.current) return
      const instance = echarts.init(hostRef.current, undefined, {
        renderer: 'canvas',
        devicePixelRatio: Math.min(window.devicePixelRatio || 1, 2),
      })
      chartRef.current = instance as unknown as typeof chartRef.current
      setReady(true)

      if (typeof ResizeObserver !== 'undefined') {
        ro = new ResizeObserver(() => {
          cancelAnimationFrame(rafId)
          rafId = requestAnimationFrame(() => {
            chartRef.current?.resize()
          })
        })
        ro.observe(hostRef.current)
      }
    })

    return () => {
      cancelled = true
      cancelAnimationFrame(rafId)
      ro?.disconnect()
      chartRef.current?.dispose()
      chartRef.current = null
      setReady(false)
    }
  }, [])

  // Update option whenever builder or theme changes
  useEffect(() => {
    const inst = chartRef.current
    if (!ready || !inst) return
    const tokens = readThemeTokens()
    const option = buildOption(tokens)
    inst.setOption(
      {
        animationDuration: 260,
        textStyle: { fontFamily: tokens.sans, color: tokens.ink },
        ...option,
      },
      true,
    )
    inst.off('click')
    if (clickRef.current) {
      inst.on('click', (params) => {
        clickRef.current?.({
          dataIndex: Number(params.dataIndex ?? -1),
          seriesName: typeof params.seriesName === 'string' ? params.seriesName : undefined,
          name: typeof params.name === 'string' ? params.name : undefined,
          data: params.data,
        })
      })
    }
  }, [ready, buildOption, themeSeq])

  return (
    <div
      ref={hostRef}
      role="img"
      aria-label={ariaLabel}
      className={`hx-echart-host ${className}`.trim()}
      style={{ width: '100%', height: `${height}px` }}
    />
  )
}
