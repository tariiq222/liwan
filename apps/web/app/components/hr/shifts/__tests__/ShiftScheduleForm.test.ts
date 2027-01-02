import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { HrShiftColorSchema } from '@liwan/contracts'
import { fakeT } from '@liwan/ui/test/helpers/renderShared'
import { shiftColorVar } from '../../../../utils/hrShiftColor'

const filename = resolve(import.meta.dirname, '../ShiftScheduleForm.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const toCommonJs = (source: string) => ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
}).outputText
// The script and the template are compiled apart, so a test reads the setup state and renders it.
const script = compileScript(descriptor, { id: 'schedule-form' })
const scriptCode = toCommonJs(script.content)
const templateCode = toCommonJs(compileTemplate({
  source: descriptor.template!.content,
  filename,
  id: 'schedule-form',
  compilerOptions: { bindingMetadata: script.bindings, expressionPlugins: ['typescript'] },
}).code)

class ApiError extends Error {
  constructor(message: string, readonly field: string) { super(message) }
}

const create = vi.fn()
const update = vi.fn()
let hydrated = true
beforeEach(() => {
  create.mockReset()
  update.mockReset()
  hydrated = true
})

function evaluate(code: string, globals: Record<string, unknown>) {
  const mutation = (mutateAsync: unknown) => () => ({ mutateAsync, isPending: Vue.ref(false) })
  const modules: Record<string, unknown> = {
    'vue': Vue,
    '@liwan/contracts': { HrShiftColorSchema },
    '@/composables/useApi': { ApiError },
    '@/utils/hrShiftWeek': { SHIFT_WEEK_START: '6' },
    '@/utils/hrShiftColor': { shiftColorVar },
    '@/composables/useHrShifts': { useCreateHrShiftSchedule: mutation(create), useUpdateHrShiftSchedule: mutation(update) },
    '@/components/hr/shifts/ShiftAttendanceEditor.vue': { __esModule: true, default: { render: () => null } },
  }
  const require = (specifier: string) => {
    if (specifier in modules) return modules[specifier]
    throw new Error(`ShiftScheduleForm.vue imports ${specifier}; add it to the test modules`)
  }
  const exports: Record<string, unknown> = {}
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
  return exports
}

type State = { color: string; dirty: boolean; submit: () => Promise<void> }

async function mount(props: Record<string, unknown> = {}) {
  const component = evaluate(scriptCode, {
    ref: Vue.ref, computed: Vue.computed, nextTick: Vue.nextTick,
    useI18n: () => ({ t: fakeT() }),
    useHydrated: () => Vue.ref(hydrated),
    useMe: () => ({ me: Vue.ref({ tz: 'Asia/Riyadh' }) }),
  }).default as { setup: (props: unknown, context: unknown) => Record<string, unknown> }
  const bindings = component.setup({ backTo: '/back', ...props }, { expose: () => {}, emit: () => {} })
  const state = Vue.proxyRefs(bindings) as unknown as State

  let radio: Record<string, unknown> = {}
  const render = async () => {
    const app = Vue.createSSRApp({
      setup: () => bindings,
      render: evaluate(templateCode, {}).render as Vue.ComponentOptions['render'],
    })
    app.config.warnHandler = () => undefined
    app.config.globalProperties.t = fakeT() as never
    app.config.globalProperties.props = { backTo: '/back', ...props }
    const slotted = Vue.defineComponent({ inheritAttrs: false, setup(_, { slots }) { return () => Vue.h('div', slots.default?.()) } })
    app.component('UFormField', Vue.defineComponent({
      inheritAttrs: false,
      setup(_, { attrs, slots }) { return () => Vue.h('div', { 'data-field': attrs.name }, [attrs.error as string | undefined, slots.default?.()]) },
    }))
    for (const tag of ['UForm', 'SharedFormSection', 'SharedFormActions']) app.component(tag, slotted)
    for (const tag of ['SharedUnsavedChanges', 'UAlert', 'UInput', 'UButton']) app.component(tag, { render: () => null })
    app.component('URadioGroup', Vue.defineComponent({
      inheritAttrs: false,
      setup(_, { attrs, slots }) {
        radio = attrs
        return () => Vue.h('fieldset', { disabled: attrs.disabled }, (attrs.items as { value: string; label: string }[])
          .map(item => Vue.h('label', { 'data-value': item.value }, slots.label?.({ item }))))
      },
    }))
    return renderToString(app)
  }
  const html = await render()
  const choose = (value: string) => (radio['onUpdate:modelValue'] as (next: string) => void)(value)
  return { html, render, state, choose, radio }
}

const schedule = {
  id: 4, name: 'Day', tz: 'Asia/Riyadh', two_weeks: false, hours_per_week: 20, active: true, is_default: false, color: 'teal',
  attendances: [{ dayofweek: '0', day_period: 'morning', hour_from: 8, hour_to: 12, week_type: null }],
}

describe('ShiftScheduleForm colour', () => {
  it('offers every colour with a text label and a dot for the coloured ones', async () => {
    const { html, radio } = await mount()
    expect((radio.items as { value: string }[]).map(item => item.value)).toEqual(['none', 'ink', 'teal', 'amber', 'olive', 'blue'])
    for (const value of ['none', 'ink', 'teal', 'amber', 'olive', 'blue']) expect(html).toContain(`hrShifts.colors.${value}`)
    expect(html.match(/background-color:var\(--chart-\d\)/g)).toEqual(
      [1, 2, 3, 5, 6].map(index => `background-color:var(--chart-${index})`),
    )
  })

  it('starts at none and sends the chosen colour on create', async () => {
    const { state, choose, radio } = await mount()
    expect(radio.modelValue).toBe('none')
    choose('amber')
    ;(state as unknown as { name: string }).name = 'Night'
    await state.submit()
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ color: 'amber' }))
  })

  it('starts from the schedule colour, turns dirty on colour alone and patches it', async () => {
    const { state, choose, radio } = await mount({ schedule })
    expect(radio.modelValue).toBe('teal')
    expect(state.dirty).toBe(false)
    choose('amber')
    expect(state.dirty).toBe(true)
    await state.submit()
    expect(update).toHaveBeenCalledWith({ id: 4, patch: expect.objectContaining({ color: 'amber' }) })
  })

  it('disables the colour control before hydration', async () => {
    hydrated = false
    const { html } = await mount()
    expect(html).toContain('<fieldset disabled>')
  })

  it('offers the colour alone for the company default schedule and patches only it', async () => {
    const { html, state, choose } = await mount({ schedule: { ...schedule, tz: '', is_default: true } })
    expect([...html.matchAll(/data-field="([^"]+)"/g)].map(match => match[1])).toEqual(['hr-shift-schedule-color'])
    expect(html).not.toContain('hrShifts.form.requiredHint')
    choose('olive')
    await state.submit()
    expect(update).toHaveBeenCalledWith({ id: 4, patch: { color: 'olive' } })
  })

  it('shows a refused colour, lines or hours next to their own control', async () => {
    const { render, state } = await mount({ schedule })
    for (const field of ['color', 'attendances', 'hour_to']) {
      update.mockRejectedValueOnce(new ApiError(`refused-${field}`, field))
      await state.submit()
      expect(await render()).toContain(`refused-${field}`)
    }
  })
})
