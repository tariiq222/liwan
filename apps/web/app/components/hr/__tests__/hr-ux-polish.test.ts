import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { parseMoneyInput } from '../../../utils/moneyInput'
import { formatPayrollAmount } from '../../../utils/payrollFormat'
import { shiftColorVar } from '../../../utils/hrShiftColor'

const HR_COMPONENTS = resolve(import.meta.dirname, '..')

function compileSfc(relPath: string, bindings: Record<string, unknown>) {
  const filename = resolve(HR_COMPONENTS, relPath)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: relPath }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const transpile = (source: string) => ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const template = compileTemplate({
    source: descriptor.template!.content,
    filename,
    id: relPath,
    compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
  })
  const render = new Function('Vue', transpile(template.code))(Vue)
  return { component, render }
}

describe('HR UX polish regressions', () => {
  it('renders contract dates in LTR bdi and pluralized notice period on EmployeeProperties', async () => {
    const t = (key: string, params?: Record<string, unknown>, plural?: number) =>
      plural !== undefined ? `${key}:${plural}:${params?.count ?? ''}` : key
    const { component, render } = compileSfc('EmployeeProperties.vue', {
      _defineComponent: Vue.defineComponent,
      useI18n: () => ({ t }),
      formatDate,
    })
    const employee = {
      id: 7,
      name: 'Noura',
      job_title: 'Engineer',
      department: { id: 1, name: 'Engineering' },
      work_email: 'noura@example.test',
      work_phone: '+966500000001',
      manager: { id: 2, name: 'Tariq' },
      nationality: { id: 192, name: 'Saudi Arabia' },
      active: true,
      access: null,
      user_id: null,
      contract: {
        start_date: '2026-01-01',
        end_date: '2027-01-01',
        probation_end_date: '2026-04-01',
        identity_expiry_date: '2028-05-15',
        notice_period_days: 60,
      },
    }
    const state = component.setup({ employee }, { expose: () => {}, emit: () => {} })
    const rows: Array<{ label: unknown; value: unknown }> = []
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ employee, ...state }), render }))
    app.component('SharedPropertiesPanel', Vue.defineComponent({
      setup(_, { slots }) { return () => Vue.h('dl', slots.default?.()) },
    }))
    app.component('SharedPropertyRow', Vue.defineComponent({
      inheritAttrs: false,
      setup(_, { attrs, slots }) {
        return () => {
          const children = slots.default?.() ?? []
          rows.push({ label: attrs.label, value: attrs.value })
          return Vue.h('div', { 'data-label': attrs.label, 'data-value': attrs.value }, children)
        }
      },
    }))
    const html = await renderToString(app)
    expect(rows.map(row => row.label)).toContain('hr.employee.contract.start')
    expect(rows.map(row => row.label)).toContain('hr.employee.contract.end')
    expect(rows.map(row => row.label)).toContain('hr.employee.contract.probationEnd')
    expect(rows.map(row => row.label)).toContain('hr.employee.contract.identityExpiry')
    expect(rows.find(row => row.label === 'hr.employee.contract.noticePeriod')?.value).toBe('hr.employee.contract.noticePeriodValue:60:60')
    expect(html).toContain('<bdi dir="ltr">noura@example.test</bdi>')
    expect(html).toContain('<bdi dir="ltr">+966500000001</bdi>')
    expect(html).toContain(`<bdi dir="ltr">${formatDate('2026-01-01')}</bdi>`)
    expect(html).toContain(`<bdi dir="ltr">${formatDate('2027-01-01')}</bdi>`)
    expect(html).toContain(`<bdi dir="ltr">${formatDate('2026-04-01')}</bdi>`)
    expect(html).toContain(`<bdi dir="ltr">${formatDate('2028-05-15')}</bdi>`)
  })

  it('tracks unsaved drafts, prunes off-page drafts on page switch, and avoids orphaned labels on read-only mobile rows in PayrollInputsTable', async () => {
    const emit = vi.fn()
    const { component, render } = compileSfc('payroll/PayrollInputsTable.vue', {
      _defineComponent: Vue.defineComponent,
      computed: Vue.computed,
      reactive: Vue.reactive,
      ref: Vue.ref,
      watch: Vue.watch,
      useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }),
      useHydrated: () => Vue.ref(true),
      parseMoneyInput,
      formatPayrollAmount,
    })
    const row = {
      id: 11,
      employee: { id: 3, name: 'Sara' },
      department: { id: 1, name: 'HR' },
      paid_days: 30,
      iban_missing: false,
      inputs: { overtime_amount: 0, absence_days: 0, bonus_amount: 100, deduction_amount: 0, advance_recovery_amount: 0 },
      gross: 8100,
      deductions: 0,
      net: 8100,
    }
    const props = Vue.reactive({
      rows: [row],
      rowTo: () => '/hr/payroll/1/payslips/11',
      totals: { gross: 8100, deductions: 0, net: 8100 },
      caption: 'Register',
      editable: true,
      saving: [] as string[],
      loading: false,
    })
    const state = component.setup(props, { expose: () => {}, emit })
    expect(state.hasUnsavedChanges.value).toBe(false)
    expect(state.justSaved.value).toBe(false)

    state.edit(row, 'bonus_amount', '250')
    expect(state.hasPendingDrafts.value).toBe(true)
    expect(state.hasUnsavedChanges.value).toBe(true)

    state.commit(row, 'bonus_amount')
    expect(emit).toHaveBeenCalledWith('save', { payslipId: 11, body: { bonus_amount: 250 } })

    props.saving = ['11:bonus_amount']
    await Vue.nextTick()
    expect(state.isSaving.value).toBe(true)

    props.rows = [{ ...row, inputs: { ...row.inputs, bonus_amount: 250 } }]
    props.saving = []
    await Vue.nextTick()
    expect(state.hasPendingDrafts.value).toBe(false)
    expect(state.hasUnsavedChanges.value).toBe(false)
    expect(state.justSaved.value).toBe(true)

    // Uncommitted draft on page 1 is cleared when props.rows swaps to page 2 without falsely marking saved.
    state.edit(row, 'overtime_amount', '50')
    expect(state.hasPendingDrafts.value).toBe(true)
    props.rows = [{ ...row, id: 12, employee: { id: 4, name: 'Omar' } }]
    await Vue.nextTick()
    expect(state.hasPendingDrafts.value).toBe(false)
    expect(state.justSaved.value).toBe(false)

    // Read-only mobile rows render plain spans instead of orphaned <label for=...>.
    props.editable = false
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ props, ...state }), render }))
    app.component('SharedUnsavedChanges', Vue.defineComponent({ render: () => null }))
    app.component('SharedStatusBadge', Vue.defineComponent({ render: () => null }))
    app.component('NuxtLink', Vue.defineComponent({ setup(_, { slots }) { return () => Vue.h('a', slots.default?.()) } }))
    app.component('UInput', Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('input', attrs) } }))
    app.component('SharedDataTable', Vue.defineComponent({
      props: ['rows'],
      setup(tableProps, { slots }) {
        return () => Vue.h('div', (tableProps.rows as unknown[]).map(item => slots['mobile-row']?.({ row: item })))
      },
    }))
    const readOnlyHtml = await renderToString(app)
    expect(readOnlyHtml).not.toContain('<label')
    expect(readOnlyHtml).toContain('hrPayroll.register.inputs.bonus_amount')
  })

  it('derives activeScheduleId in ShiftWeekGrid only when every day in the week shares one active schedule', () => {
    const { component } = compileSfc('shifts/ShiftWeekGrid.vue', {
      _defineComponent: Vue.defineComponent,
      computed: Vue.computed,
      useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }),
      shiftColorVar,
    })
    const props = Vue.reactive({
      weeks: [],
      caption: 'Weekly shifts',
      schedules: [{ id: 5, name: 'Day' }, { id: 6, name: 'Night' }],
    })
    const state = component.setup(props, { expose: () => {}, emit: () => {} })
    const fullWeek = {
      employee: { id: 1, name: 'Ali' },
      days: [
        { date: '2026-11-01', schedule: { id: 5, name: 'Day' }, shifts: [{ hour_from: 8, hour_to: 16, day_period: 'full_day' }] },
        { date: '2026-11-02', schedule: { id: 5, name: 'Day' }, shifts: [] },
      ],
    }
    const partialWeek = {
      employee: { id: 4, name: 'Lama' },
      days: [
        { date: '2026-11-01', schedule: { id: 5, name: 'Day' }, shifts: [{ hour_from: 8, hour_to: 16, day_period: 'full_day' }] },
        { date: '2026-11-02', schedule: null, shifts: [] },
      ],
    }
    const mixedWeek = {
      employee: { id: 2, name: 'Mona' },
      days: [
        { date: '2026-11-01', schedule: { id: 5, name: 'Day' }, shifts: [] },
        { date: '2026-11-02', schedule: { id: 6, name: 'Night' }, shifts: [] },
      ],
    }
    const archivedWeek = {
      employee: { id: 3, name: 'Omar' },
      days: [{ date: '2026-11-01', schedule: { id: 99, name: 'Old' }, shifts: [] }],
    }
    const emptyWeek = { employee: { id: 5, name: 'Empty' }, days: [] }
    expect(state.activeScheduleId(fullWeek)).toBe(5)
    expect(state.activeScheduleId(partialWeek)).toBeUndefined()
    expect(state.activeScheduleId(mixedWeek)).toBeUndefined()
    expect(state.activeScheduleId(archivedWeek)).toBeUndefined()
    expect(state.activeScheduleId(emptyWeek)).toBeUndefined()
  })
})
