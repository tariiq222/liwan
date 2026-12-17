import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { computed, createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { describe, expect, it } from 'vitest'

const filename = resolve(dirname(fileURLToPath(import.meta.url)), '../DashboardChart.client.vue')
const script = parse(readFileSync(filename, 'utf8'), { filename }).descriptor.scriptSetup!.content

function loadProductionBarTooltip() {
  const ast = ts.createSourceFile('DashboardChart.ts', script, ts.ScriptTarget.Latest, true)
  const declaration = ast.statements.find(statement =>
    ts.isFunctionDeclaration(statement) && statement.name?.text === 'barTooltip',
  )
  if (!declaration) throw new Error('DashboardChart barTooltip was not found')

  const barTooltipSource = declaration.getText(ast)
  const code = ts.transpileModule(`
    const bars = computed(() => chart)
    function tooltipContent(_label, payload) { return payload }
    ${barTooltipSource}
  `, {
    compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 },
  }).outputText

  return new Function('computed', 'chart', `${code}; return barTooltip`)(computed, {
    kind: 'bar',
    series: [{ key: 'progress', label: '' }],
  }) as (raw: unknown) => Record<string, unknown> | undefined
}

function loadProductionLineYDomain(rows: Array<Record<string, number | null>>) {
  const ast = ts.createSourceFile('DashboardChart.ts', script, ts.ScriptTarget.Latest, true)
  const declaration = ast.statements.find(statement =>
    ts.isVariableStatement(statement) && statement.declarationList.declarations.some(item => ts.isIdentifier(item.name) && item.name.text === 'lineYDomain'),
  )
  if (!declaration) throw new Error('DashboardChart lineYDomain was not found')

  const code = ts.transpileModule(`const lineRows = { value: rows }\n${declaration.getText(ast)}`, {
    compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 },
  }).outputText

  return new Function('computed', 'rows', `${code}; return lineYDomain.value`)(computed, rows) as [number, number]
}

// Vue probes `then` to detect a promise and `__isScriptSetup` to decide
// whether bindings may reach _ctx; answering either would hide the template.
const INTERNAL_PROBES = new Set(['then', 'catch', 'finally'])
const internal = (key: string) => INTERNAL_PROBES.has(key) || key.startsWith('__')

describe('DashboardChart donut path drawing', () => {
  it('commits donut geometry immediately instead of tweening its arc paths', async () => {
    // The arcs are drawn by Unovis, not by this repo, so the contract that can
    // be held here is the one this component passes it: a tweened arc path
    // interpolates the SVG large-arc and sweep flags off 0/1 and tears the ring.
    const parsed = parse(readFileSync(filename, 'utf8'), { filename })
    const compiled = compileTemplate({
      source: parsed.descriptor.template!.content, filename, id: 'dashboard-chart-donut',
      compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
    })
    if (compiled.errors.length) throw compiled.errors[0]
    const code = ts.transpileModule(compiled.code, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
    }).outputText
    const render = new Function('Vue', code)(Vue) as () => unknown
    const app = createSSRApp({
      render: () => h(defineComponent({
        // Only the donut branch is under test; anything else the template
        // reaches for answers harmlessly rather than being listed by hand.
        setup: () => new Proxy({
          donut: { data: [{ name: 'أ', value: 1 }] }, donutData: [{ name: 'أ', value: 1 }],
          donutColors: ['#06c'], donutPlotHeight: 200, motionEpoch: 0, chartConfig: {},
          fontSize: 'medium', height: '240px', accessibleLabel: 'donut',
          donutTooltipTriggers: {}, bars: null, line: null, chart: { kind: 'donut' },
        } as Record<string | symbol, unknown>, {
          has: (target, key) => key in target || (typeof key === 'string' && !internal(key)),
          // Vue asks hasOwnProperty, not `in`, before exposing a binding.
          getOwnPropertyDescriptor: (target, key) => (
            key in target
              ? Reflect.getOwnPropertyDescriptor(target, key)
              : typeof key === 'string' && !internal(key)
                ? { configurable: true, enumerable: true, value: () => '' }
                : undefined
          ),
          get: (target, key) => {
            if (key in target) return target[key]
            if (typeof key === 'symbol' || internal(key as string)) return undefined
            return () => ''
          },
        }),
        render,
      })),
    })
    for (const match of code.matchAll(/_resolveComponent\("([^"]+)"\)/g)) {
    const name = match[1]!
      app.component(name, defineComponent({
        inheritAttrs: false,
        setup: (_, { slots, attrs }) => () => h('div', attrs, slots.default?.()),
      }))
    }
    const html = await renderToString(app)
    expect(html).toContain('data-testid="chart-canvas"')
    // Both the container and the donut itself are told not to animate; a single
    // survivor is enough to tween the ring back into torn arcs.
    const durations = [...html.matchAll(/duration="([^"]*)"/g)].map(match => match[1]!)
    expect(durations).toEqual(['0', '0'])
  })
})

