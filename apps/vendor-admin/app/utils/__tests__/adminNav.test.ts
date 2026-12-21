import { describe, expect, it } from 'vitest'
import { activeNavId, adminNav, splitRail } from '../adminNav'
import { CATALOG_TABS } from '../vendorCatalog'

// The role table of the vendor admin separation spec (capabilities listed without the `vendor.` prefix).
// Mirrors ROLE_CAPABILITIES in apps/control-plane/src/admin-auth/roles.ts, which no shared contract exports;
// the app must not import the control plane, so a role change there needs this table updated by hand.
const READ = ['read']
const ROLES: Record<string, string[]> = {
  owner: ['read', 'tenants.manage', 'subscriptions.manage', 'billing.manage', 'invoices.read', 'leads.manage', 'catalog.manage', 'pricing.manage', 'operations.run', 'audit.read', 'accounts.manage', 'ai.manage'],
  sales_manager: [...READ, 'tenants.manage', 'subscriptions.manage', 'invoices.read', 'leads.manage'],
  finance: [...READ, 'invoices.read', 'billing.manage'],
  product: [...READ, 'catalog.manage', 'pricing.manage'],
  operations: [...READ, 'operations.run'],
  support: [...READ, 'audit.read'],
}
const caps = (role: string) => ROLES[role]!.map(name => `vendor.${name}`)
const ids = (capabilities: string[]) => adminNav(capabilities).map(item => item.id)

const READ_SECTIONS = ['overview', 'customers', 'catalog', 'operations', 'backup-status', 'releases']
const BEFORE_INVOICES = ['overview', 'analytics', 'customers', 'catalog']

describe('adminNav', () => {
  it('shows the owner every section in the fixed order', () => {
    expect(ids(caps('owner'))).toEqual(['overview', 'analytics', 'customers', 'leads', 'catalog', 'invoices', 'billing-settings', 'ai-billing-settings', 'operations', 'backup-status', 'releases', 'audit', 'ai-provider', 'team'])
  })

  it.each([
    ['sales_manager', ['overview', 'customers', 'leads', 'catalog', 'invoices', 'operations', 'backup-status', 'releases']],
    ['finance', [...BEFORE_INVOICES, 'invoices', 'billing-settings', 'ai-billing-settings', 'operations', 'backup-status', 'releases']],
    ['product', READ_SECTIONS],
    ['operations', READ_SECTIONS],
    ['support', [...READ_SECTIONS, 'audit']],
  ])('shows %s exactly its sections', (role, expected) => {
    expect(ids(caps(role))).toEqual(expected)
  })

  it('shows nothing without any capability', () => {
    expect(ids([])).toEqual([])
  })

  it('leaks no section when its own capability is missing', () => {
    const gated: Record<string, string> = { invoices: 'vendor.invoices.read', leads: 'vendor.leads.manage', 'billing-settings': 'vendor.billing.manage', 'ai-billing-settings': 'vendor.billing.manage', analytics: 'vendor.billing.manage', audit: 'vendor.audit.read', 'ai-provider': 'vendor.ai.manage', team: 'vendor.accounts.manage' }
    for (const [section, capability] of Object.entries(gated)) {
      const withoutIt = caps('owner').filter(name => name !== capability)
      expect(ids(withoutIt)).not.toContain(section)
    }
    expect(ids(caps('owner').filter(name => name !== 'vendor.read'))).toEqual(['analytics', 'leads', 'invoices', 'billing-settings', 'ai-billing-settings', 'audit', 'ai-provider', 'team'])
  })

  it('points every item at its own route without the old /vendor prefix', () => {
    for (const item of adminNav(caps('owner'))) {
      expect(item.to).toBe(item.id === 'releases' ? '/catalog/releases' : `/${item.id}`)
      expect(item.labelKey).toBe(`app.nav.${item.id}`)
      expect(item.icon).toMatch(/^i-lucide-/)
    }
  })
})

