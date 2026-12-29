import { describe, expect, it } from 'vitest'
import type { CatalogApplication } from '@liwan/commercial-contracts'
import { completeRequiredFeatures } from '../entitlements/required-features.js'

/** One application whose modules are given as key -> what it needs. */
const application = (modules: Record<string, { parent?: string; requires?: string[] }>): CatalogApplication[] => [{
  id: 'fieldwork', name_ar: 'ميدان', name_en: 'Fieldwork', modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true,
  features: Object.entries(modules).map(([key, { parent, requires = [] }]) => ({ key, kind: 'boolean' as const, selectable: true, requires, enforcement_refs: [], ...(parent ? { parent } : {}) })),
}]

const released = application({
  'fieldwork.enabled': {},
  'fieldwork.maps': { parent: 'fieldwork.enabled' },
  'fieldwork.routes': { parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] },
  'fieldwork.live': { parent: 'fieldwork.enabled' },
})

describe('completeRequiredFeatures', () => {
  it('opens a feature the map does not name when an open one requires it', () => {
    expect(completeRequiredFeatures({ 'fieldwork.enabled': true, 'fieldwork.routes': true, 'users.limit': 3 }, released))
      .toEqual({ 'fieldwork.enabled': true, 'fieldwork.routes': true, 'users.limit': 3, 'fieldwork.maps': true })
  })

  it('opens the parent, and what an opened feature needs in turn', () => {
    const chain = application({ 'fieldwork.enabled': {}, 'fieldwork.maps': { parent: 'fieldwork.enabled' }, 'fieldwork.routes': { parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] }, 'fieldwork.live': { parent: 'fieldwork.enabled', requires: ['fieldwork.routes'] } })
    expect(completeRequiredFeatures({ 'fieldwork.live': true }, chain))
      .toEqual({ 'fieldwork.live': true, 'fieldwork.enabled': true, 'fieldwork.routes': true, 'fieldwork.maps': true })
  })

  it('returns a consistent map byte for byte, whatever its key order', () => {
    const consistent = { 'users.limit': 3, 'fieldwork.routes': true, 'fieldwork.maps': true, 'fieldwork.enabled': true, 'crm.enabled': false }
    expect(JSON.stringify(completeRequiredFeatures(consistent, released))).toBe(JSON.stringify(consistent))
  })

  it('adds nothing for a closed feature or without a release', () => {
    const closed = { 'fieldwork.enabled': false, 'fieldwork.routes': false }
    expect(completeRequiredFeatures(closed, released)).toEqual(closed)
    expect(completeRequiredFeatures({ 'fieldwork.enabled': true, 'fieldwork.routes': true }, [])).toEqual({ 'fieldwork.enabled': true, 'fieldwork.routes': true })
  })

  it('refuses a map that names a needed feature as closed instead of opening it', () => {
    const features = { 'fieldwork.enabled': true, 'fieldwork.routes': true, 'fieldwork.maps': false }
    expect(() => completeRequiredFeatures(features, released)).toThrow('features_invalid')
    expect(features['fieldwork.maps']).toBe(false)
    expect(() => completeRequiredFeatures({ 'fieldwork.enabled': false, 'fieldwork.live': true }, released)).toThrow('features_invalid')
  })
})
