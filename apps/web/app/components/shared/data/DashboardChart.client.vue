<script setup lang="ts">
import type { ChartConfig } from '@/components/charts'
import type { ChartPalette, ChartTone, DashboardBarChart, DashboardChart, DashboardDonutChart, DashboardLineChart } from '@/utils/projectChartData'
import { useElementSize, useMediaQuery, useMutationObserver } from '@vueuse/core'
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { CurveType, Position, SymbolType } from '@unovis/ts'
import { VisAxis, VisCrosshair, VisDonut, VisGroupedBar, VisLine, VisScatter, VisScatterSelectors, VisTooltip, VisXYContainer, VisSingleContainer, VisDonutSelectors, VisGroupedBarSelectors } from '@unovis/vue'
import { ChartContainer, ChartLegendContent, ChartTooltipContent, componentToString } from '@/components/charts'

const props = withDefaults(defineProps<{
  chart: DashboardChart
  accessibleLabel: string
  height?: string
  variant?: 'pie' | 'donut' | 'donut-text'
}>(), {
  height: '300px',
  variant: 'donut-text',
})

const { mode, fontSize } = useAppearance()
const { locale, localeProperties } = useI18n()
// RTL charts: the plot itself stays `direction: ltr` (SVG text-anchor flips with the direction
// and would push labels into the axis), so the mirroring is done in the data: column charts list
// their categories in reverse (the first one lands at the right), horizontal bars plot negated
// values so zero sits at the right edge and bars grow leftwards, and the value axis of a column
// chart moves to the right. Unovis scales cannot simply be reversed: its bars need an ascending domain.
// Text, legends and tooltips inherit the page direction.
const isRtl = computed(() => localeProperties.value.dir === 'rtl')
const tokens = ref<Record<string, string>>({})
const prefersReducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
const motionEpoch = ref(0)

function readTokens() {
  if (typeof document === 'undefined') return
  // <html> carries the open application's colour scope (data-app): the first series colour follows it.
  const styles = getComputedStyle(document.documentElement)
  tokens.value = Object.fromEntries([
    '--chart-1', '--chart-2', '--chart-3', '--chart-4', '--chart-5', '--chart-6', '--muted-foreground', '--border', '--foreground', '--card', '--ui-bg', '--font-sans',
    '--status-success', '--status-info', '--status-warning', '--status-danger',
    '--chart-status-success', '--chart-status-info', '--chart-status-warning', '--chart-status-error', '--chart-status-neutral',
  ].map(name => [name, styles.getPropertyValue(name).trim()]))
}

function token(name: string, fallback: string) {
  return tokens.value[name] || fallback
}

const chartColors = computed(() => [
  token('--chart-1', '#14102a'),
  token('--chart-2', '#0f766e'),
  token('--chart-3', '#a16207'),
  token('--chart-4', '#be185d'),
  token('--chart-5', '#4d7c0f'),
  token('--chart-6', '#2563eb'),
])

// Semantic marks take the status tokens, which are fixed per mode and independent of the tenant brand;
// `primary` is the brand-led first categorical colour.
const TONE_TOKEN: Record<ChartTone, [string[], string]> = {
  success: [['--chart-status-success', '--status-success'], '#15803d'],
  info: [['--chart-status-info', '--status-info'], '#2563eb'],
  warning: [['--chart-status-warning', '--status-warning'], '#d97706'],
  danger: [['--chart-status-error', '--status-danger'], '#dc2626'],
  neutral: [['--chart-status-neutral', '--muted-foreground'], '#8a7450'],
  primary: [['--chart-1'], '#14102a'],
}
const toneColor = (tone: ChartTone) => {
  const [names, fallback] = TONE_TOKEN[tone]
  for (const name of names) if (tokens.value[name]) return tokens.value[name]!
  return fallback
}

