import { useCallback, useMemo } from 'react'

import { EChartCanvas, type ChartThemeTokens } from './EChartCanvas'

export type FlowBucket = {
  label: string
  answered: number
  unanswered: number
  unknown: number
  isAfterSplit?: boolean
  isMissingGap?: boolean
}

/**
 * Interactive 100k+ Archive Zoom-Out Flow Chart built on Apache ECharts Canvas.
 * Preserves Hetaira's exact epistemic grammar:
 * - Upward bars = answered messages (slate before split, teal after split)
 * - Upward hatched/muted stack = unknown / unresolved author
 * - Downward hollow-outlined bars = unanswered messages (drops below zero baseline)
 * - Interactive dataZoom slider + wheel zoom + hover breakdown tooltip.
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
  const safeBuckets = useMemo(() => buckets.slice(0, 600), [buckets])

  const buildOption = useCallback(
    (t: ChartThemeTokens) => {
      const labels = safeBuckets.map((b) => b.label)
      const answeredData = safeBuckets.map((b) => ({
        value: b.answered,
        itemStyle: {
          color: b.isAfterSplit ? t.accent : t.early,
          borderRadius: [2, 2, 0, 0],
        },
      }))
      const unknownData = safeBuckets.map((b) => ({
        value: b.unknown,
        itemStyle: {
          color: t.line2,
          borderColor: t.ink3,
          borderWidth: 1,
          decal: {
            symbol: 'rect',
            dashArrayX: [1, 0],
            dashArrayY: [2, 3],
            rotation: -Math.PI / 4,
            color: t.ink3,
          },
        },
      }))
      const unansweredData = safeBuckets.map((b) => ({
        value: -b.unanswered,
        itemStyle: {
          color: t.hole,
          borderColor: t.ink3,
          borderWidth: 1.4,
          borderRadius: [0, 0, 2, 2],
        },
      }))

      return {
        backgroundColor: 'transparent',
        tooltip: {
          trigger: 'axis',
          axisPointer: { type: 'shadow' },
          backgroundColor: t.surface,
          borderColor: t.line2,
          textStyle: { color: t.ink, fontSize: 13 },
          formatter: (params: Array<{ dataIndex?: number }>) => {
            const idx = params[0]?.dataIndex ?? -1
            const b = safeBuckets[idx]
            if (!b) return ''
            const total = b.answered + b.unanswered + b.unknown
            if (b.isMissingGap || total === 0) {
              return `<b>${b.label}</b><br/>Нет сообщений в экспорте`
            }
            const pctNo = total > 0 ? ((b.unanswered / total) * 100).toFixed(1) : '0.0'
            return [
              `<b>${b.label}</b> (${total.toLocaleString('ru-RU')} сообщ.)`,
              `Ответ есть: <b>${b.answered.toLocaleString('ru-RU')}</b>`,
              `Ответа нет: <b>${b.unanswered.toLocaleString('ru-RU')}</b> (${pctNo}%)`,
              b.unknown > 0 ? `Неизвестно / без автора: <b>${b.unknown.toLocaleString('ru-RU')}</b>` : '',
            ]
              .filter(Boolean)
              .join('<br/>')
          },
        },
        grid: { left: 46, right: 16, top: 18, bottom: safeBuckets.length > 24 ? 54 : 30 },
        xAxis: {
          type: 'category',
          data: labels,
          axisLine: { lineStyle: { color: t.line2 } },
          axisLabel: { color: t.ink3, fontSize: 11.5 },
          axisTick: { show: false },
        },
        yAxis: {
          type: 'value',
          splitLine: { lineStyle: { color: t.line } },
          axisLabel: {
            color: t.ink3,
            fontSize: 11.5,
            formatter: (v: number) => `${Math.abs(v)}`,
          },
        },
        dataZoom:
          safeBuckets.length > 24
            ? [
                { type: 'inside', throttle: 50 },
                {
                  type: 'slider',
                  height: 20,
                  bottom: 6,
                  borderColor: t.line,
                  fillerColor: `${t.accent}28`,
                  handleStyle: { color: t.accent },
                  textStyle: { color: t.ink3, fontSize: 11 },
                },
              ]
            : undefined,
        series: [
          {
            name: 'Ответ есть',
            type: 'bar',
            stack: 'up',
            barMaxWidth: 28,
            data: answeredData,
          },
          {
            name: 'Неизвестно',
            type: 'bar',
            stack: 'up',
            barMaxWidth: 28,
            data: unknownData,
          },
          {
            name: 'Ответа нет',
            type: 'bar',
            stack: 'down',
            barMaxWidth: 28,
            data: unansweredData,
          },
        ],
      }
    },
    [safeBuckets],
  )

  if (safeBuckets.length === 0) return null

  return (
    <EChartCanvas
      buildOption={buildOption}
      height={height}
      ariaLabel={ariaLabel}
      onPointClick={onSelectBucket ? (p) => onSelectBucket(p.dataIndex) : undefined}
    />
  )
}
