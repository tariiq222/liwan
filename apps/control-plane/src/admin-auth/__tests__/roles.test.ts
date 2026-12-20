import { describe, expect, it } from 'vitest'
import { VENDOR_ROLES } from '@liwan/commercial-contracts'
import { capabilitiesFor, rolesGranting, STEP_UP_CAPABILITIES } from '../roles.js'
import { normalizeEmail } from '../accounts.js'

describe('roles', () => {
  it('maps every role exactly as the spec table', () => {
    expect(VENDOR_ROLES).toEqual(['owner','sales_manager','finance','product','operations','support'])
    expect(capabilitiesFor(['sales_manager'])).toEqual(['vendor.invoices.read','vendor.leads.manage','vendor.read','vendor.subscriptions.manage','vendor.tenants.manage'])
    expect(capabilitiesFor(['finance'])).toEqual(['vendor.billing.manage','vendor.invoices.read','vendor.read'])
    expect(capabilitiesFor(['product'])).toEqual(['vendor.catalog.manage','vendor.pricing.manage','vendor.read'])
    expect(capabilitiesFor(['operations'])).toEqual(['vendor.operations.run','vendor.read'])
    expect(capabilitiesFor(['support'])).toEqual(['vendor.audit.read','vendor.read'])
    expect(capabilitiesFor(['owner'])).toHaveLength(13)
    expect(rolesGranting('vendor.deals.approve')).toEqual(['owner'])  // sales never approves a deal under the floor
    expect(STEP_UP_CAPABILITIES).toContain('vendor.deals.approve')
    expect(rolesGranting('vendor.ai.manage')).toEqual(['owner'])  // the platform AI provider holds a key: the owner only, by default
    expect(STEP_UP_CAPABILITIES).toContain('vendor.ai.manage')
    expect(capabilitiesFor(['finance','sales_manager'])).toEqual(['vendor.billing.manage','vendor.invoices.read','vendor.leads.manage','vendor.read','vendor.subscriptions.manage','vendor.tenants.manage'])
    expect(capabilitiesFor([])).toEqual([])
  })
  it('keeps the sales manager away from money, pricing, accounts, operations, AI and the audit', () => {
    const held = capabilitiesFor(['sales_manager'])
    for (const denied of ['vendor.billing.manage', 'vendor.pricing.manage', 'vendor.catalog.manage', 'vendor.accounts.manage', 'vendor.operations.run', 'vendor.ai.manage', 'vendor.audit.read'] as const) expect(held).not.toContain(denied)
  })
  it('lets every role that read invoices before still read them', () => {
    expect(rolesGranting('vendor.billing.manage').every(role => rolesGranting('vendor.invoices.read').includes(role))).toBe(true)
    expect(rolesGranting('vendor.invoices.read')).toEqual(['owner', 'sales_manager', 'finance'])
    expect(rolesGranting('vendor.leads.manage')).toEqual(['owner', 'sales_manager'])
  })
  it('normalizes email', () => {
    expect(normalizeEmail('  Admin@liwanos.com ')).toBe('admin@liwanos.com')
    expect(() => normalizeEmail('nope')).toThrow()
  })
})