function parseColorHue(color: string): number | null {
  const value = color.trim().toLowerCase()
  let r: number
  let g: number
  let b: number
  if (value.startsWith('#')) {
    const hex = value.slice(1)
    if (hex.length === 3) {
      r = Number.parseInt(hex[0]! + hex[0]!, 16)
      g = Number.parseInt(hex[1]! + hex[1]!, 16)
      b = Number.parseInt(hex[2]! + hex[2]!, 16)
    }
    else if (hex.length === 6) {
      r = Number.parseInt(hex.slice(0, 2), 16)
      g = Number.parseInt(hex.slice(2, 4), 16)
      b = Number.parseInt(hex.slice(4, 6), 16)
    }
    else {
      return null
    }
  }
  else {
    const match = value.match(/^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/)
    if (!match) return null
    r = Number(match[1])
    g = Number(match[2])
    b = Number(match[3])
  }
  if (![r, g, b].every(Number.isFinite)) return null
  const rn = r / 255
  const gn = g / 255
  const bn = b / 255
  const max = Math.max(rn, gn, bn)
  const min = Math.min(rn, gn, bn)
  const delta = max - min
  if (delta === 0) return null
  const lightness = (max + min) / 2
  const saturation = delta / (1 - Math.abs(2 * lightness - 1))
  if (saturation < 0.15) return null
  let hue = 0
  if (max === rn) hue = ((gn - bn) / delta) % 6
  else if (max === gn) hue = (bn - rn) / delta + 2
  else hue = (rn - gn) / delta + 4
  hue *= 60
  return hue < 0 ? hue + 360 : hue
}

// When --chart-1 is in the green/teal band (e.g. Inbox or Finance), skip --chart-2 (teal)
// for the 2nd series and promote --chart-6 (blue) so adjacent bars stay clearly distinct.
const orderedChartColors = computed(() => {
  const [c1, c2, c3, c4, c5, c6] = chartColors.value
  const hue = parseColorHue(c1!)
  if (hue !== null && hue >= 90 && hue <= 200) {
    return [c1!, c6!, c3!, c4!, c5!, c2!]
  }
  return chartColors.value
})

function colorsFor(_kind: DashboardChart['kind'], chartPalette: ChartPalette, count: number) {
  const colors = chartPalette === 'status'
    ? orderedChartColors.value
    : chartPalette === 'task'
      ? orderedChartColors.value.slice(0, 3)
      : chartPalette === 'budget'
        ? chartColors.value.slice(3, 6)
        : chartPalette === 'finance'
          ? [orderedChartColors.value[1]!, orderedChartColors.value[0]!]
          : [chartColors.value[0]!]
  return Array.from({ length: count }, (_, index) => colors[index % colors.length]!)
}

const chartConfig = computed<ChartConfig>(() => {
  const chart = props.chart
  if (chart.kind === 'donut') {
    const colors = donutColors.value
    return Object.fromEntries(chart.data.map((item, index) => [String(index), { label: item.name, color: colors[index] }]))
  }
  if (chart.kind === 'line') {
    return Object.fromEntries([
      [chart.series.key, { label: chart.series.label, color: lineColor.value }],
      ...chart.markers.map(marker => [marker.key, { label: marker.label, color: toneColor(marker.tone) }]),
    ])
  }
  const colors = barColors.value
  return Object.fromEntries(chart.series.map((item, index) => [item.key, { label: item.label, color: colors[index] }]))
})

