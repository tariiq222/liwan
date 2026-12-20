import { describe, expect, it } from 'vitest'
import { appName, COMMERCIAL_ERROR_CODES, commercialErrorKey, commercialFailure, dependencyHints, keyLabel, lifecycleStatus, minorToInput, parseCount, parseVendorMoneyInput } from '../vendorCommercial'

const rid = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const release = { id: rid(1), version: '1', source_digest: 'a'.repeat(64), artifact_digest: 'a'.repeat(64), applications: [
  { id: 'core', name_ar: 'أ', name_en: 'Core', modules: [], requires_apps: [], conflicts_with_apps: [], selectable: false, features: [] },
  { id: 'projects', name_ar: 'م', name_en: 'Projects', modules: [], requires_apps: [], conflicts_with_apps: ['people'], selectable: true, features: [
    { key: 'projects.max_projects', kind: 'limit' as const, selectable: false, requires: [], enforcement_refs: [] }, { key: 'users.limit', kind: 'limit' as const, selectable: false, requires: [], enforcement_refs: [] }] },
  { id: 'people', name_ar: 'ب', name_en: 'People', modules: [], requires_apps: ['payroll'], conflicts_with_apps: ['projects'], selectable: true, features: [] },
] }

type ErrorMessages = { vendor: { commercialErrors: Record<string, string> } }

describe('money', () => {
  it('parses SAR to halalas without float error and rejects bad input', () => {
    expect(parseVendorMoneyInput('12.5')).toBe(1250)
    expect(parseVendorMoneyInput('0.07')).toBe(7)
    expect(parseVendorMoneyInput('19.99')).toBe(1999)
    expect(parseVendorMoneyInput('١٢٫٥٠')).toBe(1250)
    expect(parseVendorMoneyInput('1,200.00')).toBe(120000)
    for (const bad of ['', '  ', '-1', '1.234', 'abc', '1.2.3', '.'] ) expect(parseVendorMoneyInput(bad)).toBeNull()
    expect(parseVendorMoneyInput('0')).toBe(0)
  })
  it('round-trips', () => {
    expect(minorToInput(1999)).toBe('19.99')
  })
  // The rule: a comma, an Arabic thousands mark or a space is a thousands separator only between groups of exactly three
  // digits (what the console itself prints: 1,250.00 / ١٬٢٥٠٫٠٠). Any other use is ambiguous (12,50 is 12.50 in a decimal-comma
  // locale and 1250 in another), so the input is refused, never reinterpreted.
  it('reads a thousands separator only between groups of three and refuses every other comma', () => {
    expect(parseVendorMoneyInput('1,250')).toBe(125000)
    expect(parseVendorMoneyInput('1,250.50')).toBe(125050)
    expect(parseVendorMoneyInput('١٬٢٥٠٫٥٠')).toBe(125050)
    expect(parseVendorMoneyInput('1 250')).toBe(125000)
    for (const ambiguous of ['12,50', '1,5', '0,5', ',5', '12٬5', '1,25,000', '1,2500', '1,250,5', '12 50', '1.250,50', '1,250,', '0,500', '٠٬٥٠٠', '0 500', '00,500', '0,500.50']) expect(parseVendorMoneyInput(ambiguous), ambiguous).toBeNull()
  })
  it('refuses an ambiguous comma in a whole number too, instead of joining its digits', () => {
    expect(parseCount('1,5')).toBeNull()
    expect(parseCount('1,250', 5000)).toBe(1250)
  })
})
describe('catalog helpers', () => {
  it('reports missing deps and conflicts once', () => {
    const h = dependencyHints(release, ['projects', 'people'])
    expect(h.missing).toEqual([{ app: 'people', requires: 'payroll' }]); expect(h.conflicts).toHaveLength(1)
    expect(dependencyHints(release, ['projects'])).toEqual({ missing: [], conflicts: [] })
  })
})
describe('lifecycle', () => {
  it('derives the status of a release', () => {
    expect(lifecycleStatus({ status: 'published', available: false })).toBe('withdrawn')
    expect(lifecycleStatus({ status: 'published', available: true })).toBe('published')
  })
})
describe('errors', () => {
  it('classifies a refusal: conflict, forbidden, the field it names and its detail', () => {
    const c = commercialFailure({ status: 409, data: { code: 'revision_conflict' } })
    expect(c.conflict).toBe(true); expect(commercialFailure({ response: { status: 403, _data: { code: 'forbidden' } } }).forbidden).toBe(true)
    const refused = commercialFailure({ status: 422, data: { data: { code: 'downgrade_below_usage', field: 'users.limit', detail: { used: '12' } } } })
    expect(refused).toMatchObject({ status: 422, code: 'downgrade_below_usage', field: 'users.limit', detail: { used: '12' } })
    expect(commercialErrorKey({ data: { code: 'approval_required' } })).toBe('vendor.commercialErrors.approval_required'); expect(commercialErrorKey({ data: { code: 'zzz' } })).toBe('vendor.commercialErrors.generic')
  })
})

describe('error codes', () => {
  it('has ar and en strings for every known code', async () => {
    const ar = (await import('../../../i18n/locales/ar/vendor.json')).default as ErrorMessages, en = (await import('../../../i18n/locales/en/vendor.json')).default as ErrorMessages
    for (const code of COMMERCIAL_ERROR_CODES) { expect(ar.vendor.commercialErrors[code], code).toBeTruthy(); expect(en.vendor.commercialErrors[code], code).toBeTruthy(); expect(commercialErrorKey({ code })).toBe(`vendor.commercialErrors.${code}`) }
  })
  it('shows an application that only registered its keys and got a catalog tier (spec 3.6 acceptance 4)', () => {
    const release = { id: 'r', version: 'v', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), applications: [
      { id: 'probe', name_ar: 'Probe', name_en: 'Probe', modules: ['liwan_registry_probe'], requires_apps: [], conflicts_with_apps: [], selectable: true,
        features: [{ key: 'probe.enabled', kind: 'boolean', selectable: true, requires: [], enforcement_refs: [] }, { key: 'probe.max_items', kind: 'limit', selectable: false, requires: [], enforcement_refs: [] }] },
    ] } as never
    expect(appName((release as { applications: never[] }).applications[0]!, 'ar')).toBe('Probe')
    // An unregistered label falls back to the raw key; a registered one is translated.
    expect(keyLabel('probe.enabled', k => `T:${k}`, () => false)).toBe('probe.enabled')
    expect(keyLabel('probe.enabled', k => `T:${k}`, path => path === 'vendor.entitlement.keys.probe_enabled')).toBe('T:vendor.entitlement.keys.probe_enabled')
  })
})
