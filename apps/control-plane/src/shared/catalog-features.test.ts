import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { CatalogInvalidError, DESCRIPTOR_GRAMMAR_V2, parseCatalogTiers, parseFeatureDescriptor } from '@liwan/commercial-contracts'
import { deriveFeatures } from './catalog-features.js'
import { deriveSharedPolicy } from './job-store.js'

const root = join(import.meta.dirname, '../../../..')
const read = (name: string) => JSON.parse(readFileSync(join(root, 'deploy/catalog/solutions', name), 'utf8'))

const fixture = JSON.parse(readFileSync(join(root, 'deploy/catalog/fixtures/descriptor_parity.json'), 'utf8')) as {
  grammar_v2: string; cases: Array<{ name: string; catalog: any; expect: 'accept' | 'reject'; error?: string; runtimes?: string[] }>
}

describe('shared descriptor parity fixture (same file as tools/test_managed_policy.py)', () => {
  it('grammar constant equals the fixture string', () => { expect(DESCRIPTOR_GRAMMAR_V2).toBe(fixture.grammar_v2) })
  it('python-only cases are explicitly flagged and documented', () => {
    const skipped = fixture.cases.filter(c => c.runtimes && !c.runtimes.includes('ts'))
    expect(skipped.map(c => c.name)).toEqual(['schema_version_float_2_0'])
  })
  for (const c of fixture.cases.filter(c => !c.runtimes || c.runtimes.includes('ts'))) {
    it(`${c.expect}: ${c.name}`, () => {
      const run = () => deriveFeatures(c.catalog, { id: c.catalog.tiers?.[0]?.id ?? 'core' })
      const all = () => parseCatalogTiers(c.catalog)
      if (c.expect === 'accept') { expect(all).not.toThrow(); expect(run).not.toThrow() }
      else expect(all).toThrow(expect.objectContaining({ code: c.error }))
    })
  }
})

describe('catalog feature descriptor grammar', () => {
  it('parses three-part limits as explicit ceilings, 0 verbatim (schema 2)', () => {
    expect(parseFeatureDescriptor('limit:branches.extra_limit:0', 2)).toEqual({ key: 'branches.extra_limit', kind: 'limit', value: 0 })
    expect(parseFeatureDescriptor('limit:users.limit:25', 2).value).toBe(25)
  })
  it('keeps two-part semantics', () => {
    expect(parseFeatureDescriptor('limit:users.limit', 1).value).toBeNull()
    expect(parseFeatureDescriptor('boolean:pmo.enabled', 2).value).toBe(true)
  })
  it.each(['limit:a.b:1:2', 'limit:a.b:-1', 'limit:a.b:x', 'limit:a.b:1.5', 'limit:a.b:01', 'limit:a.b:2000000000', 'boolean:a.b:1', 'limit:nodot', 'limit:a.b:'])('rejects %s as catalog_invalid', (entry) => {
    expect(() => parseFeatureDescriptor(entry, 2)).toThrow(CatalogInvalidError)
  })
  it('refuses a numeric ceiling under schema 1 and unknown schemas', () => {
    expect(() => parseFeatureDescriptor('limit:a.b:1', 1)).toThrow(CatalogInvalidError)
    expect(() => parseFeatureDescriptor('limit:a.b', 4)).toThrow(CatalogInvalidError)
  })
})