const donutData = computed(() => props.chart.kind === 'donut' ? props.chart.data : [])
const donut = computed<DashboardDonutChart | null>(() => props.chart.kind === 'donut' ? props.chart : null)
const bars = computed<DashboardBarChart | null>(() => props.chart.kind === 'bar' ? props.chart : null)
const donutPalette = computed(() => donut.value?.palette ?? 'primary' as ChartPalette)
const donutLength = computed(() => donut.value?.data.length ?? 0)
const donutColors = computed(() => {
  const fallback = colorsFor('donut', donutPalette.value, donutLength.value)
  return (donut.value?.data ?? []).map((item, index) => item.tone ? toneColor(item.tone) : fallback[index]!)
})
const donutCenterLabel = computed(() => {
  const raw = donut.value?.centerLabel
  if (!raw) return undefined
  const hasRtlChars = /[\u0590-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/.test(raw)
  return !hasRtlChars ? `\u2066${raw}\u2069` : raw
})
const donutCenterFontSize = computed(() => {
  const length = (donut.value?.centerLabel ?? '').replace(/[\u2066-\u2069\u200e\u200f]/g, '').trim().length
  if (length >= 8) return fontSize.value === 'large' ? '16px' : '15px'
  if (length >= 6) return fontSize.value === 'large' ? '22px' : '20px'
  return fontSize.value === 'large' ? '28px' : '26px'
})
interface NiceAxisScale {
  ceiling: number
  step: number
  ticks: number[]
}
function niceAxis(maxValue: number, targetTicks = 4, options?: { integerOnly?: boolean }): NiceAxisScale {
  if (!Number.isFinite(maxValue) || maxValue <= 0) {
    return { ceiling: 1, step: 1, ticks: [0, 1] }
  }
  const intervals = Math.max(1, targetTicks)
  const rawStep = maxValue / intervals
  const magnitude = 10 ** Math.floor(Math.log10(rawStep))
  const fraction = rawStep / magnitude
  const niceFraction = fraction <= 1
    ? 1
    : fraction <= 2
      ? 2
      : fraction <= 2.5 && (!options?.integerOnly || Number.isInteger(2.5 * magnitude))
        ? 2.5
        : fraction <= 5
          ? 5
          : 10
  let step = niceFraction * magnitude
  if (options?.integerOnly && step < 1) step = 1
  const count = Math.max(1, Math.ceil(maxValue / step - 1e-9))
  const ceiling = Number((count * step).toPrecision(12))
  const ticks = Array.from({ length: count + 1 }, (_, index) => Number((index * step).toPrecision(12)))
  return { ceiling, step, ticks }
}
const line = computed<DashboardLineChart | null>(() => props.chart.kind === 'line' ? props.chart : null)
const lineKey = computed(() => line.value?.series.key ?? '')
const lineColor = computed(() => chartColors.value[0]!)
type LineRow = Record<string, number | undefined> & { x: number }
// One data set for the container: the line's points carry the series key, each marker row carries its own key.
// In RTL, X values are negated (and line points reversed to stay ascending) so time progresses right-to-left.
// When multiple markers share an X day, apply a small symmetric horizontal offset (<= 0.45 day) so they sit
// side by side without colliding while Math.round(Math.abs(x)) still resolves to the exact true date in tooltips.
const lineRows = computed<LineRow[]>(() => {
  if (!line.value) return []
  const sign = isRtl.value ? -1 : 1
  const points = isRtl.value ? [...line.value.data].reverse() : line.value.data
  const markerGroups = new Map<number, number[]>()
  line.value.markers.forEach((marker, index) => {
    const group = markerGroups.get(marker.x) ?? []
    group.push(index)
    markerGroups.set(marker.x, group)
  })
  return [
    ...points.map(point => ({ x: point.x * sign, [line.value!.series.key]: point.y })),
    ...line.value.markers.map((marker, index) => {
      const group = markerGroups.get(marker.x) ?? [index]
      let offset = 0
      if (group.length > 1) {
        const slot = group.indexOf(index)
        const step = Math.min(0.8, 0.9 / (group.length - 1))
        offset = (slot - (group.length - 1) / 2) * step
      }
      return { x: (marker.x + offset) * sign, [marker.key]: marker.y }
    }),
  ]
})
const lineXDomain = computed<[number, number]>(() => {
  const xs = lineRows.value.map(row => row.x)
  return [Math.min(...xs), Math.max(...xs)]
})
const MAX_X_TICKS = 6
/** Unique whole days inside the domain, evenly stepped to at most MAX_X_TICKS, and never none (a sub-day span gets its middle day). */
function wholeDayTicks([low, high]: [number, number]): number[] {
  const first = Math.ceil(low)
  const count = Math.floor(high) - first + 1
  if (count < 1) return [Math.round((low + high) / 2)]
  const step = Math.ceil((count - 1) / (MAX_X_TICKS - 1)) || 1
  return Array.from({ length: Math.floor((count - 1) / step) + 1 }, (_, index) => first + index * step)
}
const lineXTicks = computed(() => wholeDayTicks(lineXDomain.value))
// The plot spans zero, the highest value and, for a net refund, the lowest (negative) marker, on clean nice ticks.
const lineYScale = computed<{ domain: [number, number]; ticks: number[] }>(() => {
  const values = lineRows.value.flatMap(row => Object.entries(row).filter(([key]) => key !== 'x').map(([, value]) => value ?? 0))
  const minVal = Math.min(0, ...values)
  const maxVal = Math.max(0, ...values)
  if (minVal < 0) {
    const { step } = niceAxis(maxVal - minVal, 4)
    const minIndex = Math.floor(minVal / step + 1e-9)
    const maxIndex = Math.ceil(maxVal / step - 1e-9)
    const ticks = Array.from({ length: maxIndex - minIndex + 1 }, (_, i) => Number(((minIndex + i) * step).toPrecision(12)))
    return { domain: [ticks[0]!, ticks.at(-1)!], ticks }
  }
  const { ceiling, ticks } = niceAxis(maxVal, 4)
  return { domain: [0, ceiling], ticks }
})
const lineYDomain = computed<[number, number]>(() => lineYScale.value.domain)
const lineYTickValues = computed<number[]>(() => lineYScale.value.ticks)
const dayFormatter = computed(() => new Intl.DateTimeFormat(locale.value, { month: 'short', day: 'numeric', timeZone: 'UTC' }))
const compactFormatter = computed(() => new Intl.NumberFormat(locale.value, { notation: 'compact', maximumFractionDigits: 1 }))
const barPlotRef = ref<HTMLElement | null>(null)
const { width: barPlotWidth } = useElementSize(barPlotRef)
const isNarrowViewport = useMediaQuery('(max-width: 520px)')
const barPalette = computed(() => bars.value?.palette ?? 'primary' as ChartPalette)
const barColors = computed(() => colorsFor('bar', barPalette.value, bars.value?.series.length ?? 0))
const barData = computed(() => bars.value?.data ?? [])
const mirrorValues = computed(() => isRtl.value && bars.value?.orientation === 'horizontal')
const plotData = computed(() => isRtl.value && bars.value?.orientation === 'vertical' ? [...barData.value].reverse() : barData.value)
const reverseBarSeries = computed(() => isRtl.value && bars.value?.orientation === 'vertical' && (bars.value?.series.length ?? 0) > 1)
const plottedSeriesIndices = computed(() => {
  const count = bars.value?.series.length ?? 0
  const indices = Array.from({ length: count }, (_, index) => index)
  return reverseBarSeries.value ? indices.reverse() : indices
})
const barColor = (datum: { tone?: ChartTone }, seriesIndex: number) => datum.tone ? toneColor(datum.tone) : barColors.value[seriesIndex]
const panelHeight = computed(() => Number.parseInt(props.height, 10) || 300)
const donutPlotHeight = computed(() => Math.min(250, Math.max(190, panelHeight.value - 40)))
const barLegendHeight = computed(() => bars.value && bars.value.series.length > 1 ? 32 : 0)
const barPlotHeight = computed(() => {
  if (bars.value?.orientation !== 'horizontal') return Math.max(160, panelHeight.value - barLegendHeight.value)
  return Math.max(160, barData.value.length * 48 + 44)
})
const barPadding = computed(() => (
  bars.value?.orientation === 'vertical'
    ? { top: 8, right: 0, bottom: 4, left: 0 }
    : { top: 0, right: 0, bottom: 0, left: 0 }
))
const containerStyle = computed(() => {
  if (donut.value) return { height: 'auto', minHeight: props.height }
  if (bars.value?.orientation === 'horizontal') {
    return { height: `${Math.min(panelHeight.value, barPlotHeight.value + barLegendHeight.value)}px` }
  }
  return { height: props.height }
})
const chartDuration = computed(() => prefersReducedMotion.value || barData.value.length > 120 ? 0 : 200)

const numberFormatter = computed(() => new Intl.NumberFormat(locale.value))
const decimalFormatter = computed(() => new Intl.NumberFormat(locale.value, { maximumFractionDigits: 2 }))
const formatNumber = (value: number) => numberFormatter.value.format(value)
const percentFormatter = computed(() => new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 }))
const formatPercent = (value: number) => percentFormatter.value.format(value / 100)
const effectiveBarContainerWidth = computed(() =>
  barPlotWidth.value > 0 ? barPlotWidth.value : (isNarrowViewport.value ? 320 : 600),
)
const isNarrowBarPlot = computed(() => effectiveBarContainerWidth.value < 480)
const isBarHorizontallyScrollable = computed(() =>
  bars.value?.orientation === 'vertical'
  && plotData.value.length * (bars.value?.series.length ?? 0) > 24
  && effectiveBarContainerWidth.value < 520,
)
const barScrollPlotWidth = computed(() => {
  if (!isBarHorizontallyScrollable.value || !bars.value) return 0
  const perCategory = Math.max(26, bars.value.series.length * 10)
  return Math.max(Math.round(effectiveBarContainerWidth.value), plotData.value.length * perCategory)
})
const barNumericValues = computed(() => {
  if (!bars.value) return []
  return bars.value.data.flatMap(item =>
    bars.value!.series.map(series => item.values[series.key]).filter((value): value is number => typeof value === 'number' && Number.isFinite(value)),
  )
})
const barDataMax = computed(() => {
  const explicit = bars.value?.maxValue
  const observed = barNumericValues.value.length ? Math.max(...barNumericValues.value) : 0
  return explicit != null ? Math.max(explicit, observed) : observed
})
const barHasFractionalValues = computed(() =>
  bars.value?.valueFormat !== 'percent' && barNumericValues.value.some(value => !Number.isInteger(value)),
)
const barValueAxis = computed<NiceAxisScale>(() => {
  if (!bars.value) return { ceiling: 1, step: 1, ticks: [0, 1] }
  if (bars.value.valueFormat === 'percent') {
    const max = Math.max(100, barDataMax.value)
    return niceAxis(max, isNarrowBarPlot.value ? 4 : 5)
  }
  const targetTicks = bars.value.orientation === 'horizontal' && isNarrowBarPlot.value ? 3 : 5
  return niceAxis(barDataMax.value, targetTicks, { integerOnly: !barHasFractionalValues.value })
})
const barXDomain = computed<[number, number] | undefined>(() => {
  if (!bars.value) return undefined
  if (bars.value.orientation === 'horizontal') {
    const ceiling = barValueAxis.value.ceiling
    return mirrorValues.value ? [-ceiling, 0] : [0, ceiling]
  }
  return [0, Math.max(barData.value.length - 1, 0)]
})
const barYDomain = computed<[number, number | undefined]>(() => {
  if (bars.value?.orientation === 'horizontal') return [0, Math.max(barData.value.length - 1, 0)]
  return [0, barValueAxis.value.ceiling]
})
const barValueTickValues = computed<number[] | undefined>(() => {
  if (!bars.value) return undefined
  const ticks = barValueAxis.value.ticks
  return mirrorValues.value ? ticks.map(value => (value === 0 ? 0 : -value)).reverse() : ticks
})
const valueTick = (value: number | Date) => {
  const number = Math.abs(Number(value))
  if (bars.value?.valueFormat === 'percent') return formatPercent(number)
  if (barHasFractionalValues.value) return decimalFormatter.value.format(number)
  return Number.isInteger(number) ? formatNumber(number) : ''
}
const usableBarWidth = computed(() => {
  const baseWidth = isBarHorizontallyScrollable.value ? barScrollPlotWidth.value : effectiveBarContainerWidth.value
  return Math.max(200, baseWidth - 48)
})
const barTickValues = computed(() => {
  const total = plotData.value.length
  if (bars.value?.orientation === 'horizontal' || total <= 8) {
    return plotData.value.map((_item, index) => index)
  }
  const maxLabels = Math.max(3, Math.floor(usableBarWidth.value / 46))
  const step = total <= maxLabels ? 1 : Math.ceil(total / maxLabels)
  return plotData.value
    .map((_item, index) => index)
    .filter(index => (isRtl.value ? (total - 1 - index) : index) % step === 0)
})
const barTickWidth = computed(() => {
  const visibleCount = Math.max(1, barTickValues.value.length)
  return Math.max(36, Math.floor(usableBarWidth.value / visibleCount) - 4)
})
const axisSide = computed(() => isRtl.value ? Position.Right : Position.Left)