describe('DashboardChart production tooltip behavior', () => {
  it('keeps display formatting for measured values such as tracked progress percentages', () => {
    const barTooltip = loadProductionBarTooltip()

    expect(barTooltip({
      data: {
        name: 'Project 1',
        values: { progress: 50 },
        displayValues: { progress: '50%' },
      },
    })).toEqual({ progress: '50%' })
  })

  it('keeps semantic unavailable values and raw numeric values when no display value exists', () => {
    const barTooltip = loadProductionBarTooltip()

    expect(barTooltip({
      data: {
        name: 'Project without tasks',
        values: { progress: null },
        stateLabel: 'No tasks',
      },
    })).toEqual({ progress: 'No tasks' })
    expect(barTooltip({
      data: {
        name: 'Project 2',
        values: { progress: 7 },
      },
    })).toEqual({ progress: 7 })
  })
})

describe('DashboardChart line plot domain', () => {
  it('starts at zero for non-negative values and keeps headroom above the highest', () => {
    const [low, high] = loadProductionLineYDomain([{ x: 1, planned: 0 }, { x: 2, planned: 100, earned: 40 }])
    expect(low).toBe(0)
    expect(high).toBeCloseTo(108)
  })

  it('reaches below zero so a negative marker (a net refund) stays inside the plot', () => {
    const [low, high] = loadProductionLineYDomain([{ x: 1, planned: 50 }, { x: 2, actual: -200 }])
    expect(low).toBeCloseTo(-216)
    expect(high).toBeCloseTo(54)
  })

  it('never collapses to an empty domain when every value is zero', () => {
    const [low, high] = loadProductionLineYDomain([{ x: 1, planned: 0 }])
    expect([low, high]).toEqual([0, 1.08])
  })
})

function extractStatements(names: string[]) {
  const ast = ts.createSourceFile('DashboardChart.ts', script, ts.ScriptTarget.Latest, true)
  return names.map((name) => {
    const stmt = ast.statements.find(s =>
      (ts.isFunctionDeclaration(s) && s.name?.text === name)
      || (ts.isVariableStatement(s) && s.declarationList.declarations.some(d => ts.isIdentifier(d.name) && d.name.text === name)),
    )
    if (!stmt) throw new Error(`DashboardChart symbol ${name} was not found`)
    return stmt.getText(ast)
  }).join('\n')
}

function evalProduction<T>(names: string[], prelude: string, ret: string, env: Record<string, unknown> = {}): T {
  const source = `${prelude}\n${extractStatements(names)}\nreturn (${ret})`
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 },
  }).outputText
  const keys = ['computed', ...Object.keys(env)]
  const values = [computed, ...Object.values(env)]
  return new Function(...keys, code)(...values) as T
}

