import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { it as test, vi } from 'vitest'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { ApiError } from '../../../composables/useApi'
import { HrWorkSchedulePatchSchema } from '@liwan/contracts'

const filename = resolve(import.meta.dirname, '../WorkWeekForm.vue')
const schedule = { id: 7, name: 'Company week', tz: 'Asia/Riyadh', two_weeks: false, hours_per_week: 40, active: true, attendances: [{ dayofweek: '6', day_period: 'morning', hour_from: 8, hour_to: 16, week_type: null }] }
const initial = { default_schedule: schedule, choices: [{ id: 7, name: 'Company week' }, { id: 9, name: 'Other' }], other_schedule_employee_count: 2 }
const useI18n = () => ({ t: (key: string) => key })
vi.stubGlobal('useI18n', useI18n)

function load(hydrated = true, canEdit = true) {
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const code = ts.transpileModule(compileScript(descriptor, { id: 'work-week-form' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return'), { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const calls: Record<string, unknown>[] = []
  let failure: unknown
  const patch = async (body: Record<string, unknown>) => { calls.push(body); if (failure) throw failure; return { ...initial, default_schedule: { ...schedule, ...body } } }
  const switchCalls: { default_schedule_id: number }[] = []
  const switchDefault = async (body: { default_schedule_id: number }) => { switchCalls.push(body); return { ...initial, default_schedule: { ...schedule, id: body.default_schedule_id } } }
  const bindings = { ShiftAttendanceEditor: {}, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, nextTick: Vue.nextTick, _defineComponent: Vue.defineComponent, useI18n, useHydrated: () => Vue.ref(hydrated), useSettingsForm, HrWorkSchedulePatchSchema, usePatchHrWorkSchedule: () => ({ mutateAsync: patch }), useSwitchHrWorkScheduleDefault: () => ({ mutateAsync: switchDefault }) }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const props = Vue.reactive({ settings: structuredClone(initial), canEdit, reloadSettings: async () => structuredClone(initial) })
  const form = component.setup(props, { expose() {}, emit() {} })
  return { form, props, calls, switchCalls, fail: (error: unknown) => { failure = error } }
}

test('base work week saves calendar lines against the default id the manager read', async () => {
  const { form, calls } = load()
  form.draft.value.name = 'Changed week'
  await form.submit()
  assert.equal(calls.length, 1)
  assert.equal(calls[0]?.default_schedule_id, 7)
  assert.equal(calls[0]?.name, 'Changed week')
  assert.equal(form.state.value.dirty, false)
})
test('base work week refuses writes before hydration and without manage', async () => {
  for (const [hydrated, canEdit] of [[false, true], [true, false]]) {
    const { form, calls, switchCalls } = load(hydrated, canEdit)
    form.draft.value.name = 'Changed'
    form.selectedDefault.value = 9
    await form.submit()
    await form.switchDefault()
    assert.equal(calls.length, 0)
    assert.equal(switchCalls.length, 0)
  }
})
test('a stale default preserves its draft and locks repeat writes until explicit reload', async () => {
  const { form, calls, fail } = load()
  form.draft.value.name = 'Draft'
  fail(new ApiError(409, 'conflict', 'Default changed'))
  await form.submit()
  assert.equal(form.state.value.conflict, true)
  assert.equal(form.draft.value.name, 'Draft')
  await form.submit()
  assert.equal(calls.length, 1)
  await form.reload()
  assert.equal(form.state.value.conflict, false)
  assert.equal(form.draft.value.name, 'Company week')
})
test('default switching is separate from calendar edits and blocks while the calendar draft is dirty', async () => {
  const { form, switchCalls } = load()
  form.selectedDefault.value = 9
  form.draft.value.name = 'Draft'
  await form.switchDefault()
  assert.equal(switchCalls.length, 0)
  form.revert()
  await form.switchDefault()
  assert.deepEqual(switchCalls, [{ default_schedule_id: 9 }])
})

test('a background switch to a different default locks a draft even if the calendar has the same name and hours', async () => {
  const { form, props, calls } = load()
  form.draft.value.name = 'Draft'
  props.settings = { ...initial, default_schedule: { ...schedule, id: 9 } }
  await Vue.nextTick()
  assert.equal(form.state.value.conflict, true)
  await form.submit()
  assert.equal(calls.length, 0)
})
