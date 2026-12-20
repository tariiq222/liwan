import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const page = (p: string) => read(`app/pages/${p}`)
const json = (lang: string) => JSON.parse(read(`i18n/locales/${lang}/vendor.json`)).vendor
const flat = (o: unknown, prefix = ''): string[] => (o && typeof o === 'object' ? Object.entries(o).flatMap(([k, v]) => flat(v, `${prefix}${k}.`)) : [prefix.slice(0, -1)])

describe('vendor commercial customers and invoices pages', () => {
  it('gates reads on vendor.read and the deals on the subscriptions grant', () => {
    for (const p of ['customers.vue', 'customers/index.vue', 'customers/[id].vue']) expect(page(p)).toContain("capability: 'vendor.read'")
    for (const p of ['invoices.vue', 'invoices/index.vue', 'invoices/[id].vue']) expect(page(p)).toContain("capability: 'vendor.invoices.read'")
    for (const p of ['new.vue', '[agreementId].vue']) expect(page(`customers/[id]/agreements/${p}`)).toContain("capability: 'vendor.subscriptions.manage'")
  })
  it('creates a client under customers and leaves no tenant list or tenant create page behind', () => {
    expect(page('customers/new.vue')).toContain("capability: 'vendor.tenants.manage'")
    expect(page('customers/new.vue')).toContain("['/customers', '/leads']")
    expect(page('customers/index.vue')).toContain("'/customers/new'")
    expect(existsSync(resolve(root, 'app/pages/tenants/index.vue'))).toBe(false)
    expect(existsSync(resolve(root, 'app/pages/tenants/new.vue'))).toBe(false)
  })
  it('keeps list filters in the URL and handles 404/501 as not available yet', () => {
    for (const p of ['customers/index.vue', 'invoices/index.vue']) { expect(page(p)).toContain('route.query'); expect(page(p)).toContain('isNotAvailable'); expect(page(p)).toContain('returnTo') }
    expect(page('customers/index.vue')).toMatch(/router\.replace\(\{ path: '\/customers'/)
  })
  it('customer profile has the required sections and hides technical ids under details', () => {
    const p = page('customers/[id].vue')
    for (const s of ['subscription', 'services', 'branches', 'usage', 'invoices', 'audit']) expect(p).toContain(`sections.${s}`)
    expect(p.indexOf('view.id')).toBeGreaterThan(p.indexOf('<details'))
    expect(p).toContain('VendorAgreementList'); expect(p).toContain('VendorEntitlementSummary'); expect(p).toContain('VendorUsageMeters')
  })
  it('invoices are labelled not official and show payment attempts and adjustments', () => {
    const p = page('invoices/[id].vue')
    expect(p).toContain('notOfficial'); expect(p).toContain('attempts'); expect(p).toContain('adjustments'); expect(p).toContain('SharedInvoiceLines')
  })
  it('today page takes its items and counts from the server attention endpoint, not price lists', () => {
    const p = page('overview.vue')
    expect(p).toContain("'commercial/attention'"); expect(p).not.toContain('listCustomers'); expect(p).not.toMatch(/revenue|prices/)
  })
  it('today page shows the services between the attention list and the counts, and the workspace check inside them', () => {
    const p = page('overview.vue')
    expect(p.indexOf('today-attention')).toBeLessThan(p.indexOf('today-services'))
    expect(p.indexOf('today-services')).toBeLessThan(p.indexOf('today-status'))
    expect(p).toContain('<VendorHealthStrip'); expect(p).toContain('last_health_at'); expect(p).not.toContain('lastHealth')
  })
  it('uses logical properties only', () => {
    for (const p of ['customers/index.vue', 'customers/[id].vue', 'invoices/index.vue', 'invoices/[id].vue']) expect(page(p)).not.toMatch(/\b(ml|mr|pl|pr)-\d|\btext-left\b|\bleft-\d/)
  })
  it('ar and en carry the same new namespaces', () => {
    for (const ns of ['customers', 'invoices', 'today']) expect(flat(json('ar')[ns]).sort()).toEqual(flat(json('en')[ns]).sort())
  })
})
