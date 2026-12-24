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

function load(supportLocked: boolean) {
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
  const props = { categories: [category], canEdit: true, accounts: null, analyticAccounts: null, reloadCategories: async () => {} }
  return { state: component.setup(props, { expose: () => {}, emit: () => {} }), patch, create }
}

describe('expense categories for a locked support account', () => {
  it('never writes the receipt rule, while the rest of a category stays editable', async () => {
    expect(descriptor.template!.content).toContain(':disabled="locked || supportLocked || !category.active"')
    const { state, patch, create } = load(true)
    await state.saveReceipt(category, 'required')
    expect(patch).not.toHaveBeenCalled()
    await state.saveName(category, 'Trips')
    expect(patch).toHaveBeenCalledWith({ id: 1, body: { name: 'Trips', revision: 2 } })
    state.newName.value = 'Fuel'
    await state.addCategory()
    expect(create).toHaveBeenCalledWith({ name: 'Fuel' })
  })
  it('restores no archived category that needs no receipt, and still archives and restores the others', async () => {
    expect(descriptor.template!.content).toContain(':archive-disabled="restoreLocked(category)"')
    const exempt = { ...category, active: false, requires_receipt: false }
    const { state, patch } = load(true)
    expect(state.restoreLocked(exempt)).toBe(true)
    await state.setActive(exempt, true)
    expect(patch).not.toHaveBeenCalled()
    for (const other of [{ ...exempt, requires_receipt: true }, { ...exempt, requires_receipt: null }, { ...exempt, active: true }]) {
      expect(state.restoreLocked(other)).toBe(false)
      await state.setActive(other, !other.active)
    }
    expect(patch).toHaveBeenCalledTimes(3)
    const unlocked = load(false)
    expect(unlocked.state.restoreLocked(exempt)).toBe(false)
    await unlocked.state.setActive(exempt, true)
    expect(unlocked.patch).toHaveBeenCalledWith({ id: 1, body: { active: true, revision: 2 } })
  })
  it('writes the receipt rule for everyone else', async () => {
    const { state, patch } = load(false)
    await state.saveReceipt(category, 'required')
    expect(patch).toHaveBeenCalledWith({ id: 1, body: { requires_receipt: true, revision: 2 } })
  })
})
