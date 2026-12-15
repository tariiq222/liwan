import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { FinanceSettings, FinanceSettingsPreset } from '@liwan/contracts'
import { FinanceSettingsPresetListSchema, FinanceSettingsSchema } from '@liwan/contracts'
import { financePresetChanges, financePresetPatch, financeSectionsOf, financeSettingsKey, useLoadFinanceSections } from '../useFinanceSettings'

const modules = { assets: true, budgets: false, analytic: false, multi_currency: false, recurring: false, cheques: false, approvals: false }
const settings: FinanceSettings = { modules, statement_locked_lines: 'refuse_file', can_manage: true, revision: 4 }
const services: FinanceSettingsPreset = { key: 'services', values: { modules: { assets: false, budgets: true } }, matches: false }

describe('finance settings', () => {
  it('reads the contract shapes the server sends', () => {
    expect(FinanceSettingsSchema.parse(settings).revision).toBe(4)
    expect(FinanceSettingsSchema.parse(settings).statement_locked_lines).toBe('refuse_file')
    expect(FinanceSettingsPresetListSchema.parse({ items: [services], total: 1 }).items[0]!.key).toBe('services')
  })

  it('publishes every switch to the identity as finance.<module>', () => {
    expect(financeSectionsOf(modules)).toEqual({
      'finance.assets': true, 'finance.budgets': false, 'finance.analytic': false, 'finance.multi_currency': false,
      'finance.recurring': false, 'finance.cheques': false, 'finance.approvals': false,
    })
  })

  it('applies a preset as its own values at the revision the screen holds', () => {
    expect(financePresetPatch(services, settings)).toEqual({ modules: { assets: false, budgets: true }, revision: 4 })
  })

  it('lists only the switches a preset would change', () => {
    expect(financePresetChanges(services, settings)).toEqual([
      { key: 'assets', from: true, to: false },
      { key: 'budgets', from: false, to: true },
    ])
    expect(financePresetChanges({ ...services, values: { modules: { assets: true } } }, settings)).toEqual([])
  })

  it('keeps the settings cache under the finance prefix the write invalidations reach', () => {
    expect(financeSettingsKey.slice(0, 1)).toEqual(['finance'])
  })
})

describe('useLoadFinanceSections', () => {
  const identity = (capabilities: string[], company = 3) => ({
    id: 9, company: { id: company }, capabilities, entitlements: { 'finance.enabled': true as boolean },
  })

  // The route guard has no component, so `useApi` (which needs the i18n instance of one) is deliberately not provided:
  // calling it here throws, as it did on the server render.
  function setup(api: ReturnType<typeof vi.fn>) {
    const sections = ref<Record<string, boolean>>({})
    const states = new Map<string, ReturnType<typeof ref>>()
    vi.stubGlobal('useRequestFetch', () => api)
    vi.stubGlobal('useTenantSections', () => sections)
    vi.stubGlobal('useState', (key: string, init: () => unknown) => {
      if (!states.has(key)) states.set(key, ref(init()))
      return states.get(key)
    })
    return { sections, load: useLoadFinanceSections() }
  }

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('reads the sections route, which any finance reader may use, and publishes the switches', async () => {
    const api = vi.fn().mockResolvedValue({ modules })
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read']))
    expect(api).toHaveBeenCalledTimes(1)
    expect(api.mock.calls[0]![0]).toBe('/api/v1/finance/sections')
    expect(api.mock.calls[0]![1]).toEqual({ headers: { 'X-Liwan-Expected-Company-Id': '3' } })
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

  it('does not request them again after a failed read, and leaves the sections open', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const api = vi.fn().mockRejectedValue(new Error('offline'))
    const { sections, load } = setup(api)
    await load(identity(['finance.invoices.read']))
    await load(identity(['finance.invoices.read']))
    expect(api).toHaveBeenCalledTimes(1)
    expect(sections.value).toEqual({})
  })

  it('asks nothing of a user without a finance capability or the finance entitlement', async () => {
    const api = vi.fn()
    const { load } = setup(api)
    await load(identity(['tasks.read']))
    await load({ ...identity(['finance.invoices.read']), entitlements: { 'finance.enabled': false } })
    await load(null)
    expect(api).not.toHaveBeenCalled()
  })
})
