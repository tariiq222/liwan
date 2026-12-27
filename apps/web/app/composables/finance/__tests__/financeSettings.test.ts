import { createSSRApp, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { FinanceSettings, FinanceSettingsPreset } from '@liwan/contracts'
import { FinanceSettingsPatchSchema, FinanceSettingsPresetListSchema, FinanceSettingsSchema } from '@liwan/contracts'
import { financePresetChanges, financePresetPatch, financeSettingsKey, useSaveFinanceSettings } from '../useFinanceSettings'
import { financeSectionsOf, usePublishFinanceSections, useLoadFinanceSections } from '../useFinanceSections'
import { financeClosingKeys } from '../useFinanceClosing'
import { financeEntryKeys } from '../useFinanceEntries'
import { financeFxKeys } from '../useFinanceFxRevaluations'
import { financeInvoiceKeys } from '../useFinanceInvoices'
import { financeRecurringKeys } from '../useFinanceRecurring'
import { financeRecordKeys } from '../useFinanceRecords'
import { financePartnerCreditLimitKeys } from '../useFinancePartnerCreditLimit'
import { useTenantSections } from '../../useTenantSections'

const modules = { assets: true, budgets: false, analytic: false, multi_currency: false, recurring: false, cheques: false, approvals: false }
const defaultRow = { segregation: 'off' as const, approval: 'off' as const, threshold: 0, process_id: null }
const settings: FinanceSettings = {
  modules,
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
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  can_manage: true,
  revision: 4,
}
const trading: FinanceSettingsPreset = {
  key: 'trading',
  values: {
    modules: { cheques: true, multi_currency: true },
    cheques_postdated: 'on',
    credit_limit_mode: 'block',
    policy: { vendor_bill: { segregation: 'creator_cannot_post' } },
  },
  matches: false,
}

describe('finance settings', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('reads the contract shapes the server sends', () => {
    expect(FinanceSettingsSchema.parse(settings)).toEqual(settings)
    expect(FinanceSettingsPresetListSchema.parse({ items: [trading], total: 1 }).items[0]!.key).toBe('trading')
  })

  it('writes and lists the open-cheque counting of a preset only when it differs from the saved one', () => {
    const ignoring = { ...trading, values: { credit_open_cheques: 'ignore' as const } }
    expect(financePresetPatch(ignoring, settings)).toMatchObject({ credit_open_cheques: 'ignore', revision: 4 })
    expect(financePresetChanges(ignoring, settings)).toEqual([
      { kind: 'credit_open_cheques', key: 'credit_open_cheques', from: 'count', to: 'ignore' },
    ])
    expect(financePresetChanges(ignoring, { ...settings, credit_open_cheques: 'ignore' })).toEqual([])
  })

  it('publishes every switch to the identity as finance.<module>', () => {
    expect(financeSectionsOf(modules)).toEqual({
      'finance.assets': true, 'finance.budgets': false, 'finance.analytic': false, 'finance.multi_currency': false,
      'finance.recurring': false, 'finance.cheques': false, 'finance.approvals': false,
    })
  })

  it('applies a preset as its own values including post-dated cheques and vendor bill segregation at the revision the screen holds', () => {
    expect(financePresetPatch(trading, settings)).toEqual({
      modules: { cheques: true, multi_currency: true },
      cheques_postdated: 'on',
      credit_limit_mode: 'block',
      policy: { vendor_bill: { segregation: 'creator_cannot_post' } },
      revision: 4,
      effective_source_revision: 4,
    })
    const inherited = { ...settings, policy_inherited: true, policy_read_only: true }
    expect(financePresetPatch(trading, inherited)).toEqual({
      modules: { cheques: true, multi_currency: true },
      cheques_postdated: 'on',
      credit_limit_mode: 'block',
      revision: 4,
      effective_source_revision: 4,
    })
  })

  it('lists only the switches, post-dated cheques and segregation a preset would change', () => {
    expect(financePresetChanges(trading, settings)).toEqual([
      { kind: 'module', key: 'multi_currency', from: false, to: true },
      { kind: 'module', key: 'cheques', from: false, to: true },
      { kind: 'cheques_postdated', key: 'cheques_postdated', from: 'off', to: 'on' },
      { kind: 'credit_limit_mode', key: 'credit_limit_mode', from: 'off', to: 'block' },
      { kind: 'vendor_bill_segregation', key: 'vendor_bill_segregation', from: 'off', to: 'creator_cannot_post' },
    ])
    expect(financePresetChanges({ ...trading, values: { modules: { cheques: false } } }, settings)).toEqual([])
    // A mode already held is not listed again; contracting warns where trading blocks.
    expect(financePresetChanges({ ...trading, values: { credit_limit_mode: 'block' } }, { ...settings, credit_limit_mode: 'block' })).toEqual([])
    expect(financePresetChanges({ ...trading, values: { credit_limit_mode: 'warn' } }, { ...settings, credit_limit_mode: 'off' })).toEqual([
      { kind: 'credit_limit_mode', key: 'credit_limit_mode', from: 'off', to: 'warn' },
    ])
  })

  it('turns post-dated cheques off with the services preset when they are still open in the preview', () => {
    const services: FinanceSettingsPreset = {
      key: 'services',
      values: { modules: { cheques: false, multi_currency: true }, cheques_postdated: 'off' },
      matches: false,
    }
    const on = { ...settings, modules: { ...modules, cheques: true, multi_currency: true }, cheques_postdated: 'on' as const }
    expect(financePresetChanges(services, on)).toEqual([
      { kind: 'module', key: 'cheques', from: true, to: false },
      { kind: 'cheques_postdated', key: 'cheques_postdated', from: 'on', to: 'off' },
    ])
    expect(financePresetPatch(services, on)).toEqual({
      modules: { cheques: false, multi_currency: true },
      cheques_postdated: 'off',
      revision: 4,
      effective_source_revision: 4,
    })
  })

  it('keeps the settings cache under the finance prefix the write invalidations reach', () => {
    expect(financeSettingsKey.slice(0, 1)).toEqual(['finance'])
  })

  it.each([{ locked_depreciation: 'refuse' }, { locked_bill_date: 'refuse' }, { recurring_on_lock: 'next_open_day' }] as const)('accepts a revisioned patch of a single policy: %j', (change) => {
    const patch = { ...change, revision: settings.revision }
    expect(FinanceSettingsPatchSchema.parse(patch)).toEqual(patch)
  })

  it.each([
    { change: { locked_depreciation: 'refuse' }, closingInvalidated: true, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { locked_bill_date: 'refuse' }, closingInvalidated: false, invoiceInvalidated: true, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { recurring_on_lock: 'next_open_day' }, closingInvalidated: false, invoiceInvalidated: true, entryInvalidated: true, templatesInvalidated: true, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { modules: { recurring: true } }, closingInvalidated: false, invoiceInvalidated: true, entryInvalidated: true, templatesInvalidated: true, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { statement_locked_lines: 'import_open_lines' }, closingInvalidated: false, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { cheques_postdated: 'on' }, closingInvalidated: false, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: true, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { modules: { cheques: false } }, closingInvalidated: false, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: true, journalsInvalidated: true, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { modules: { approvals: true } }, closingInvalidated: false, invoiceInvalidated: true, entryInvalidated: true, templatesInvalidated: false, chequesInvalidated: true, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { payment_posting_mode: 'draft_then_post' }, closingInvalidated: false, invoiceInvalidated: true, entryInvalidated: true, templatesInvalidated: false, chequesInvalidated: true, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
    { change: { fx_revaluation_method: 'account_balances' }, closingInvalidated: false, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: true, creditLimitInvalidated: false },
    { change: { fx_reversal: 'none' }, closingInvalidated: false, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: true, creditLimitInvalidated: false },
    { change: { credit_limit_mode: 'block', account_default_credit_limit: 5000 }, closingInvalidated: false, invoiceInvalidated: false, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: true },
    { change: { vendor_withholding: 'enforce' }, closingInvalidated: false, invoiceInvalidated: true, entryInvalidated: false, templatesInvalidated: false, chequesInvalidated: false, journalsInvalidated: false, fxInvalidated: false, creditLimitInvalidated: false },
  ] as const)('caches $change and invalidates only the affected finance data', async ({ change, closingInvalidated, invoiceInvalidated, entryInvalidated, templatesInvalidated, chequesInvalidated, journalsInvalidated, fxInvalidated, creditLimitInvalidated }) => {
    const patch = { ...change, revision: settings.revision }
    const saved = { ...settings, ...patch, modules: { ...settings.modules, ...('modules' in change ? change.modules : {}) }, revision: 5 }
    const api = vi.fn().mockResolvedValue(saved)
    const me = ref({ id: 7, company: { id: 3 } })
    vi.stubGlobal('useApi', () => ({ $api: api }))
    vi.stubGlobal('useMe', () => ({ me }))
    vi.stubGlobal('useNuxtApp', () => ({ $financeIdentityGeneration: ref(0) }))
    vi.stubGlobal('useState', (_key: string, init: () => unknown) => ref(init()))
    const client = new QueryClient()
    const previewKey = financeClosingKeys.preview(2026)
    client.setQueryData(previewKey, { blockers: [] })
    const invoiceKey = financeInvoiceKeys.record(7)
    client.setQueryData(invoiceKey, { allowed_actions: ['post'] })
    const entryKey = financeEntryKeys.record(9)
    client.setQueryData(entryKey, { allowed_actions: ['post'] })
    const templateKey = financeRecurringKeys.list({ limit: 25, offset: 0 })
    client.setQueryData(templateKey, { items: [], total: 0 })
    const chequesKey = ['finance', 'cheques', 'summary', {}] as const
    client.setQueryData(chequesKey, { statuses: {}, postdated_open_count: 0, maturing_soon_count: 0, setup: {} })
    const journalsPickerKey = ['finance', 'journals', 'payment'] as const
    client.setQueryData(journalsPickerKey, [])
    const journalsRecordKey = financeRecordKeys.item('journals', 8)
    client.setQueryData(journalsRecordKey, { id: 8 })
    const fxKey = financeFxKeys.preview('2026-01-31', { limit: 25, offset: 0 })
    client.setQueryData(fxKey, { blockers: [] })
    const partnerLimitKey = financePartnerCreditLimitKeys.detail(13, { userId: 7, companyId: 3, epoch: 0 })
    client.setQueryData(partnerLimitKey, { partner_id: 13, can_manage: true })
    const app = createSSRApp({
      async setup() {
        await useSaveFinanceSettings().mutateAsync(patch)
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })
    try {
      await renderToString(app)
      expect(api).toHaveBeenCalledExactlyOnceWith('/api/v1/finance/settings', { method: 'PATCH', body: patch, schema: FinanceSettingsSchema })
      expect(client.getQueryData([...financeSettingsKey, 'scope', '7:3:0'])).toEqual(saved)
      expect(client.getQueryState(previewKey)?.isInvalidated).toBe(closingInvalidated)
      expect(client.getQueryState(invoiceKey)?.isInvalidated).toBe(invoiceInvalidated)
      expect(client.getQueryState(entryKey)?.isInvalidated).toBe(entryInvalidated)
      expect(client.getQueryState(templateKey)?.isInvalidated).toBe(templatesInvalidated)
      expect(client.getQueryState(chequesKey)?.isInvalidated).toBe(chequesInvalidated)
      expect(client.getQueryState(journalsPickerKey)?.isInvalidated).toBe(journalsInvalidated)
      expect(client.getQueryState(journalsRecordKey)?.isInvalidated).toBe(journalsInvalidated)
      expect(client.getQueryState(fxKey)?.isInvalidated).toBe(fxInvalidated)
      expect(client.getQueryState(partnerLimitKey)?.isInvalidated).toBe(creditLimitInvalidated)
    } finally {
      client.clear()
    }
  })
})

describe('useLoadFinanceSections', () => {
  type SessionIdentity = Parameters<ReturnType<typeof useLoadFinanceSections>>[0]
  const identity = (capabilities: string[], company = 3, id = 9): SessionIdentity => ({
    id, company: { id: company }, capabilities, entitlements: { 'finance.enabled': true },
  })
  const financeKeys = (visible: Record<string, boolean>) => Object.keys(visible).filter(key => key.startsWith('finance.'))

  // The route guard has no component, so `useApi` (which is no auto-import under vitest, and needs the i18n instance of
  // a component in the app) is not provided: a guard that called it would fail here with "useApi is not defined".
  // `useMe` shows the identity the guard judged, so the switches an identity sees are read for it, as `useMe` does.
  function setup(api: ReturnType<typeof vi.fn>) {
    const states = new Map<string, ReturnType<typeof ref>>()
    const me = ref<ReturnType<typeof identity> | null>(null)
    vi.stubGlobal('useRequestFetch', () => api)
    vi.stubGlobal('useNuxtData', () => ({ data: me }))
    vi.stubGlobal('useState', (key: string, init: () => unknown) => {
      if (!states.has(key)) states.set(key, ref(init()))
      return states.get(key)
    })
    const sections = useTenantSections()
    const load = useLoadFinanceSections()
    return {
      sections,
      load: (next: ReturnType<typeof identity>) => { me.value = next; return load(next) },
    }
  }

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('reads the sections route, which any finance reader may use, once and without retrying, and publishes the switches', async () => {
    const api = vi.fn().mockResolvedValue({ modules })
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read']))
    expect(api).toHaveBeenCalledTimes(1)
    expect(api.mock.calls[0]![0]).toBe('/api/v1/finance/sections')
    expect(api.mock.calls[0]![1]).toEqual({ retry: 0, headers: { 'X-Liwan-Expected-Company-Id': '3' } })
    expect(sections.value['finance.budgets']).toBe(false)
    expect(sections.value['finance.assets']).toBe(true)
  })

  it('reads once per user and company, and again when the company changes', async () => {
    const api = vi.fn().mockResolvedValue({ modules })
    const { load } = setup(api)
    await load(identity(['finance.invoices.read']))
    await load(identity(['finance.invoices.read']))
    expect(api).toHaveBeenCalledTimes(1)
    await load(identity(['finance.invoices.read'], 4))
    expect(api).toHaveBeenCalledTimes(2)
  })

  it('reads the switch once for an HR payroll reader with no finance capability', async () => {
    const api = vi.fn().mockResolvedValue({ modules })
    const { sections, load } = setup(api)
    const payroll = {
      ...identity(['hr.payroll.read', 'hr.payroll.finance.manage']),
      entitlements: { 'finance.enabled': true, 'hr.enabled': true, 'hr.payroll': true },
    }
    await load(payroll)
    await load(payroll)
    expect(api).toHaveBeenCalledTimes(1)
    expect(sections.value['finance.analytic']).toBe(false)
  })

  it('does not show the switches of the previous company when the next read fails', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const api = vi.fn().mockResolvedValueOnce({ modules }).mockRejectedValueOnce(new Error('502'))
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read'], 3))
    expect(sections.value['finance.budgets']).toBe(false)
    await load(identity(['finance.invoices.read'], 4))
    expect(financeKeys(sections.value)).toEqual([])
  })

  it('does not show the switches of the previous user to one without finance', async () => {
    const api = vi.fn().mockResolvedValue({ modules })
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read']))
    expect(financeKeys(sections.value)).not.toEqual([])
    await load(identity(['tasks.read'], 3, 10))
    expect(financeKeys(sections.value)).toEqual([])
    expect(api).toHaveBeenCalledTimes(1)
  })

  it('leaves the sections open when the body is not the contract', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const api = vi.fn().mockResolvedValue({ modules: { assets: 'yes' } })
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read']))
    expect(financeKeys(sections.value)).toEqual([])
  })

  it('warns once about a failed read, and does not request again for the same user and company', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const api = vi.fn().mockRejectedValue(new Error('offline'))
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read']))
    await load(identity(['finance.invoices.read']))
    expect(api).toHaveBeenCalledTimes(1)
    expect(warn).toHaveBeenCalledTimes(1)
    expect(sections.value).toEqual({})
  })

  it('asks nothing when the user cannot open Finance or its payroll surfaces', async () => {
    const api = vi.fn()
    const { load } = setup(api)
    await load(identity(['tasks.read']))
    await load({ ...identity(['finance.invoices.read']), entitlements: { 'finance.enabled': false } })
    await load({ ...identity(['hr.payroll.read']), entitlements: { 'finance.enabled': true, 'hr.enabled': false, 'hr.payroll': true } })
    await load({ ...identity(['hr.payroll.read']), entitlements: { 'finance.enabled': true, 'hr.enabled': true, 'hr.payroll': false } })
    expect(api).not.toHaveBeenCalled()
  })

  it('shows a published switch only to the identity it was read for', async () => {
    const { sections, load } = setup(vi.fn())
    const publish = usePublishFinanceSections()
    await load(identity(['tasks.read']))
    publish('9:4', { modules })
    expect(financeKeys(sections.value)).toEqual([])
    publish('9:3', { modules })
    expect(sections.value['finance.budgets']).toBe(false)
  })
})