describe('DashboardChart palette, hue separation, and data-app observation', () => {
  const paletteTokens = ['#15803d', '#0f766e', '#a16207', '#be185d', '#4d7c0f', '#2563eb']
  const indigoTokens = ['#3d47b8', '#0f766e', '#a16207', '#be185d', '#4d7c0f', '#2563eb']

  it('uses --chart-1 for primary palette and skips teal when --chart-1 is green', () => {
    const inboxStatus = evalProduction<string[]>(
      ['parseColorHue', 'orderedChartColors', 'colorsFor'],
      'const chartColors = { value: paletteTokens }',
      `colorsFor('bar', 'status', 4)`,
      { paletteTokens },
    )
    expect(inboxStatus).toEqual(['#15803d', '#2563eb', '#a16207', '#be185d'])

    const inboxPrimary = evalProduction<string[]>(
      ['parseColorHue', 'orderedChartColors', 'colorsFor'],
      'const chartColors = { value: paletteTokens }',
      `colorsFor('bar', 'primary', 1)`,
      { paletteTokens },
    )
    expect(inboxPrimary).toEqual(['#15803d'])

    const projectsStatus = evalProduction<string[]>(
      ['parseColorHue', 'orderedChartColors', 'colorsFor'],
      'const chartColors = { value: indigoTokens }',
      `colorsFor('bar', 'status', 3)`,
      { indigoTokens },
    )
    expect(projectsStatus).toEqual(['#3d47b8', '#0f766e', '#a16207'])
  })

  it('observes data-app attribute changes on documentElement', () => {
    expect(script).toMatch(/attributeFilter:\s*\[[^\]]*'data-app'[^\]]*\]/)
  })
})

