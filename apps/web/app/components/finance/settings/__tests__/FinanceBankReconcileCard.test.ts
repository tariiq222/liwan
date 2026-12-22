import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceBankReconcileCard from '../FinanceBankReconcileCard.vue'
import { ApiError } from '../../../../composables/useApi'

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { ...defaultRow, invoice_date_on_post: 'keep' },
    vendor_bill: { ...defaultRow },
    payment: { ...defaultRow },
    entry: { ...defaultRow },
  },
  branch_policy: 'own',
  policy_source: { id: 1, name: 'شركة المثال' },
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 4,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'off',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 4,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

function stubs(hydrated: boolean, capabilities: string[]) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(hydrated))
  vi.stubGlobal('useAccess', () => ({ can: (capability: string) => capabilities.includes(capability) }))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  const controls = new Map<unknown, (value: string) => Promise<void>>()
  const select = defineComponent({
    props: ['modelValue', 'disabled'],
    setup: (props, { attrs }) => {
      controls.set(props.modelValue, attrs['onUpdate:modelValue'] as (value: string) => Promise<void>)
      return () => h('button', { disabled: props.disabled }, String(props.modelValue))
    },
  })
  const components = { SharedSettingsList: pass, SharedSettingRow: pass, SharedSegmentedControl: defineComponent({ props: ['items'], setup: props => () => h('nav', props.items.map((item: { label: string }) => h('a', item.label))) }), USelect: select }
  return { controls, components }
}

async function renderCard(value: FinanceSettings['auto_match_scope'], canEdit: boolean, hydrated = true, capabilities: string[] = ['finance.bank.read']) {
  const { controls, components } = stubs(hydrated, capabilities)
  const app = createSSRApp(FinanceBankReconcileCard, { settings: { ...settings, auto_match_scope: value, can_manage: canEdit }, canEdit, reloadSettings: async () => settings })
  for (const [name, component] of Object.entries(components)) app.component(name, component)
  return { html: await renderToString(app), controls }
}

it('turns review on with one save at the revision the page holds', async () => {
  const { controls } = await renderCard('certain_only', true)
  const select = controls.get('certain_only')!
  await select('certain_only')
  await select('rules_with_review')
  expect(save).toHaveBeenCalledExactlyOnceWith({ auto_match_scope: 'rules_with_review', revision: 4 })
})

it('is disabled and writes nothing for a viewer or before hydration', async () => {
  for (const [canEdit, hydrated] of [[false, true], [true, false]] as const) {
    const { html, controls } = await renderCard('certain_only', canEdit, hydrated)
    expect(html).toMatch(/<button\b[^>]*\sdisabled(?:\s[^>]*)?>certain_only<\/button>/)
    await controls.get('certain_only')!('rules_with_review')
  }
  expect(save).not.toHaveBeenCalled()
})

it('offers the rules only to a caller who may read them', async () => {
  expect((await renderCard('certain_only', true, true, ['finance.bank.read'])).html).toContain('finance.sections.autoMatchScope.links.rules')
  expect((await renderCard('certain_only', true, true, [])).html).not.toContain('finance.sections.autoMatchScope.links.rules')
})

it('does not write when going back to certain matches only: the inline question comes first', async () => {
  const { controls } = await renderCard('rules_with_review', true)
  await controls.get('rules_with_review')!('certain_only')
  expect(save).not.toHaveBeenCalled()
})

it('reloads the settings when the revision was stale', async () => {
  save.mockRejectedValueOnce(new ApiError(409, 'conflict', 'stale'))
  const reload = vi.fn(async () => settings)
  const { controls, components } = stubs(true, [])
  const app = createSSRApp(FinanceBankReconcileCard, { settings, canEdit: true, reloadSettings: reload })
  for (const [name, component] of Object.entries(components)) app.component(name, component)
  await renderToString(app)
  await controls.get('certain_only')!('rules_with_review')
  expect(reload).toHaveBeenCalledOnce()
})
