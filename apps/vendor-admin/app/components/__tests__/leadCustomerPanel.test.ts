import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { newAgreementPath } from '../../utils/vendorAgreements'
import { isLeadConflict, leadErrorKey } from '../../utils/vendorLeads'
import { loadSfc } from './sfc'

const useI18n = () => ({ t: (key: string) => key })
const lead = (over: Record<string, unknown> = {}) => ({
  id: '00000000-0000-4000-8000-000000000001', name: 'Salem', company: 'Prospect Co', email: 'salem@prospect.example', revision: 4, customer: null, ...over,
})

function panel(can: (capability: string) => boolean = () => true) {
  const linkCustomer = vi.fn(), listClients = vi.fn().mockResolvedValue({ items: [], total: 0 }), execute = vi.fn()
  const sfc = loadSfc('components/vendor/LeadCustomerPanel.vue', {
    useI18n, useHydrated: () => Vue.ref(true), useVendorContext: () => ({ can, sharedOnboardingEnabled: Vue.ref(true) }), newAgreementPath, isLeadConflict, leadErrorKey,
    useVendorLeads: () => ({ linkCustomer }), useVendorSubscriptions: () => ({ listClients }),
    refDebounced: (source: Vue.Ref<string>) => source, useAsyncData: () => ({ data: Vue.ref(null), execute }),
  })
  return { sfc, linkCustomer, listClients, execute }
}

describe('lead customer panel', () => {
  it('shows the customer of a lead that has one, with a link to it and to all its requests, and no form', async () => {
    const { sfc } = panel()
    const html = await sfc.html({ lead: lead({ customer: { id: 'c-1', name: 'Tenant Co' } }) })
    expect(html).toContain('Tenant Co')
    expect(html).toContain('/customers/c-1')
    expect(html).toContain('vendor.leads.customer.allRequests')
    expect(html).not.toContain('<form')
  })
  it('opens a deal from the request: on its customer once there is one, else with a new customer, and only for a seller', async () => {
    const tied = lead({ customer: { id: 'c-1', name: 'Tenant Co' } })
    expect(await panel().sfc.html({ lead: tied })).toContain('/customers/c-1/agreements/new')
    expect(await panel().sfc.html({ lead: lead() })).toContain('/customers/new')
    const reader = panel(capability => capability !== 'vendor.subscriptions.manage')
    expect(await reader.sfc.html({ lead: tied })).not.toContain('agreements/new'); expect(await reader.sfc.html({ lead: lead() })).not.toContain('/customers/new')
  })
  it('says who can tie a customer instead of a dead form when the viewer lacks the tenants grant', async () => {
    const { sfc } = panel(capability => capability !== 'vendor.tenants.manage')
    const html = await sfc.html({ lead: lead() })
    expect(html).toContain('vendor.leads.customer.none')
    expect(html).not.toContain('<form')
  })
  it('starts a new customer from the lead and sends the revision it read', async () => {
    const { sfc, linkCustomer } = panel()
    const linked = lead({ revision: 5, customer: { id: 'c-9', name: 'Prospect Co' } })
    linkCustomer.mockResolvedValueOnce(linked)
    const emit = vi.fn()
    const setup = sfc.setup({ lead: lead() }, emit)
    expect(setup.form).toMatchObject({ name: 'Prospect Co', admin_name: 'Salem', admin_login: 'salem@prospect.example' })
    setup.form.admin_name = '  '
    await setup.submit()
    expect(linkCustomer).toHaveBeenCalledWith('00000000-0000-4000-8000-000000000001', { revision: 4, customer: { name: 'Prospect Co', admin_login: 'salem@prospect.example' } })
    expect(emit).toHaveBeenCalledWith('linked', linked)
  })
  it('ties an existing customer only once one is chosen', async () => {
    const { sfc, linkCustomer } = panel()
    linkCustomer.mockResolvedValueOnce(lead())
    const setup = sfc.setup({ lead: lead() })
    setup.mode.value = 'existing'
    await setup.submit()
    expect(linkCustomer).not.toHaveBeenCalled()
    setup.existingId.value = 'c-7'
    await setup.submit()
    expect(linkCustomer).toHaveBeenCalledWith('00000000-0000-4000-8000-000000000001', { revision: 4, customer_id: 'c-7' })
  })
  it('refuses an empty company name without a call', async () => {
    const { sfc, linkCustomer } = panel()
    const setup = sfc.setup({ lead: lead() })
    setup.form.name = '   '
    await setup.submit()
    expect(linkCustomer).not.toHaveBeenCalled()
  })
  it('names a lead tied meanwhile, and on a stale revision asks the page to read the lead again', async () => {
    const { sfc, linkCustomer } = panel()
    const emit = vi.fn()
    const setup = sfc.setup({ lead: lead() }, emit)
    linkCustomer.mockRejectedValueOnce({ status: 409, data: { code: 'lead_already_linked' } })
    await setup.submit()
    expect(setup.failure.value).toBe('vendor.leads.errors.alreadyLinked')
    linkCustomer.mockRejectedValueOnce({ status: 409, data: { code: 'conflict' } })
    await setup.submit()
    expect(setup.failure.value).toBe('vendor.leads.errors.conflict')
    expect(emit).toHaveBeenCalledWith('conflict')
  })
  it('keeps the form and shows the failure when the call fails for another reason', async () => {
    const { sfc, linkCustomer } = panel()
    const emit = vi.fn()
    const setup = sfc.setup({ lead: lead() }, emit)
    linkCustomer.mockRejectedValueOnce(new Error('boom'))
    await setup.submit()
    expect(setup.failure.value).toBe('vendor.leads.errors.generic')
    expect(setup.busy.value).toBe(false)
    expect(emit).not.toHaveBeenCalled()
  })
})
