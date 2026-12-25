import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { catalogApplicationsFromSolution } from '@liwan/commercial-contracts/server'
import type { CatalogApplication } from '@liwan/commercial-contracts'
import { completeRequiredFeatures } from '../entitlements/required-features.js'

const solution = JSON.parse(readFileSync(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))
const released = catalogApplicationsFromSolution(solution, 'v1')
/** One application whose modules are given as key -> what it needs. */
const application = (modules: Record<string, { parent?: string; requires?: string[] }>): CatalogApplication[] => [{
  id: 'fieldwork', name_ar: 'ميدان', name_en: 'Fieldwork', modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true,
  features: Object.entries(modules).map(([key, { parent, requires = [] }]) => ({ key, kind: 'boolean' as const, selectable: true, requires, enforcement_refs: [], ...(parent ? { parent } : {}) })),
}]

describe('completeRequiredFeatures', () => {
  it('opens a feature the map does not name when an open one requires it', () => {
    expect(completeRequiredFeatures({ 'hr.enabled': true, 'hr.payroll': true, 'users.limit': 3 }, released))
      .toEqual({ 'hr.enabled': true, 'hr.payroll': true, 'users.limit': 3, 'hr.leave': true })
  })

  it('opens the parent, and what an opened feature needs in turn', () => {
    const chain = application({ 'fieldwork.enabled': {}, 'fieldwork.maps': { parent: 'fieldwork.enabled' }, 'fieldwork.routes': { parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] }, 'fieldwork.live': { parent: 'fieldwork.enabled', requires: ['fieldwork.routes'] } })
    expect(completeRequiredFeatures({ 'fieldwork.live': true }, chain))
      .toEqual({ 'fieldwork.live': true, 'fieldwork.enabled': true, 'fieldwork.routes': true, 'fieldwork.maps': true })
  })

  it('returns a consistent map byte for byte, whatever its key order', () => {
    const consistent = { 'users.limit': 3, 'hr.payroll': true, 'hr.leave': true, 'hr.enabled': true, 'crm.enabled': false }
    expect(JSON.stringify(completeRequiredFeatures(consistent, released))).toBe(JSON.stringify(consistent))
  })

  it('adds nothing for a closed feature or without a release', () => {
    const closed = { 'hr.enabled': false, 'hr.payroll': false }
    expect(completeRequiredFeatures(closed, released)).toEqual(closed)
    expect(completeRequiredFeatures({ 'hr.enabled': true, 'hr.payroll': true }, [])).toEqual({ 'hr.enabled': true, 'hr.payroll': true })
  })

  it('refuses a map that names a needed feature as closed instead of opening it', () => {
    const features = { 'hr.enabled': true, 'hr.payroll': true, 'hr.leave': false }
    expect(() => completeRequiredFeatures(features, released)).toThrow('features_invalid')
    expect(features['hr.leave']).toBe(false)
    expect(() => completeRequiredFeatures({ 'hr.enabled': false, 'hr.shifts': true }, released)).toThrow('features_invalid')
  })
})