const barX = (_datum: unknown, index: number) => index
const barY = (datum: { values: Record<string, number | null> }, _index: number, seriesIndex: number) => {
  const key = bars.value?.series[seriesIndex]?.key
  const value = key ? datum.values[key] : null
  return value == null ? Number.NaN : mirrorValues.value ? -value : value
}
const barTick = (value: number | Date) => {
  const index = typeof value === 'number' ? Math.round(value) : 0
  const item = plotData.value[index]
  if (!item) return ''
  const specialValues = bars.value?.series.flatMap((series) => {
    const itemValue = item.values[series.key]
    const display = item.displayValues?.[series.key]
    const special = itemValue == null || itemValue === 0 || item.progressState === 'unknown' || item.progressState === 'no_tasks'
    if (!special || !display) return []
    return [series.label ? `${series.label}: ${display}` : display]
  }) ?? []
  return specialValues.length ? `${specialValues.join(' · ')} · ${item.name}` : item.name
}

function tooltipContent(label: string, payload: Record<string, unknown>, x = 0) {
  const renderer = componentToString(
    chartConfig.value,
    ChartTooltipContent as unknown as new () => { $props: Record<string, unknown> },
    { x, labelFormatter: () => label, payload, config: chartConfig.value, locale: locale.value },
  )
  const html = renderer ? renderer(payload, x) : undefined
  return html ? `<div dir="${isRtl.value ? 'rtl' : 'ltr'}">${html}</div>` : undefined
}