describe('DashboardChart RTL bar ordering, ticks, decimals, and headroom', () => {
  it('reverses intra-group series order for RTL multi-series vertical bars only', () => {
    const rtlMulti = evalProduction<number[]>(
      ['reverseBarSeries', 'plottedSeriesIndices'],
      'const isRtl = { value: true }; const bars = { value: { orientation: "vertical", series: [{ key: "a" }, { key: "b" }, { key: "c" }] } }',
      'plottedSeriesIndices.value',
    )
    expect(rtlMulti).toEqual([2, 1, 0])

    const ltrMulti = evalProduction<number[]>(
      ['reverseBarSeries', 'plottedSeriesIndices'],
      'const isRtl = { value: false }; const bars = { value: { orientation: "vertical", series: [{ key: "a" }, { key: "b" }] } }',
      'plottedSeriesIndices.value',
    )
    expect(ltrMulti).toEqual([0, 1])
  })

  it('formats fractional ticks on decimal charts and restricts small integer count charts to integer ticks with headroom', () => {
    const fractionalChart = {
      kind: 'bar',
      orientation: 'vertical',
      series: [{ key: 'cost', label: 'Cost' }],
      data: [{ name: '01/12', values: { cost: 0.75 } }, { name: '02/12', values: { cost: 1.9 } }],
    }
    const fractional = evalProduction<{ yDomain: [number, number]; tickValues: number[] | undefined; halfTick: string }>(
      ['decimalFormatter', 'numberFormatter', 'formatNumber', 'percentFormatter', 'formatPercent', 'barNumericValues', 'barDataMax', 'barHasFractionalValues', 'barYDomain', 'barValueTickValues', 'valueTick'],
      'const locale = { value: "en-US" }; const mirrorValues = { value: false }; const barData = { value: chart.data }; const bars = { value: chart }',
      '{ yDomain: barYDomain.value, tickValues: barValueTickValues.value, halfTick: valueTick(0.5) }',
      { chart: fractionalChart },
    )
    expect(fractional.halfTick).toBe('0.5')
    expect(fractional.tickValues).toBeUndefined()
    expect(fractional.yDomain[1]).toBeCloseTo(2.09)

    const smallCountChart = {
      kind: 'bar',
      orientation: 'vertical',
      series: [{ key: 'count', label: '' }],
      data: [{ name: '0-25%', values: { count: 1 } }, { name: '26-50%', values: { count: 0 } }],
    }
    const smallCount = evalProduction<{ yDomain: [number, number]; tickValues: number[] | undefined }>(
      ['barNumericValues', 'barDataMax', 'barHasFractionalValues', 'barYDomain', 'barValueTickValues'],
      'const mirrorValues = { value: false }; const barData = { value: chart.data }; const bars = { value: chart }',
      '{ yDomain: barYDomain.value, tickValues: barValueTickValues.value }',
      { chart: smallCountChart },
    )
    expect(smallCount.tickValues).toEqual([0, 1])
    expect(smallCount.yDomain[1]).toBeCloseTo(1.1)
  })

  it('fits <= 8 categories without dropping ticks and steps > 8 categories at narrow widths', () => {
    const sixBuckets = Array.from({ length: 6 }, (_, i) => ({ name: `B${i}` }))
    const sixTicks = evalProduction<number[]>(
      ['usableBarWidth', 'barTickValues'],
      'const isRtl = { value: true }; const bars = { value: { orientation: "vertical" } }; const plotData = { value: sixBuckets }; const barPlotWidth = { value: 320 }; const isNarrowViewport = { value: true }',
      'barTickValues.value',
      { sixBuckets },
    )
    expect(sixTicks).toEqual([0, 1, 2, 3, 4, 5])

    const twelveDays = Array.from({ length: 12 }, (_, i) => ({ name: `${i + 1}/12` }))
    const narrowTicks = evalProduction<number[]>(
      ['usableBarWidth', 'barTickValues'],
      'const isRtl = { value: true }; const bars = { value: { orientation: "vertical" } }; const plotData = { value: twelveDays }; const barPlotWidth = { value: 320 }; const isNarrowViewport = { value: true }',
      'barTickValues.value',
      { twelveDays },
    )
    expect(narrowTicks.length).toBeLessThanOrEqual(6)
    expect(narrowTicks.at(-1)).toBe(11)

    const wideTicks = evalProduction<number[]>(
      ['usableBarWidth', 'barTickValues'],
      'const isRtl = { value: true }; const bars = { value: { orientation: "vertical" } }; const plotData = { value: twelveDays }; const barPlotWidth = { value: 640 }; const isNarrowViewport = { value: false }',
      'barTickValues.value',
      { twelveDays },
    )
    expect(wideTicks).toHaveLength(12)
  })

  it('tightens horizontal bar plot height and uses 200ms motion duration', () => {
    const threeRows = evalProduction<number>(
      ['barPlotHeight'],
      'const bars = { value: { orientation: "horizontal", series: [{ key: "c" }] } }; const barData = { value: [1, 2, 3] }; const panelHeight = { value: 300 }; const barLegendHeight = { value: 0 }',
      'barPlotHeight.value',
    )
    expect(threeRows).toBe(188)

    const duration = evalProduction<number>(
      ['chartDuration'],
      'const prefersReducedMotion = { value: false }; const barData = { value: [1, 2, 3] }',
      'chartDuration.value',
    )
    expect(duration).toBe(200)

    const horizPadding = evalProduction<Record<string, number>>(
      ['barPadding'],
      'const bars = { value: { orientation: "horizontal" } }',
      'barPadding.value',
    )
    expect(horizPadding).toEqual({ top: 0, right: 0, bottom: 0, left: 0 })

    const vertPadding = evalProduction<Record<string, number>>(
      ['barPadding'],
      'const bars = { value: { orientation: "vertical" } }',
      'barPadding.value',
    )
    expect(vertPadding).toEqual({ top: 8, right: 0, bottom: 4, left: 0 })
  })

  it('places series[0] on the right and series[1] on the left for 2-series finance bars in RTL', () => {
    const financeChart = {
      kind: 'bar',
      orientation: 'vertical',
      palette: 'finance',
      series: [{ key: 'planned', label: 'المخطط' }, { key: 'actual', label: 'الفعلي' }],
      data: [{ name: 'P1', values: { planned: 1000, actual: 300 } }],
    }
    const result = evalProduction<{ leftValue: number; rightValue: number; leftColor: string; rightColor: string }>(
      ['parseColorHue', 'orderedChartColors', 'colorsFor', 'barPalette', 'barColors', 'mirrorValues', 'reverseBarSeries', 'plottedSeriesIndices', 'barColor', 'barY'],
      'const isRtl = { value: true }; const chartColors = { value: ["#3d47b8", "#0f766e", "#a16207", "#be185d", "#4d7c0f", "#2563eb"] }; const toneColor = () => "#000"; const bars = { value: chart }',
      `(() => {
        const d = chart.data[0]
        const ys = plottedSeriesIndices.value.map(orig => barY(d, 0, orig))
        const cs = plottedSeriesIndices.value.map((_, plottedIdx) => barColor(d, plottedSeriesIndices.value[plottedIdx]))
        return { leftValue: ys[0], rightValue: ys[1], leftColor: cs[0], rightColor: cs[1] }
      })()`,
      { chart: financeChart },
    )
    expect(result).toEqual({
      leftValue: 300,
      rightValue: 1000,
      leftColor: '#3d47b8',
      rightColor: '#0f766e',
    })
  })
})