describe('activeNavId', () => {
  const items = adminNav(caps('owner'))

  it('matches the section of a list or record path', () => {
    expect(activeNavId(items, '/customers')).toBe('customers')
    expect(activeNavId(items, '/analytics?period=year')).toBe('analytics')
    expect(activeNavId(items, '/customers/12/change')).toBe('customers')
    expect(activeNavId(items, '/plans/new')).toBe('catalog')
    expect(activeNavId(items, '/team/new')).toBe('team')
  })

  it('keeps a workspace without a customer under customers, which owns the only client section', () => {
    expect(activeNavId(items, '/tenants/t-1')).toBe('customers')
    expect(activeNavId(items, '/customers/new')).toBe('customers')
    expect(activeNavId(items, '/tenantsx')).toBeNull()
    expect(items.map(item => item.id)).not.toContain('tenants')
  })

  it('gives the releases timeline its own read-only item, ahead of the catalog that contains its path', () => {
    expect(activeNavId(items, '/catalog/releases')).toBe('releases')
    expect(activeNavId(items, '/catalog/releases/cat-1')).toBe('releases')
    expect(activeNavId(items, '/catalog/releases?status=draft')).toBe('releases')
    expect(activeNavId(items, '/catalog/releasesx')).toBe('catalog')
    expect(activeNavId(items, '/catalog')).toBe('catalog')
    expect(items.find(item => item.id === 'releases')).toMatchObject({ to: '/catalog/releases', labelKey: 'app.nav.releases' })
  })

  it('keeps the catalog tabs and their records under the catalog', () => {
    for (const path of ['/plans', '/plans/p-1/edit', '/addons', '/addons/new', '/catalog', '/catalog/c-1']) expect(activeNavId(items, path), path).toBe('catalog')
    expect(items.map(item => item.id)).not.toContain('plans')
    expect(items.map(item => item.id)).not.toContain('addons')
    expect(items.map(item => item.id)).not.toContain('bundles')
    expect(activeNavId(items, '/bundles')).toBeNull()
    expect(activeNavId(items, '/catalogx')).toBeNull()
  })

  it('derives the catalog section from the catalog tabs', () => {
    const catalog = items.find(item => item.id === 'catalog')
    expect(CATALOG_TABS.map(tab => tab.to)).toContain(catalog?.to)
    for (const tab of CATALOG_TABS) expect(activeNavId(items, `${tab.to}/x`), tab.to).toBe('catalog')
  })

  it('does not match a path that only shares a prefix', () => {
    expect(activeNavId(items, '/plansx')).toBeNull()
    expect(activeNavId(items, '/addonsx')).toBeNull()
  })

  it('treats the root as the overview and ignores query and trailing slash', () => {
    expect(activeNavId(items, '/')).toBe('overview')
    expect(activeNavId(items, '/team/')).toBe('team')
  })

  it('returns null for a section the user cannot see', () => {
    expect(activeNavId(adminNav(caps('support')), '/invoices')).toBeNull()
  })

  it('highlights ai-billing-settings on its own path, not billing-settings', () => {
    const items = adminNav(caps('owner'))
    expect(activeNavId(items, '/ai-billing-settings')).toBe('ai-billing-settings')
    expect(items.find(item => item.id === 'ai-billing-settings')?.to).toBe('/ai-billing-settings')
  })

  it('highlights billing-settings on its own path, not invoices', () => {
    expect(activeNavId(items, '/billing-settings')).toBe('billing-settings')
    expect(activeNavId(items, '/billing-settings/')).toBe('billing-settings')
    expect(items.find(item => item.id === 'billing-settings')?.to).toBe('/billing-settings')
  })

  it('keeps the invoice list and invoice detail under invoices', () => {
    expect(activeNavId(items, '/invoices')).toBe('invoices')
    expect(activeNavId(items, '/invoices/inv-1')).toBe('invoices')
    expect(activeNavId(items, '/invoices?state=issued')).toBe('invoices')
    expect(activeNavId(items, '/invoicesx')).toBeNull()
  })
})

describe('splitRail', () => {
  it('keeps every item once and puts audit, the AI provider and team in the administration group', () => {
    const items = adminNav(caps('owner'))
    const { top, applications, utility } = splitRail(items)
    expect(utility.map(item => item.id)).toEqual(['audit', 'ai-provider', 'team'])
    expect(top).toEqual([])
    expect(applications.map(item => item.id)).toEqual(['overview', 'analytics', 'customers', 'leads', 'catalog', 'invoices', 'billing-settings', 'ai-billing-settings', 'operations', 'backup-status', 'releases'])
    expect([...applications, ...utility]).toHaveLength(items.length)
    expect(splitRail(adminNav(caps('finance'))).utility).toEqual([])
  })
})
