import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { HR_CUSTODY_MODES, HR_EXPENSE_CLAIM_APPROVALS, HR_EXPENSE_RECEIPT_POLICIES, HrExpenseSettingsSchema, type HrExpenseSettingsPatch } from '@liwan/contracts'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { parseMoneyInput } from '../../../utils/moneyInput'

const filename = resolve(import.meta.dirname, '../expenses/ExpenseSettingsForm.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const code = ts.transpileModule(compileScript(descriptor, { id: 'expense-settings' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return'), {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
}).outputText
const initial = HrExpenseSettingsSchema.parse(JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../../../packages/contracts/fixtures/hr/expense-settings.json'), 'utf8')))

function load() {
  const save = vi.fn(async (patch: HrExpenseSettingsPatch) => ({ ...initial, ...patch, revision: initial.revision + 1 }))
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    HR_CUSTODY_MODES, HR_EXPENSE_CLAIM_APPROVALS, HR_EXPENSE_RECEIPT_POLICIES, parseMoneyInput, useSettingsForm,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
    usePatchHrExpenseSettings: () => ({ mutateAsync: save }),
  }
  vi.stubGlobal('useI18n', bindings.useI18n)
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const props = Vue.reactive({ settings: { ...initial }, canEdit: true, processes: null, reloadSettings: async () => initial })
  return { save, form: component.setup(props, { expose: () => {}, emit: vi.fn() }) }
}

afterEach(() => vi.unstubAllGlobals())

describe('expense settings conditional amounts', () => {
  it.each([
    ['claim_threshold', 'claim_approval', 'off'],
    ['receipt_threshold', 'receipt_required', 'always'],
    ['custody_limit_per_employee', 'custody', 'off'],
  ])('saves when invalid %s is hidden, preserving its saved value', async (field, mode, value) => {
    const { form, save } = load()
    form.draft.value[field] = 'bad amount'
    form.draft.value[mode] = value
    await form.submit()
    expect(save).toHaveBeenCalledTimes(1)
    expect(save.mock.calls[0]![0]).toMatchObject({ [mode]: value, [field]: initial[field as keyof typeof initial], revision: initial.revision })
    expect(form.state.value.dirty).toBe(false)
  })

  it('keeps a visible invalid threshold as a draft with an inline error', async () => {
    const { form, save } = load()
    form.draft.value.claim_approval = 'manager'
    form.draft.value.claim_threshold = 'bad amount'
    await form.submit()
    expect(save).not.toHaveBeenCalled()
    expect(form.amountError(form.draft.value.claim_threshold)).toBe('hrExpenses.settings.amountInvalid')
    expect(form.state.value.dirty).toBe(true)
  })
})
