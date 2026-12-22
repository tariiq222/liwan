import type { FinanceSettings } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { paymentRemindersPatch, readReminderOffsets } from '../../paymentReminderOffsets'
import FinancePaymentRemindersCard from '../FinancePaymentRemindersCard.vue'

const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const baseSettings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: true },
  cheques_postdated: 'off',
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
  policy_source: { id: 1, name: 'الشركة الرئيسية' },
  policy_inherited: true,
  policy_read_only: true,
  effective_source_revision: 2,
  own_policy: null,
  pending_approval_count: 0,
  credit_limit_mode: 'warn',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 7500,
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  can_manage: true,
  revision: 2,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

async function renderCard(settings: FinanceSettings = baseSettings, canEdit = true) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string, params?: Record<string, unknown>) => (params?.days !== undefined ? `${key}:${params.days}` : key) }))

  const app = createSSRApp(FinancePaymentRemindersCard, { settings, canEdit, reloadSettings: async () => settings })
  app.component('SharedSettingsCard', defineComponent({
    props: ['canEdit', 'dirty', 'title'],
    setup: (p, { slots }) => () => h('div', { 'data-card': p.title, 'data-can-edit': String(p.canEdit), 'data-dirty': String(p.dirty) }, slots.default?.()),
  }))
    .component('UFormField', defineComponent({
      props: ['name', 'error'],
      setup: (p, { slots }) => () => h('div', { 'data-field': p.name, 'data-error': p.error }, slots.default?.()),
    }))
    .component('USwitch', defineComponent({
      props: ['modelValue', 'disabled'],
      setup: p => () => h('i', { 'data-switch': String(p.modelValue), 'data-disabled': String(p.disabled) }),
    }))
    .component('UInputNumber', defineComponent({
      props: ['modelValue', 'disabled'],
      setup: p => () => h('i', { 'data-offset': String(p.modelValue), 'data-disabled': String(p.disabled) }),
    }))
    .component('UButton', defineComponent({
      props: ['disabled'],
      setup: (p, { slots }) => () => h('b', { 'data-button': 'b', 'data-disabled': String(p.disabled) }, slots.default?.()),
    }))
    .component('UAlert', defineComponent({
      props: ['title'],
      setup: p => () => h('div', { 'data-alert': p.title }, p.title),
    }))
  return await renderToString(app)
}

describe('FinancePaymentRemindersCard', () => {
  it('renders the saved defaults: off, with the three offsets and their human labels', async () => {
    const html = await renderCard()
    expect(html).toContain('data-card="finance.settings.paymentReminders.title"')
    expect(html).toContain('data-can-edit="true"')
    expect(html).toContain('data-dirty="false"')
    expect(html).toContain('data-switch="false"')
    for (const offset of ['-3', '0', '7']) expect(html).toContain(`data-offset="${offset}"`)
    expect(html).toContain('finance.settings.paymentReminders.offset.before:3')
    expect(html).toContain('finance.settings.paymentReminders.offset.onDue:0')
    expect(html).toContain('finance.settings.paymentReminders.offset.after:7')
    expect(html).not.toContain('data-alert=')
  })

  it('is read-only without can_manage: notice shown and every control disabled', async () => {
    const html = await renderCard({ ...baseSettings, can_manage: false }, false)
    expect(html).toContain('data-can-edit="false"')
    expect(html).toContain('data-alert="finance.settings.paymentReminders.readOnly"')
    expect(html).not.toContain('data-disabled="false"')
  })

  it('disables add at six rows and remove at one row', async () => {
    const six = await renderCard({ ...baseSettings, payment_reminder_offsets: [-30, -7, -3, 0, 7, 90] })
    expect(six.match(/data-button="b" data-disabled="false"/g)).toHaveLength(6)
    const one = await renderCard({ ...baseSettings, payment_reminder_offsets: [0] })
    expect(one.match(/data-button="b" data-disabled="false"/g)).toHaveLength(1)
  })
})

describe('payment reminder offsets', () => {
  it('reads a draft as a sorted unique list', () => {
    expect(readReminderOffsets([7, -3, 0, 7])).toEqual([-3, 0, 7])
  })

  it('refuses an empty row, a fraction, an out-of-range day and a bad count with a field issue', () => {
    expect(readReminderOffsets([-3, null])).toBe('required')
    expect(readReminderOffsets([1.5])).toBe('invalid')
    expect(readReminderOffsets([-31])).toBe('range')
    expect(readReminderOffsets([91])).toBe('range')
    expect(readReminderOffsets([])).toBe('count')
    expect(readReminderOffsets([-30, -7, -3, 0, 7, 30, 90])).toBe('count')
  })

  it('builds one patch with both keys and the revisions, or none when nothing changed', () => {
    expect(paymentRemindersPatch(baseSettings, false, [-3, 0, 7])).toBeNull()
    expect(paymentRemindersPatch(baseSettings, true, [-3, 0, 7])).toEqual({
      payment_reminders_enabled: true,
      payment_reminder_offsets: [-3, 0, 7],
      revision: 2,
      effective_source_revision: 2,
    })
    expect(paymentRemindersPatch(baseSettings, false, [-3, 1])).toMatchObject({ payment_reminders_enabled: false, payment_reminder_offsets: [-3, 1] })
  })
})
