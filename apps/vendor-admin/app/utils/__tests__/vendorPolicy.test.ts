import { describe, expect, it } from 'vitest'
import {
  buildVendorPolicy,
  catalogFeatureDefinitions,
  toggleVendorFeature,
  type VendorFeatureDefinition,
} from '../vendorPolicy'

const HR_DEFINITIONS: readonly VendorFeatureDefinition[] = [
  { key: 'hr.enabled' },
  { key: 'hr.leave', parent: 'hr.enabled' },
  { key: 'hr.shifts', parent: 'hr.enabled' },
  { key: 'hr.warnings', parent: 'hr.enabled' },
  { key: 'hr.expenses', parent: 'hr.enabled' },
  { key: 'hr.custody', parent: 'hr.enabled', requires: ['hr.expenses'] },
  { key: 'hr.assets', parent: 'hr.enabled' },
  { key: 'hr.recruitment', parent: 'hr.enabled' },
  { key: 'hr.onboarding', parent: 'hr.enabled' },
  { key: 'hr.offboarding', parent: 'hr.enabled' },
  { key: 'hr.insurance', parent: 'hr.enabled' },
  { key: 'hr.payroll', parent: 'hr.enabled', requires: ['hr.leave'] },
  { key: 'finance.enabled' },
]

const allHr = (value: boolean): Record<string, boolean | number | string> =>
  Object.fromEntries(HR_DEFINITIONS.filter(def => def.key.startsWith('hr.')).map(def => [def.key, value]))

describe('vendor numeric policy form', () => {
  it.each([25, '25'])('preserves the numeric input value %s and untouched policy fields', value => {
    expect(buildVendorPolicy([['users.limit', 'limit']], { 'users.limit': null, 'pmo.enabled': true }, { 'users.limit': value }))
      .toEqual({ 'users.limit': 25, 'pmo.enabled': true })
  })
  it('distinguishes zero and unlimited', () => {
    expect(buildVendorPolicy([['users.limit', 'limit'], ['storage.limit_mb', 'limit']], {}, { 'users.limit': 0, 'storage.limit_mb': '' }))
      .toEqual({ 'users.limit': 0, 'storage.limit_mb': null })
  })
  it.each([-1, 1.5, Infinity, 'oops'])('rejects invalid limits %s', value => {
    expect(() => buildVendorPolicy([['users.limit', 'limit']], {}, { 'users.limit': value })).toThrow('Invalid feature limit')
  })
})

