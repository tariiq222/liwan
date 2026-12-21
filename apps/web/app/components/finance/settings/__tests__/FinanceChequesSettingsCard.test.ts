import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ApiError } from '../../../../composables/useApi'
import FinanceChequesSettingsCard from '../FinanceChequesSettingsCard.vue'

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: true, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  credit_limit_mode: 'off',
  credit_open_cheques: 'count', vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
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
  can_manage: true,
  revision: 4,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

interface SwitchControl { disabled: boolean; update: ((value: boolean) => Promise<void>) | undefined }

async function renderCard(overrides: Partial<FinanceSettings> = {}, { canEdit = true, hydrated = true } = {}) {
  const controls: SwitchControl[] = []
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(hydrated))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const current = { ...settings, ...overrides }
  const reload = vi.fn(async () => current)
  const app = createSSRApp(FinanceChequesSettingsCard, { settings: current, canEdit, reloadSettings: reload })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedSettingsList', defineComponent({ props: ['message'], setup: (props, { slots }) => () => h('div', { 'data-message': props.message ?? '' }, slots.default?.()) }))
    .component('SharedSettingRow', pass)
    .component('UFormField', defineComponent({ props: ['error'], setup: (props, { slots }) => () => h('div', { 'data-error': props.error ?? '' }, slots.default?.()) }))
    .component('USwitch', defineComponent({
      props: ['modelValue', 'disabled', 'loading', 'ariaLabel'],
      setup: (props, { attrs }) => {
        const control = { get disabled() { return !!props.disabled }, update: attrs['onUpdate:modelValue'] as ((value: boolean) => Promise<void>) | undefined }
        controls.push(control)
        return () => h('button', { type: 'button', disabled: !!props.disabled, 'data-on': String(!!props.modelValue) }, String(!!props.modelValue))
      },
    }))
  return { html: await renderToString(app), control: controls[0]!, reload }
}

it('saves the post-dated switch on with the revision the page holds', async () => {
  const { control } = await renderCard()
  await control.update!(true)
  expect(save).toHaveBeenCalledExactlyOnceWith({ cheques_postdated: 'on', revision: 4 })
})

it('saves the switch off from an open post-dated setting', async () => {
  const { control } = await renderCard({ cheques_postdated: 'on' })
  await control.update!(false)
  expect(save).toHaveBeenCalledExactlyOnceWith({ cheques_postdated: 'off', revision: 4 })
})

it.each([[false, true], [true, false]])('keeps the switch disabled while the cheques section is off (canEdit=%s, hydrated=%s)', async (canEdit, hydrated) => {
  const { control, html } = await renderCard({ modules: { ...settings.modules, cheques: false } }, { canEdit, hydrated })
  expect(html).toMatch(/<button\b[^>]*\sdisabled(?:\s[^>]*)?>/)
  await control.update?.(true)
  expect(save).not.toHaveBeenCalled()
})

it('reloads the settings when the save loses a revision race (409)', async () => {
  save.mockRejectedValueOnce(new ApiError(409, 'conflict', 'stale revision'))
  const { control, reload } = await renderCard()
  await control.update!(true)
  expect(save).toHaveBeenCalledTimes(1)
  expect(reload).toHaveBeenCalledTimes(1)
})

it('keeps the switch on and does not reload when the server refuses open post-dated cheques (422)', async () => {
  save.mockRejectedValueOnce(new ApiError(422, 'postdated_cheques_open', 'open post-dated cheques', 'cheques_postdated'))
  const { control, reload } = await renderCard({ cheques_postdated: 'on' })
  await control.update!(false)
  expect(save).toHaveBeenCalledExactlyOnceWith({ cheques_postdated: 'off', revision: 4 })
  expect(reload).not.toHaveBeenCalled()
})