function donutTooltip(raw: unknown) {
  const datum = (raw && typeof raw === 'object' && 'data' in raw ? (raw as { data: unknown }).data : raw) as { name?: string; value?: number } | null
  if (!datum) return undefined
  const index = donutData.value.findIndex(item => item.name === datum.name && item.value === datum.value)
  const key = index >= 0 ? String(index) : '0'
  return tooltipContent(datum.name ?? '', { [key]: datum.value ?? 0 })
}

function barTooltip(raw: unknown) {
  const datum = (raw && typeof raw === 'object' && 'data' in raw ? (raw as { data: unknown }).data : raw) as { name?: string; values?: Record<string, number | null>; unavailable?: string; stateLabel?: string; displayValues?: Record<string, string> } | null
  if (!datum || !bars.value) return undefined
  const payload: Record<string, unknown> = {}
  bars.value.series.forEach(series => {
    const value = datum.values?.[series.key]
    payload[series.key] = datum.displayValues?.[series.key] ?? (value == null ? datum.stateLabel ?? datum.unavailable ?? '—' : value)
  })
  return tooltipContent(datum.name ?? '', payload)
}

function lineTooltip(raw: unknown) {
  const datum = (raw && typeof raw === 'object' && 'data' in raw ? (raw as { data: unknown }).data : raw) as LineRow | null
  if (!datum || !line.value || typeof datum.x !== 'number') return undefined
  const day = Math.round(Math.abs(datum.x))
  const payload: Record<string, unknown> = {}
  const linePoint = line.value.data.find(point => point.x === day)
  if (linePoint) {
    payload[line.value.series.key] = line.value.formatValue(linePoint.y)
  }
  else if (typeof datum[line.value.series.key] === 'number') {
    payload[line.value.series.key] = line.value.formatValue(datum[line.value.series.key] as number)
  }
  for (const marker of line.value.markers) {
    if (marker.x === day || typeof datum[marker.key] === 'number') {
      payload[marker.key] = marker.display
    }
  }
  if (!Object.keys(payload).length) return undefined
  return tooltipContent(dayFormatter.value.format(day * 86_400_000), payload)
}