describe('vendor policy feature dependency cascade', () => {
  it('turns on the parent when a module is turned on', () => {
    const initial = { ...allHr(false) }
    const next = toggleVendorFeature(initial, 'hr.leave', true, HR_DEFINITIONS)
    expect(next).toEqual({ ...allHr(false), 'hr.enabled': true, 'hr.leave': true })
    expect(initial['hr.enabled']).toBe(false)
  })

  it('turns on parent and required siblings transitively when a module with requirements is turned on', () => {
    const next = toggleVendorFeature(allHr(false), 'hr.custody', true, HR_DEFINITIONS)
    expect(next).toEqual({ ...allHr(false), 'hr.enabled': true, 'hr.expenses': true, 'hr.custody': true })

    const chain: VendorFeatureDefinition[] = [
      { key: 'app.enabled' },
      { key: 'app.a', parent: 'app.enabled' },
      { key: 'app.b', requires: ['app.a'] },
      { key: 'app.c', requires: ['app.b'] },
    ]
    expect(toggleVendorFeature({ 'app.enabled': false, 'app.a': false, 'app.b': false, 'app.c': false }, 'app.c', true, chain))
      .toEqual({ 'app.enabled': true, 'app.a': true, 'app.b': true, 'app.c': true })
  })

  it('cascades off to direct and transitive dependents without turning off unrelated modules', () => {
    const afterExpensesOff = toggleVendorFeature(allHr(true), 'hr.expenses', false, HR_DEFINITIONS)
    expect(afterExpensesOff).toEqual({ ...allHr(true), 'hr.expenses': false, 'hr.custody': false })

    const afterBaseOff = toggleVendorFeature(allHr(true), 'hr.enabled', false, HR_DEFINITIONS)
    expect(afterBaseOff).toEqual(allHr(false))

    const chain: VendorFeatureDefinition[] = [
      { key: 'app.enabled' },
      { key: 'app.a', parent: 'app.enabled' },
      { key: 'app.b', requires: ['app.a'] },
      { key: 'app.c', requires: ['app.b'] },
    ]
    expect(toggleVendorFeature({ 'app.enabled': true, 'app.a': true, 'app.b': true, 'app.c': true }, 'app.a', false, chain))
      .toEqual({ 'app.enabled': true, 'app.a': false, 'app.b': false, 'app.c': false })
  })

  it('leaves a key without parent, requirements, or dependents unaffected', () => {
    const base = { ...allHr(false), 'finance.enabled': false }
    expect(toggleVendorFeature(base, 'finance.enabled', true, HR_DEFINITIONS))
      .toEqual({ ...allHr(false), 'finance.enabled': true })
    expect(toggleVendorFeature({ ...allHr(true), 'finance.enabled': true }, 'finance.enabled', false, HR_DEFINITIONS))
      .toEqual({ ...allHr(true), 'finance.enabled': false })
  })

  it('touches no key outside the given definitions', () => {
    const state = { ...allHr(false), 'users.limit': '25', 'pmo.enabled': true, 'hr.unlisted': true }
    expect(toggleVendorFeature(state, 'hr.custody', true, HR_DEFINITIONS)).toEqual({
      ...allHr(false),
      'hr.enabled': true,
      'hr.expenses': true,
      'hr.custody': true,
      'users.limit': '25',
      'pmo.enabled': true,
      'hr.unlisted': true,
    })

    const allOn = { ...allHr(true), 'users.limit': '25', 'pmo.enabled': true, 'hr.unlisted': true }
    expect(toggleVendorFeature(allOn, 'hr.enabled', false, HR_DEFINITIONS)).toEqual({
      ...allHr(false),
      'users.limit': '25',
      'pmo.enabled': true,
      'hr.unlisted': true,
    })
  })

  it('terminates cleanly on cyclic definitions', () => {
    const cyclic: VendorFeatureDefinition[] = [
      { key: 'x.a', requires: ['x.b'] },
      { key: 'x.b', requires: ['x.a'] },
    ]
    expect(toggleVendorFeature({ 'x.a': false, 'x.b': false }, 'x.a', true, cyclic)).toEqual({ 'x.a': true, 'x.b': true })
    expect(toggleVendorFeature({ 'x.a': true, 'x.b': true }, 'x.a', false, cyclic)).toEqual({ 'x.a': false, 'x.b': false })
  })
})

describe('catalogFeatureDefinitions', () => {
  it('extracts boolean keys with parent and requires from catalog tiers and ignores limits', () => {
    const defs = catalogFeatureDefinitions([
      {
        id: 'people',
        name: 'People',
        features: ['limit:users.limit', 'boolean:hr.enabled', 'boolean:hr.expenses', 'boolean:hr.custody'],
        feature_modules: {
          'hr.expenses': { parent: 'hr.enabled' },
          'hr.custody': { parent: 'hr.enabled', requires: ['hr.expenses'] },
        },
      },
      {
        id: 'sales',
        name: 'Sales',
        features: ['boolean:sales.enabled'],
      },
    ])
    expect(defs).toEqual([
      { key: 'hr.enabled' },
      { key: 'hr.expenses', parent: 'hr.enabled' },
      { key: 'hr.custody', parent: 'hr.enabled', requires: ['hr.expenses'] },
      { key: 'sales.enabled' },
    ])
    expect(catalogFeatureDefinitions(undefined)).toEqual([])
  })
})
