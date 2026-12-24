import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'

const filename = resolve(import.meta.dirname, '../expenses/ExpenseCategoriesCard.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const code = ts.transpileModule(
  compileScript(descriptor, { id: 'expense-categories' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return'),
  { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } },
).outputText

const category = { id: 1, name: 'Travel', active: true, sequence: 1, revision: 2, requires_receipt: null, finance: null }

function load(supportLocked: boolean, categories: object[] = [category]) {
  const patch = vi.fn(async (_body: unknown) => ({}))
  const create = vi.fn(async (_body: unknown) => ({}))
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed,
    ApiError: class extends Error {}, saveErrorMessage: String, NO_RECORD: 'none', withCurrent: (items: unknown[]) => items,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useApprovalSettingsLock: () => ({ locked: Vue.ref(supportLocked), reason: Vue.ref(undefined) }),
    useCreateHrExpenseCategory: () => ({ mutateAsync: create, isPending: Vue.ref(false) }),
    usePatchHrExpenseCategory: () => ({ mutateAsync: patch, isPending: Vue.ref(false) }),
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const props = { categories, canEdit: true, accounts: null, analyticAccounts: null, reloadCategories: async () => {} }
  return { state: component.setup(props, { expose: () => {}, emit: () => {} }), patch, create }
}

const withRule = { ...category, id: 2, active: false, requires_receipt: false }

async function writeList(state: ReturnType<typeof load>['state']) {
  await state.saveName(category, 'Trips')
  await state.setActive(category, false)
  await state.setActive({ ...category, active: false }, true)
  state.newName.value = 'Fuel'
  await state.addCategory()
}

describe('expense categories for a locked support account', () => {
  it('never writes the receipt rule', async () => {
    expect(descriptor.template!.content).toContain(':disabled="locked || supportLocked || !category.active"')
    const { state, patch } = load(true)
    await state.saveReceipt(category, 'required')
    expect(patch).not.toHaveBeenCalled()
  })
  it('adds, renames, archives and restores while no category has its own receipt rule', async () => {
    const { state, patch, create } = load(true)
    expect(state.listLocked.value).toBe(false)
    await writeList(state)
    expect(patch.mock.calls.map(([call]) => call)).toEqual([
      { id: 1, body: { name: 'Trips', revision: 2 } },
      { id: 1, body: { active: false, revision: 2 } },
      { id: 1, body: { active: true, revision: 2 } },
    ])
    expect(create).toHaveBeenCalledWith({ name: 'Fuel' })
  })
  it('locks the list when only an archived category has a rule, and keeps the accounts open', async () => {
    expect(descriptor.template!.content).toContain(':can-edit="canEdit && !listLocked"')
    expect(descriptor.template!.content).toContain('<template v-if="!listLocked" #add>')
    const { state, patch, create } = load(true, [category, withRule])
    expect(state.listLocked.value).toBe(true)
    await writeList(state)
    expect(patch).not.toHaveBeenCalled()
    expect(create).not.toHaveBeenCalled()
    await state.saveAccount(category, '7')
    await state.saveAnalytic(category, '8')
    expect(patch).toHaveBeenCalledTimes(2)
  })
  it('does not lock a user who may change approval settings', async () => {
    const { state, patch, create } = load(false, [category, withRule])
    expect(state.listLocked.value).toBe(false)
    await writeList(state)
    await state.saveReceipt(category, 'required')
    expect(patch).toHaveBeenLastCalledWith({ id: 1, body: { requires_receipt: true, revision: 2 } })
    expect(patch).toHaveBeenCalledTimes(4)
    expect(create).toHaveBeenCalledWith({ name: 'Fuel' })
  })
})
