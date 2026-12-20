import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const page = (p: string) => read(`app/pages/${p}`)
const comp = (p: string) => read(`app/components/vendor/${p}`)
const json = (lang: string) => JSON.parse(read(`i18n/locales/${lang}/vendor.json`)).vendor
const flat = (o: unknown, prefix = ''): string[] => (o && typeof o === 'object' ? Object.entries(o).flatMap(([k, v]) => flat(v, `${prefix}${k}.`)) : [prefix.slice(0, -1)])
const texts = (o: unknown): string[] => (o && typeof o === 'object' ? Object.values(o).flatMap(texts) : [String(o)])

describe('selling by agreement', () => {
  it('every reader of the catalog versions goes through useVendorCatalogVersions, not its own request', () => {
    for (const source of [page('customers/new.vue'), comp('TenantOperationsPanel.vue')]) { expect(source).toMatch(/useVendorCatalogVersions\(\)\.load\(/); expect(source).not.toContain("request<{ items: Catalog") ; expect(source).not.toMatch(/request<[^>]*>\('catalog'\)/) }
  })
  it('leaves no page of plans, add-ons, custom terms or the old subscription change', () => {
    const pages = resolve(root, 'app/pages')
    expect(readdirSync(pages).filter(name => /^(plans|addons|bundles|catalog\.vue)/.test(name))).toEqual([])
    for (const path of ['catalog/index.vue', 'catalog/apps', 'customers/[id]/change.vue', 'customers/[id]/terms']) expect(existsSync(join(pages, path)), path).toBe(false)
  })
  it('never calls what is sold a plan or a bundle in Arabic', () => {
    const ar = json('ar')
    // The frozen plan of a workspace deletion is another thing: the steps it will run.
    delete ar.customers.deletion
    expect(texts([ar.agreements, ar.guidePrices, ar.customers, ar.commercialErrors, ar.entitlement, ar.catalog, ar.leads, ar.today]).filter(text => /باقة|باقات|الباقة|خطة|خطط/.test(text))).toEqual([])
  })
  it('has the same words of the agreements and the guide prices in both languages', () => {
    for (const ns of ['agreements', 'guidePrices', 'commercialErrors', 'entitlement']) expect(flat(json('ar')[ns]).sort()).toEqual(flat(json('en')[ns]).sort())
  })
})