describe('DashboardChart donut center label and EVM line RTL', () => {
  it('scales donut center label font size by length and isolates LTR currency strings', () => {
    const currency = evalProduction<{ label: string; size: string }>(
      ['donutCenterLabel', 'donutCenterFontSize'],
      'const donut = { value: { centerLabel: "US$ 43.35" } }; const fontSize = { value: "medium" }',
      '{ label: donutCenterLabel.value, size: donutCenterFontSize.value }',
    )
    expect(currency.label).toBe('\u2066US$ 43.35\u2069')
    expect(currency.size).toBe('15px')

    const medium = evalProduction<string>(
      ['donutCenterFontSize'],
      'const donut = { value: { centerLabel: "1,250" } }; const fontSize = { value: "medium" }',
      'donutCenterFontSize.value',
    )
    expect(medium).toBe('20px')

    const short = evalProduction<string>(
      ['donutCenterFontSize'],
      'const donut = { value: { centerLabel: "84%" } }; const fontSize = { value: "medium" }',
      'donutCenterFontSize.value',
    )
    expect(short).toBe('26px')
  })

  it('mirrors line X values in RTL while keeping line points ascending', () => {
    const lineChart = {
      kind: 'line',
      series: { key: 'pv', label: 'PV' },
      seriesDisplay: '100',
      data: [{ x: 20000, y: 10 }, { x: 20010, y: 50 }, { x: 20020, y: 100 }],
      markers: [{ key: 'ev', label: 'EV', display: '40', x: 20010, y: 40, tone: 'success' }],
    }
    const rtl = evalProduction<{ rows: Array<{ x: number }>; xDomain: [number, number] }>(
      ['lineRows', 'lineXDomain'],
      'const isRtl = { value: true }; const line = { value: lineChart }',
      '{ rows: lineRows.value, xDomain: lineXDomain.value }',
      { lineChart },
    )
    expect(rtl.xDomain).toEqual([-20020, -20000])
    expect(rtl.rows.slice(0, 3).map(r => r.x)).toEqual([-20020, -20010, -20000])
    expect(rtl.rows[3]!.x).toBe(-20010)
  })
})

describe('ChartContainer and ChartTooltipContent hygiene', () => {
  it('uses CSS variables instead of retired Tailwind classes in ChartContainer', () => {
    const containerSrc = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../../charts/ChartContainer.vue'), 'utf8')
    expect(containerSrc).not.toContain('!fill-muted-foreground')
    expect(containerSrc).not.toContain('!stroke-border/50')
    expect(containerSrc).toContain('--ui-text-muted')
    expect(containerSrc).toContain('--ui-border')
  })

  it('uses Intl.NumberFormat instead of raw toLocaleString in ChartTooltipContent', () => {
    const tooltipSrc = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../../charts/ChartTooltipContent.vue'), 'utf8')
    expect(tooltipSrc).not.toContain('.toLocaleString()')
    expect(tooltipSrc).toContain('Intl.NumberFormat')
  })
})
