import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { fakeT } from '@liwan/ui/test/helpers/renderShared'
import { shiftColorVar } from '../../../../utils/hrShiftColor'

const filename = resolve(import.meta.dirname, '../ShiftWeekGrid.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const code = ts.transpileModule(compileScript(descriptor, { id: 'week-grid', inlineTemplate: true }).content, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
}).outputText

function load(): Vue.Component {
  const modules: Record<string, unknown> = { 'vue': Vue, '@/utils/hrShiftColor': { shiftColorVar } }
  const require = (specifier: string) => {
    if (specifier in modules) return modules[specifier]
    throw new Error(`ShiftWeekGrid.vue imports ${specifier}; add it to the test modules`)
  }
  const globals: Record<string, unknown> = {
    computed: Vue.computed,
    useI18n: () => ({ t: fakeT({ 'hrShifts.weekHours': 'hrShifts.weekHours:{hours}' }), locale: Vue.ref('ar') }),
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
  return exports.default!
}

type Color = 'none' | 'ink' | 'teal' | 'amber' | 'olive' | 'blue'
const day = (date: string, color: Color, worked = true) => ({
  date,
  schedule: { id: 1, name: `schedule-${color}`, color },
  shifts: worked ? [{ hour_from: 8, hour_to: 16, day_period: 'full_day' }] : [],
})
const week = (job_title: string, days: ReturnType<typeof day>[]) => ({
  employee: { id: 1, name: 'سارة' }, job_title, week_hours: 42.5, days,
})

async function render(props: Record<string, unknown>) {
  const app = Vue.createSSRApp({ render: () => Vue.h(load(), { caption: 'week', ...props }) })
  app.config.warnHandler = () => undefined
  app.component('USelect', Vue.defineComponent({ inheritAttrs: false, setup: () => () => Vue.h('select') }))
  const html = await renderToString(app)
  const [desktop, mobile] = html.split('data-testid="hr-shifts-week-mobile"') as [string, string]
  return { html, desktop, mobile }
}

const stripes = (html: string) => [...html.matchAll(/border-inline-start-color:([^;"]+)/g)].map(match => match[1])

describe('ShiftWeekGrid', () => {
  it('shows the job title and the week hours under the name in both layouts', async () => {
    const { desktop, mobile } = await render({ weeks: [week('محللة', [day('2026-11-01', 'teal')])] })
    for (const layout of [desktop, mobile]) {
      expect(layout).toContain('محللة')
      expect(layout).toContain('hrShifts.weekHours:42.5')
      expect(layout.indexOf('سارة')).toBeLessThan(layout.indexOf('محللة'))
    }
  })

  it('renders no line for an empty job title', async () => {
    const { html } = await render({ weeks: [week('', [day('2026-11-01', 'teal')])] })
    expect(html).not.toContain('data-testid="hr-shifts-job-title"')
    expect(html).toContain('hrShifts.weekHours:42.5')
  })

  it('stripes only the scheduled days of a coloured schedule, and keeps the schedule name', async () => {
    const days = [day('2026-11-01', 'teal'), day('2026-11-02', 'teal', false), day('2026-11-03', 'none'), day('2026-11-04', 'blue')]
    const { desktop, mobile } = await render({ weeks: [week('محللة', days)] })
    for (const layout of [desktop, mobile]) {
      expect(stripes(layout)).toEqual(['var(--chart-2)', 'var(--chart-6)'])
      expect(layout.match(/border-s-\[3px\]/g)).toHaveLength(2)
      expect(layout).toContain('schedule-teal')
      expect(layout).toContain('schedule-blue')
    }
  })

  it('shows neither title nor hours without the employee, and no select without schedules', async () => {
    const { html } = await render({ weeks: [week('محللة', [day('2026-11-01', 'teal')])], showEmployee: false })
    expect(html).not.toContain('محللة')
    expect(html).not.toContain('hrShifts.weekHours')
    expect(html).not.toContain('<select')
  })
})
