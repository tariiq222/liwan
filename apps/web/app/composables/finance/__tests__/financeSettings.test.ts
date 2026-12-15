import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { FinanceSettings, FinanceSettingsPreset } from '@liwan/contracts'
import { FinanceSettingsPresetListSchema, FinanceSettingsSchema } from '@liwan/contracts'
import { financePresetChanges, financePresetPatch, financeSectionsOf, financeSettingsKey, usePublishFinanceSections, useLoadFinanceSections } from '../useFinanceSettings'
import { useTenantSections } from '../../useTenantSections'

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