describe('policy derivation from the release catalog', () => {
  const release = read('platform_v5.json')
  it('derives the complete core policy: the included set opens, every application closes', () => {
    const policy = deriveSharedPolicy(release, 'core')
    const entries = Object.entries(policy.features)
    expect(entries.filter(([, value]) => value === true).map(([key]) => key).sort()).toEqual([
      'ai.enabled', 'ai.knowledge', 'chat.enabled', 'integrations.enabled', 'integrations.sites', 'meetings.enabled', 'payments.buy_links', 'payments.enabled', 'tasks.enabled',
    ])
    expect(entries.filter(([, value]) => value === null).map(([key]) => key).sort()).toEqual([
      'ai.messages.monthly', 'ai.output_tokens.per_run', 'ai.tokens.monthly', 'ai.tool_calls.per_run', 'storage.limit_mb', 'users.limit',
    ])
    expect(Object.fromEntries(entries.filter(([, value]) => typeof value === 'number'))).toEqual({
      'branches.extra_limit': 0, 'ai.assist.monthly': 100, 'ai.balance.granted': 0, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0,
      'inbox.channels': 0, 'inbox.messages_out': 0, 'inbox.campaign_recipients': 0, 'projects.max_projects': 0, 'telephony.extensions': 0,
    })
    // Everything the catalog names and the core tier does not open is closed, boolean or limit alike.
    expect(entries.filter(([, value]) => value === false).map(([key]) => key)).toContain('hr.payroll')
    expect(entries.filter(([, value]) => value === false).map(([key]) => key)).toContain('helpdesk.enabled')
    expect(entries.length).toBe(72)
  })
  it('opens exactly the bought application over the whole release module list', () => {
    const policy = deriveSharedPolicy(release, 'people')
    expect(policy.modules).toHaveLength(25)
    expect(policy.features['branches.extra_limit']).toBe(0)
    expect(policy.features).not.toHaveProperty(['hr.leave'])
    expect(policy.features).not.toHaveProperty(['hr.custody'])
    expect(policy.features['hr.payroll']).toBe(true)
    expect(policy.features['pmo.enabled']).toBe(false)
    expect(policy.features['crm.import']).toBe(false)
    expect(policy.features['inbox.channels']).toBe(0)
    expect(policy.features['telephony.extensions']).toBe(0)
  })
  it('rejects a malformed four-part descriptor as catalog_invalid', () => {
    const bad = { ...release, tiers: [{ id: 'core', modules: [], features: ['limit:users.limit:1:2'] }] }
    expect(() => deriveSharedPolicy(bad, 'core')).toThrow('catalog_invalid')
  })
  it('rejects cases the Python gate rejects (parity)', () => {
    const tierOf = (features: string[]) => ({ id: 'core', modules: [], features })
    // Duplicate core keys would overwrite silently otherwise.
    const duplicate = tierOf(['limit:users.limit:5', 'limit:users.limit:7'])
    expect(() => deriveFeatures({ ...release, tiers: [duplicate] }, duplicate)).toThrow('catalog_invalid')
    // Schema-1 bytes never carry numeric ceilings.
    const legacyCeiling = tierOf(['limit:users.limit:5'])
    expect(() => deriveFeatures({ ...release, schema_version: 1, tiers: [legacyCeiling] }, legacyCeiling)).toThrow('catalog_invalid')
    // Unknown schema versions refuse outright.
    expect(() => deriveFeatures({ ...release, schema_version: 4 }, release.tiers[0])).toThrow('catalog_invalid')
    // Schema-2 core must declare both required platform limits.
    const missingStorage = tierOf(['limit:users.limit:5'])
    expect(() => deriveFeatures({ ...release, schema_version: 2, tiers: [missingStorage] }, missingStorage)).toThrow('catalog_invalid')
    // The required limits are limits, never booleans.
    const booleanUsers = tierOf(['boolean:users.limit', 'limit:storage.limit_mb'])
    expect(() => deriveFeatures({ ...release, schema_version: 2, tiers: [booleanUsers] }, booleanUsers)).toThrow('catalog_invalid')
  })
})

describe('schema-3 release-complete policies through every control-plane derivation', () => {
  const v3 = JSON.parse(readFileSync(join(root, 'deploy/catalog/fixtures/release_features.json'), 'utf8')).cases[0].catalog
  it('shared onboarding installs the whole release and closes the other apps', () => {
    const policy = deriveSharedPolicy(v3, 'people')
    expect(policy.modules).toEqual(['liwan_core', 'liwan_platform', 'liwan_api', 'liwan_pmo', 'liwan_meetings', 'liwan_hr'])
    expect(policy.features).toEqual({ 'users.limit': null, 'storage.limit_mb': null, 'branches.extra_limit': 0, 'pmo.enabled': false, 'meetings.enabled': false, 'projects.max_projects': 0, 'hr.enabled': true })
  })
  it('a schema-2 catalog stays base plus tier modules', () => {
    expect(deriveSharedPolicy({ ...read('platform_v5.json'), schema_version: 2 }, 'people').modules)
      .toEqual(['liwan_core', 'liwan_platform', 'liwan_api', 'liwan_documents', 'liwan_operations', 'liwan_hr'])
  })
})
