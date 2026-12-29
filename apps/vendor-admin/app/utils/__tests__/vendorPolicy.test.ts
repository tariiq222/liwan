import { describe, expect, it } from 'vitest'
import {
  buildVendorPolicy,
  catalogFeatureDefinitions,
  toggleVendorFeature,
  type VendorFeatureDefinition,
} from '../vendorPolicy'

// Synthetic modules keep dependency-engine coverage independent of the product HR policy.
const FIELDWORK_DEFINITIONS: readonly VendorFeatureDefinition[] = [
  { key: 'fieldwork.enabled' },
  { key: 'fieldwork.notes', parent: 'fieldwork.enabled' },
  { key: 'fieldwork.maps', parent: 'fieldwork.enabled' },
  { key: 'fieldwork.routes', parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] },
  { key: 'fieldwork.live', parent: 'fieldwork.enabled', requires: ['fieldwork.notes'] },
  { key: 'finance.enabled' },
]

const allFieldwork = (value: boolean): Record<string, boolean | number | string> =>
  Object.fromEntries(FIELDWORK_DEFINITIONS.filter(def => def.key.startsWith('fieldwork.')).map(def => [def.key, value]))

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
    const initial = { ...allFieldwork(false) }
    const next = toggleVendorFeature(initial, 'fieldwork.notes', true, FIELDWORK_DEFINITIONS)
    expect(next).toEqual({ ...allFieldwork(false), 'fieldwork.enabled': true, 'fieldwork.notes': true })
    expect(initial['fieldwork.enabled']).toBe(false)
  })

  it('turns on parent and required siblings transitively when a module with requirements is turned on', () => {
    const next = toggleVendorFeature(allFieldwork(false), 'fieldwork.routes', true, FIELDWORK_DEFINITIONS)
    expect(next).toEqual({ ...allFieldwork(false), 'fieldwork.enabled': true, 'fieldwork.maps': true, 'fieldwork.routes': true })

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
    const afterMapsOff = toggleVendorFeature(allFieldwork(true), 'fieldwork.maps', false, FIELDWORK_DEFINITIONS)
    expect(afterMapsOff).toEqual({ ...allFieldwork(true), 'fieldwork.maps': false, 'fieldwork.routes': false })

    const afterBaseOff = toggleVendorFeature(allFieldwork(true), 'fieldwork.enabled', false, FIELDWORK_DEFINITIONS)
    expect(afterBaseOff).toEqual(allFieldwork(false))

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
    const base = { ...allFieldwork(false), 'finance.enabled': false }
    expect(toggleVendorFeature(base, 'finance.enabled', true, FIELDWORK_DEFINITIONS))
      .toEqual({ ...allFieldwork(false), 'finance.enabled': true })
    expect(toggleVendorFeature({ ...allFieldwork(true), 'finance.enabled': true }, 'finance.enabled', false, FIELDWORK_DEFINITIONS))
      .toEqual({ ...allFieldwork(true), 'finance.enabled': false })
  })

  it('touches no key outside the given definitions', () => {
    const state = { ...allFieldwork(false), 'users.limit': '25', 'pmo.enabled': true, 'fieldwork.unlisted': true }
    expect(toggleVendorFeature(state, 'fieldwork.routes', true, FIELDWORK_DEFINITIONS)).toEqual({
      ...allFieldwork(false),
      'fieldwork.enabled': true,
      'fieldwork.maps': true,
      'fieldwork.routes': true,
      'users.limit': '25',
      'pmo.enabled': true,
      'fieldwork.unlisted': true,
    })

    const allOn = { ...allFieldwork(true), 'users.limit': '25', 'pmo.enabled': true, 'fieldwork.unlisted': true }
    expect(toggleVendorFeature(allOn, 'fieldwork.enabled', false, FIELDWORK_DEFINITIONS)).toEqual({
      ...allFieldwork(false),
      'users.limit': '25',
      'pmo.enabled': true,
      'fieldwork.unlisted': true,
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
        features: ['limit:users.limit', 'boolean:fieldwork.enabled', 'boolean:fieldwork.maps', 'boolean:fieldwork.routes'],
        feature_modules: {
          'fieldwork.maps': { parent: 'fieldwork.enabled' },
          'fieldwork.routes': { parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] },
        },
      },
      {
        id: 'sales',
        name: 'Sales',
        features: ['boolean:sales.enabled'],
      },
    ])
    expect(defs).toEqual([
      { key: 'fieldwork.enabled' },
      { key: 'fieldwork.maps', parent: 'fieldwork.enabled' },
      { key: 'fieldwork.routes', parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] },
      { key: 'sales.enabled' },
    ])
    expect(catalogFeatureDefinitions(undefined)).toEqual([])
  })
})
