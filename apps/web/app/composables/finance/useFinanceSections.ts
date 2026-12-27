import { FINANCE_MODULE_KEYS, FinanceSectionsSchema, type FinanceModules, type FinanceSections } from '@liwan/contracts'
import { hasFeature } from '../../modules/registry'
import { EXPECTED_COMPANY_HEADER } from '../useApi'
import { sectionsOwner, useTenantSectionsRecord } from '../useTenantSections'

/** The tenant's switches as the identity reads them: `finance.<module>` to on/off (see `useTenantSections`). */
export function financeSectionsOf(modules: FinanceModules): Record<string, boolean> {
  return Object.fromEntries(FINANCE_MODULE_KEYS.map(key => [`finance.${key}`, modules[key]]))
}

/** Hands the switches read for `owner` (see `sectionsOwner`) to the identity, so the navigation, the palette and the create buttons follow them at once. */
export function usePublishFinanceSections() {
  const { record } = useTenantSectionsRecord()
  return (owner: string, read: FinanceSections) => record(owner, financeSectionsOf(read.modules))
}

type SessionIdentity = { id: number; company: { id: number }; capabilities: readonly string[]; entitlements?: Record<string, boolean | number | null> }

/**
 * Reads the switches once per user and company, before the first page renders (the route middleware), so a direct link
 * to a switched-off section is judged on the server render too. Finance and payroll readers need these switches,
 * even when they cannot open Finance settings. The server enforces every switch itself: a read that fails leaves the
 * sections open, is logged once, and is not tried again until the user or the company changes.
 *
 * The route guard runs outside a component, where `useApi` (it needs the i18n instance of a component) cannot be
 * called, so this is a plain request that carries the visitor's session (`useRequestFetch`) and the company the
 * identity names. It is not retried: a guard that waits for a timeout twice would hold every navigation.
 */
export function useLoadFinanceSections() {
  const requestFetch = useRequestFetch()
  const publish = usePublishFinanceSections()
  const { isRecorded, record } = useTenantSectionsRecord()
  return async (me: SessionIdentity) => {
    if (!hasFeature(me, 'finance.enabled')) return
    const readsFinance = me.capabilities.some(capability => capability.startsWith('finance.'))
    const usesPayroll = me.capabilities.some(capability => capability.startsWith('hr.payroll.'))
      && hasFeature(me, 'hr.enabled') && hasFeature(me, 'hr.payroll')
    if (!readsFinance && !usesPayroll) return
    const owner = sectionsOwner(me.id, me.company.id)
    if (isRecorded(owner)) return
    try {
      const sections = await requestFetch('/api/v1/finance/sections', { retry: 0, headers: { [EXPECTED_COMPANY_HEADER]: String(me.company.id) } })
      publish(owner, FinanceSectionsSchema.parse(sections))
    } catch (error) {
      console.warn('[liwan] finance sections unavailable; sections stay open', error)
      record(owner, {})
    }
  }
}