const donutTooltipTriggers = computed(() => ({ [VisDonutSelectors.segment]: donutTooltip }))
const barTooltipTriggers = computed(() => ({ [VisGroupedBarSelectors.bar]: barTooltip }))
const lineTooltipTriggers = computed(() => ({ [VisScatterSelectors.point]: lineTooltip }))

useMutationObserver(() => document.documentElement, readTokens, { attributes: true, attributeFilter: ['class', 'style', 'data-font-size', 'data-app'] })

watch(prefersReducedMotion, (reducedMotion, previousReducedMotion) => {
  if (reducedMotion && !previousReducedMotion) {
    // Unovis bar transitions are D3-managed and cannot be cancelled through the
    // public component API. Remount only on the reduce edge so the current
    // geometry is committed immediately with duration=0.
    motionEpoch.value += 1
  }
})

onMounted(readTokens)
watch([mode, fontSize], () => { void nextTick(readTokens) }, { flush: 'post' })
</script>

<template>
  <div
    data-testid="chart-canvas"
    data-chart-library="unovis"
    role="group"
    :aria-label="accessibleLabel"
    class="min-w-0 w-full"
    :style="containerStyle"
  >
    <ChartContainer
      v-if="line"
      class="chart-line-container h-full !aspect-auto gap-2"
      :config="chartConfig"
      :cursor="true"
      :style="{ '--vis-axis-tick-label-font-size': `var(--project-type-caption, ${fontSize === 'large' ? '16px' : '12px'})` }"
    >
      <div class="chart-line-plot min-w-0" dir="ltr" :style="{ height: `${Math.max(160, panelHeight - 56)}px` }">
        <VisXYContainer :key="`${motionEpoch}-${isRtl}`" :data="lineRows" :height="Math.max(160, panelHeight - 56)" :x-domain="lineXDomain" :y-domain="lineYDomain" :duration="0">
          <VisLine :x="(row: LineRow) => row.x" :y="(row: LineRow) => row[lineKey]" :color="lineColor" :line-width="3" :curve-type="CurveType.Linear" :duration="0" />
          <VisScatter
            v-for="(marker, markerIndex) in line.markers"
            :key="marker.key"
            :x="(row: LineRow) => row.x"
            :y="(row: LineRow) => row[marker.key]"
            :color="toneColor(marker.tone)"
            :size="markerIndex === 0 ? 14 : 11"
            :shape="markerIndex % 2 === 0 ? SymbolType.Circle : SymbolType.Diamond"
            :stroke-color="token('--ui-bg', '#ffffff')"
            :stroke-width="2"
            :duration="0"
          />
          <VisAxis type="x" :tick-values="lineXTicks" :tick-format="(day: number) => dayFormatter.format(Math.round(Math.abs(day)) * 86_400_000)" :grid-line="false" :domain-line="false" :duration="0" />
          <VisAxis type="y" :position="axisSide" :tick-values="lineYTickValues" :tick-format="(value: number) => compactFormatter.format(value)" :grid-line="true" :domain-line="false" :tick-line="false" :duration="0" />
          <VisCrosshair :x="(row: LineRow) => row.x" :y="(row: LineRow) => row[lineKey]" :color="lineColor" :template="lineTooltip" />
          <VisTooltip :triggers="lineTooltipTriggers" />
        </VisXYContainer>
      </div>
      <ul class="chart-donut-legend" :aria-label="accessibleLabel">
        <li class="chart-donut-legend-item">
          <span class="chart-donut-legend-swatch" :style="{ backgroundColor: lineColor }" aria-hidden="true" />
          <span class="min-w-0 truncate">{{ line.series.label }}</span>
          <bdi dir="ltr" class="shrink-0 tabular-nums text-highlighted">{{ line.seriesDisplay }}</bdi>
        </li>
        <li v-for="(marker, markerIndex) in line.markers" :key="marker.key" class="chart-donut-legend-item">
          <span
            class="chart-donut-legend-swatch"
            :class="markerIndex % 2 === 1 ? 'rounded-none rotate-45' : undefined"
            :style="{ backgroundColor: toneColor(marker.tone), borderRadius: markerIndex % 2 === 1 ? '0px' : undefined }"
            aria-hidden="true"
          />
          <span class="min-w-0 truncate">{{ marker.label }}</span>
          <bdi dir="ltr" class="shrink-0 tabular-nums text-highlighted">{{ marker.display }}</bdi>
        </li>
      </ul>
    </ChartContainer>

    <ChartContainer
      v-else-if="donut"
      class="chart-donut-container h-full !aspect-auto gap-2"
      :config="chartConfig"
      :style="{
        '--vis-donut-central-label-font-size': donutCenterFontSize,
        '--vis-donut-central-label-font-weight': '700',
        '--vis-donut-central-label-font-family': 'var(--font-display)',
        '--vis-donut-central-sub-label-font-size': 'var(--project-type-caption, 12px)',
      }"
    >
      <div class="chart-donut-body">
        <VisSingleContainer :key="motionEpoch" :data="donutData" :height="donutPlotHeight" :duration="0" class="chart-donut-svg min-h-0 w-full max-w-[250px] shrink-0">
          <VisDonut
            :value="(item: { value: number }) => item.value"
            :color="donutColors"
            :radius="96"
            :arc-width="props.variant === 'pie' ? 96 : 36"
            :corner-radius="0"
            :central-label="props.variant === 'donut-text' ? donutCenterLabel : undefined"
            :central-sub-label="props.variant === 'donut-text' ? donut.centerSubLabel : undefined"
            :central-sub-label-wrap="true"
            :show-empty-segments="false"
            :pad-angle="0"
            :duration="0"
          />
          <VisTooltip :triggers="donutTooltipTriggers" />
        </VisSingleContainer>
        <ul class="chart-donut-legend" :aria-label="accessibleLabel">
          <li v-for="(item, index) in donut.data" :key="`${item.name}-${index}`" class="chart-donut-legend-item">
            <span class="chart-donut-legend-swatch" :style="{ backgroundColor: donutColors[index] }" aria-hidden="true" />
            <span class="min-w-0 truncate">{{ item.name }}</span>
            <span class="shrink-0 tabular-nums text-highlighted">{{ formatNumber(item.value) }}</span>
          </li>
        </ul>
      </div>
    </ChartContainer>

    <ChartContainer
      v-else-if="bars"
      class="chart-bar-container h-full"
      :config="chartConfig"
      :style="{ '--vis-axis-tick-label-font-size': `var(--project-type-caption, ${fontSize === 'large' ? '16px' : '12px'})` }"
    >
      <div class="chart-bar-stack min-h-0 min-w-0" :class="bars.orientation === 'horizontal' ? 'overflow-y-auto' : undefined">
        <div
          ref="barPlotRef"
          class="w-full min-w-0"
          :class="isBarHorizontallyScrollable ? 'overflow-x-auto' : undefined"
          :dir="isBarHorizontallyScrollable ? (isRtl ? 'rtl' : 'ltr') : undefined"
        >
          <div
            class="chart-bar-plot"
            :class="isBarHorizontallyScrollable ? undefined : 'w-full'"
            dir="ltr"
            :style="{
              height: `${barPlotHeight}px`,
              width: isBarHorizontallyScrollable ? `${barScrollPlotWidth}px` : undefined,
              '--chart-motion-duration': `${chartDuration}ms`,
            }"
          >
            <VisXYContainer
              :key="`${motionEpoch}-${isRtl}`"
              :data="plotData"
              :height="barPlotHeight"
              :duration="chartDuration"
              :x-domain="barXDomain"
              :y-domain="barYDomain"
              :padding="barPadding"
              :prevent-empty-domain="true"
              class="w-full"
            >
              <VisGroupedBar
                :x="barX"
                :y="plottedSeriesIndices.map(originalIndex => (datum: { values: Record<string, number | null> }, rowIndex: number) => barY(datum, rowIndex, originalIndex))"
                :orientation="bars.orientation"
                :rounded-corners="6"
                :group-padding="0.16"
                :bar-padding="0.12"
                :bar-min-height="0"
                :duration="chartDuration"
                :color="(datum: { tone?: ChartTone }, plottedIndex: number) => barColor(datum, plottedSeriesIndices[plottedIndex] ?? plottedIndex)"
              />
              <VisAxis v-if="bars.orientation === 'horizontal'" type="x" position="top" :tick-values="barValueTickValues" :tick-format="valueTick" :grid-line="true" :domain-line="false" :tick-line="false" :duration="chartDuration" />
              <VisAxis v-else type="x" :tick-values="barTickValues" :tick-format="barTick" :tick-text-angle="0" :tick-text-fit-mode="'wrap'" :tick-text-width="barTickWidth" :tick-text-separator="[' · ', ' ']" :tick-text-hide-overlapping="plotData.length > 8" :grid-line="false" :domain-line="false" :duration="chartDuration" />
              <VisAxis v-if="bars.orientation === 'horizontal'" type="y" :position="axisSide" :tick-values="barTickValues" :tick-format="barTick" :tick-text-fit-mode="'wrap'" :tick-text-width="220" :tick-text-separator="[' · ', ' ']" :grid-line="false" :domain-line="false" :tick-line="false" :duration="chartDuration" />
              <VisAxis v-else type="y" :position="axisSide" :tick-values="barValueTickValues" :tick-format="valueTick" :grid-line="true" :domain-line="false" :tick-line="false" :duration="chartDuration" />
              <VisTooltip :triggers="barTooltipTriggers" />
            </VisXYContainer>
          </div>
        </div>
        <ChartLegendContent v-if="bars.series.length > 1" :config="chartConfig" vertical-align="bottom" class="chart-bar-legend w-full flex-wrap gap-x-4 gap-y-1 px-2 text-xs" />
      </div>
    </ChartContainer>
  </div>
</template>
