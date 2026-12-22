import type { FinanceSettings, FinanceSettingsPatch } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ApiError } from '../../../../composables/useApi'
import FinanceCurrencyCard from '../FinanceCurrencyCard.vue'

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('@/components/finance/currency/currencyModel', () => import('../../currency/currencyModel'))
const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: true, recurring: false, cheques: false, approvals: false },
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
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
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
  effective_source_revision: 5,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 5,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

async function renderCard(options: { canEdit?: boolean; hydrated?: boolean; canReadCurrency?: boolean; reloadSettings?: () => Promise<FinanceSettings> } = {}) {
  const { canEdit = true, hydrated = true, canReadCurrency = true, reloadSettings = async () => settings } = options
  const controls = new Map<string, (value: string) => Promise<void>>()
  let renderedLinks: Array<{ value: string; to?: string }> = []
  let latestMessage = ''
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(hydrated))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: (key: string) => key === 'finance.currency.read' && canReadCurrency }))

  const app = createSSRApp(FinanceCurrencyCard, { settings: { ...settings, can_manage: canEdit }, canEdit, reloadSettings })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedSettingsList', defineComponent({
    props: ['message'],
    setup: (props, { slots }) => () => {
      latestMessage = String(props.message ?? '')
      return h('div', { 'data-message': latestMessage }, slots.default?.())
    },
  }))
  app.component('SharedSettingRow', pass)
  app.component('USelect', defineComponent({
    props: ['modelValue', 'disabled'],
    setup: (props, { attrs }) => {
      const id = String(attrs['data-testid'] ?? props.modelValue)
      controls.set(id, attrs['onUpdate:modelValue'] as (value: string) => Promise<void>)
      return () => h('button', { 'data-testid': id, disabled: props.disabled }, String(props.modelValue))
    },
  }))
  app.component('SharedSegmentedControl', defineComponent({
    props: ['items'],
    setup: props => () => {
      renderedLinks = (props.items ?? []) as Array<{ value: string; to?: string }>
      return h('nav', renderedLinks.map(item => h('a', { href: item.to }, item.value)))
    },
  }))
  return { html: await renderToString(app), controls, links: () => renderedLinks, message: () => latestMessage }
}

describe('FinanceCurrencyCard', () => {
  it.each([
    ['finance-fx-method-select', 'open_items', 'account_balances', { fx_revaluation_method: 'account_balances', revision: 5 }],
    ['finance-fx-reversal-select', 'next_day', 'none', { fx_reversal: 'none', revision: 5 }],
  ] satisfies Array<[string, string, string, FinanceSettingsPatch]>)('saves only the changed %s choice with revision', async (testId, current, next, patch) => {
    const { controls } = await renderCard()
    const select = controls.get(testId)!
    await select(current)
    expect(save).not.toHaveBeenCalled()
    await select(next)
    expect(save).toHaveBeenCalledExactlyOnceWith(patch)
  })

  it.each([[false, true], [true, false]])('disables both selects and skips writes (canEdit=%s, hydrated=%s)', async (canEdit, hydrated) => {
    const { html, controls } = await renderCard({ canEdit, hydrated })
    expect(html).toMatch(/<button\b[^>]*data-testid="finance-fx-method-select"[^>]*disabled/)
    expect(html).toMatch(/<button\b[^>]*data-testid="finance-fx-reversal-select"[^>]*disabled/)
    await controls.get('finance-fx-method-select')!('account_balances')
    await controls.get('finance-fx-reversal-select')!('none')
    expect(save).not.toHaveBeenCalled()
  })

  it('reloads settings when a save hits a 409 revision conflict', async () => {
    save.mockRejectedValue(new ApiError(409, 'conflict', 'stale revision'))
    const reloadSettings = vi.fn(async () => ({ ...settings, revision: 6 }))
    const { controls } = await renderCard({ reloadSettings })
    await controls.get('finance-fx-reversal-select')!('none')
    expect(reloadSettings).toHaveBeenCalledOnce()
  })

  it('shows rates and revaluation links only with finance.currency.read and keeps fiscal setup link', async () => {
    const withRead = await renderCard({ canReadCurrency: true })
    expect(withRead.links().map(item => item.value)).toEqual(['rates', 'runs', 'accounts'])
    const withoutRead = await renderCard({ canReadCurrency: false })
    expect(withoutRead.links().map(item => item.value)).toEqual(['accounts'])
  })
})
