import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { it as test } from 'vitest'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import type { HrEmployeeDeparture } from '@liwan/contracts'

const filename = resolve(import.meta.dirname, '../DepartureForm.vue')
const empty: HrEmployeeDeparture = { employee: { id: 10, name: 'Noura' }, active: true, departure_date: null, reason: null, description: null }
function load({ hydrated = true, canManage = true, departure = empty } = {}) {
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const code = ts.transpileModule(compileScript(descriptor, { id: 'departure-form' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return'), { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const calls: Record<string, unknown>[] = []; const patches: { employeeId: number; patch: { departure_date: string } }[] = []; const emitted: unknown[][] = []
  const answer = { ...empty, departure_date: '2026-12-28', reason: { id: 3, name: 'Resignation' }, description: 'Saved' }
  const bindings = { computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, nextTick: Vue.nextTick, _defineComponent: Vue.defineComponent, useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(hydrated), useAccess: () => ({ can: (key: string) => key === 'hr.employees.manage' && canManage }), useHrDepartureReasons: () => ({ data: Vue.ref({ items: [{ id: 3, name: 'Resignation' }] }) }), useRegisterHrDeparture: () => ({ mutateAsync: async (body: Record<string, unknown>) => { calls.push(body); return answer }, isPending: Vue.ref(false) }), usePatchHrDeparture: () => ({ mutateAsync: async (body: { employeeId: number; patch: { departure_date: string } }) => { patches.push(body); return answer }, isPending: Vue.ref(false) }), lifecycleLaunchErrorMessage: () => 'error' }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const props = Vue.reactive({ departure, backTo: '/hr/employees/10' })
  const form = component.setup(props, { expose() {}, emit: (...event: unknown[]) => emitted.push(event) })
  return { form, calls, patches, emitted }
}

test('a departure is registered for the current employee without a clearance plan or body employee id', async () => {
  const { form, calls, emitted } = load()
  form.departureDate.value = '2026-12-28'; form.reasonId.value = 3
  await form.submit()
  assert.deepEqual(calls, [{ employeeId: 10, body: { departure_date: '2026-12-28', departure_reason_id: 3, description: '', set_contract_end: true } }])
  assert.equal(emitted[0]?.[0], 'saved')
})
test('a recorded departure edits the base fields instead of registering a second departure', async () => {
  const { form, calls, patches } = load({ departure: { ...empty, departure_date: '2026-12-27', reason: { id: 3, name: 'Resignation' } } })
  form.departureDate.value = '2026-12-28'
  await form.submit()
  assert.equal(calls.length, 0)
  assert.equal(patches[0]?.employeeId, 10)
  assert.equal(patches[0]?.patch.departure_date, '2026-12-28')
})
test('base departure writes require hydration and employee-manage capability', async () => {
  for (const options of [{ hydrated: false }, { canManage: false }]) {
    const { form, calls } = load(options)
    form.departureDate.value = '2026-12-28'; form.reasonId.value = 3
    await form.submit()
    assert.equal(calls.length, 0)
  }
})

test('a successful departure save releases the draft guard before navigation even when contract-end was unchecked', async () => {
  const { form } = load()
  form.departureDate.value = '2026-12-28'; form.reasonId.value = 3; form.setContractEnd.value = false
  assert.equal(form.dirty.value, true)
  await form.submit()
  assert.equal(form.dirty.value, false)
})
