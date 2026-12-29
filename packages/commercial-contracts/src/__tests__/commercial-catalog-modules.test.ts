import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution, catalogDigest } from '../commercial/catalog.js'
import { catalogReleaseSchema } from '../commercial/schemas.js'
import type { CatalogRelease } from '../commercial/types.js'

const solution = JSON.parse(readFileSync(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))
const release = (source: unknown): CatalogRelease => ({
  id: '00000000-0000-4000-8000-000000000001', version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64),
  applications: catalogApplicationsFromSolution(source as never, 'v1'),
})

describe('catalog feature modules', () => {
  it('carries the parent and the requirements of every module the catalog declares, and of nothing else', () => {
    const declared = Object.assign({}, ...solution.tiers.map((tier: any) => tier.feature_modules ?? {}))
    const features = release(solution).applications.flatMap(app => app.features)
    const carried = features.filter(feature => feature.parent !== undefined || feature.requires.length)
    expect(Object.fromEntries(carried.map(feature => [feature.key, { parent: feature.parent, requires: feature.requires }])))
      .toEqual(Object.fromEntries(Object.entries<any>(declared).map(([key, module]) => [key, { parent: module.parent, requires: module.requires ?? [] }])))
    expect(features.find(feature => feature.key === 'hr.payroll')).toMatchObject({ parent: 'hr.enabled', requires: [] })
  })

  it('is accepted by the release contract, and the parent is part of the artifact digest', () => {
    const current = release(solution)
    expect(catalogReleaseSchema.parse(current)).toEqual(current)
    const moved = structuredClone(solution)
    moved.tiers.find((tier: any) => tier.id === 'people').feature_modules['hr.payroll'].parent = 'hr.shifts'
    expect(catalogDigest(release(moved))).not.toBe(catalogDigest(current))
  })

  it('preserves a declared requirement in a synthetic catalog and its digest', () => {
    const source = { schema_version: 1, tiers: [{ id: 'fieldwork', modules: [],
      features: ['boolean:fieldwork.enabled', 'boolean:fieldwork.maps', 'boolean:fieldwork.routes'],
      feature_modules: {
        'fieldwork.maps': { parent: 'fieldwork.enabled' },
        'fieldwork.routes': { parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] },
      },
    }] }
    const current = release(source)
    expect(current.applications[0]!.features.find(feature => feature.key === 'fieldwork.routes'))
      .toMatchObject({ parent: 'fieldwork.enabled', requires: ['fieldwork.maps'] })
    const independent = structuredClone(source)
    independent.tiers[0]!.feature_modules['fieldwork.routes'].requires = []
    expect(catalogDigest(release(independent))).not.toBe(catalogDigest(current))
  })

  it('emits no parent key for a catalog that declares no modules, so its digest is unchanged', () => {
    const older = structuredClone(solution)
    for (const tier of older.tiers) delete tier.feature_modules
    for (const feature of release(older).applications.flatMap(app => app.features)) expect(feature).not.toHaveProperty('parent')
  })
})
