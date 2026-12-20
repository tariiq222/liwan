import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution, catalogDigest } from '../commercial/catalog.js'
import { CommercialError, compileEntitlements, type EntitlementInput } from '../commercial/entitlements.js'
import { admitsRequiredAdmin, capacityMapSchema, MAX_ENTITLEMENT_LIMIT } from '../commercial/schemas.js'
import type { CatalogRelease } from '../commercial/types.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
/** The catalog's non-derived AI limits: an input must set every one of them. */
const AI_LIMITS = { 'ai.messages.monthly': 500, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100, 'ai.tool_calls.per_run': 8, 'ai.output_tokens.per_run': 2000 }
// The release policy of the fixture composition when projects and people are bought: the chosen quantities are the
// metered limits, every other key is the catalog's own value.
const RELEASE_FEATURES = {
  'users.limit': 20, 'storage.limit_mb': 0, 'branches.extra_limit': 8,
  'tasks.enabled': true, 'chat.enabled': true, 'meetings.enabled': true, 'ai.enabled': true, 'ai.knowledge': true,
  'ai.messages.monthly': 500, 'ai.tool_calls.per_run': 8, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100,
  'ai.output_tokens.per_run': 2000, 'ai.balance.granted': 0, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0,
  'payments.enabled': true, 'integrations.enabled': true,
  'pmo.enabled': true, 'pmo.change_control': true, 'pmo.baselines': true, 'pmo.evm': true, 'projects.max_projects': 1,
  'hr.enabled': true, 'hr.recruitment': true, 'hr.shifts': true, 'hr.onboarding': true, 'hr.offboarding': true,
  'hr.assets': true, 'hr.warnings': true, 'hr.insurance': true, 'hr.payroll': true, 'hr.expenses': true, 'hr.custody': true,
}
// The compiler fixture is the release catalog itself, narrowed to the core, projects and people applications so an
// input may take either sold one. These tests are about the compiler; what release 1 sells is covered by the
// `commercial-release1-*` suites.
const release = JSON.parse(readFileSync(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))
const solution = { ...release, tiers: release.tiers.filter((tier: { id: string }) => ['core', 'projects', 'people'].includes(tier.id)) }
function fixture(): EntitlementInput {
  const release: CatalogRelease = { id: id(1), version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), applications: catalogApplicationsFromSolution(solution, 'v1') }
  return { release, apps: ['projects', 'people'], quantities: { users: 20, storage_mb: 0, extra_branches: 8 }, limits: { ...AI_LIMITS, 'projects.max_projects': 0 } }
}

describe('commercial catalog and entitlement compiler', () => {
  it('maps the checked-in composition into bilingual applications with enforcement refs', () => {
    const apps = fixture().release.applications
    expect(apps.map(a => a.id)).toEqual(['core', 'projects', 'people'])
    expect(apps[0].name_ar).toBe('المنصة')
    expect(apps[1].modules).toEqual(['liwan_pmo'])
    expect(apps[1].features.map(f => f.key)).toEqual(['pmo.enabled', 'pmo.change_control', 'pmo.baselines', 'pmo.evm', 'projects.max_projects'])
    for (const feature of apps.flatMap(a => a.features).filter(f => f.key.endsWith('.enabled'))) {
      expect(feature.enforcement_refs, feature.key).not.toHaveLength(0)
    }
    expect(apps[0].features.every(f => !f.selectable)).toBe(true)
  })
  it('installs the whole release, keeps 0/null, and sets only explicit application limits', () => {
    const input = fixture()
    const result = compileEntitlements({ ...input, limits: { ...input.limits, 'projects.max_projects': 1 } })
    expect(result.modules).toEqual(['liwan_ai', 'liwan_api', 'liwan_chat', 'liwan_core', 'liwan_documents', 'liwan_hr', 'liwan_integrations_sa', 'liwan_meetings', 'liwan_operations', 'liwan_payments', 'liwan_platform', 'liwan_pmo', 'liwan_tasks'])
    expect(result.features).toEqual(RELEASE_FEATURES)
    expect(result.compiler_version).toBe('commercial-compiler/5')
    expect(input.quantities.users).toBe(20)
  })
  it('closes every application left out (booleans false, limits 0)', () => {
    const input = fixture()
    const result = compileEntitlements({ ...input, apps: ['people'], limits: AI_LIMITS })
    expect(result.features).toEqual({ ...RELEASE_FEATURES, 'pmo.enabled': false, 'pmo.change_control': false, 'pmo.baselines': false, 'pmo.evm': false, 'projects.max_projects': 0 })
    expect(result.modules).toEqual(compileEntitlements(input).modules)
  })
  it('keeps the catalog value for an application limit nobody set', () => {
    expect(compileEntitlements({ ...fixture(), limits: AI_LIMITS }).features['projects.max_projects']).toBeNull()
  })
  it('opens every selectable boolean of a selected application', () => {
    expect(compileEntitlements(fixture()).features['pmo.baselines']).toBe(true)
  })
  it('is deterministic across application, limit and catalog ordering', () => {
    const input = fixture()
    const first = compileEntitlements(input)
    const other = structuredClone(input)
    other.apps.reverse(); other.limits = Object.fromEntries(Object.entries(other.limits).reverse())
    other.release.applications.reverse()
    expect(compileEntitlements(other).digest).toBe(first.digest)
    expect(catalogDigest(other.release)).toBe(catalogDigest(input.release))
    expect(first.digest).toMatch(/^[a-f0-9]{64}$/)
  })
  it('rejects selecting the always-included core as an application', () => {
    expect(() => compileEntitlements({ ...fixture(), apps: ['core'] })).toThrow('app_not_selectable')
  })
  it('rejects missing app dependencies, feature dependencies, conflicts and cycles', () => {
    let input = fixture(); input.release.applications.find(a => a.id === 'projects')!.requires_apps = ['messaging']
    expect(() => compileEntitlements(input)).toThrow('dependency_missing')
    input = fixture(); input.release.applications.find(a => a.id === 'projects')!.features[0].requires = ['finance.enabled']
    expect(() => compileEntitlements(input)).toThrow('dependency_missing')
    input = fixture(); input.release.applications.find(a => a.id === 'projects')!.conflicts_with_apps = ['people']
    expect(() => compileEntitlements(input)).toThrow('app_conflict')
    input = fixture(); input.release.applications.find(a => a.id === 'projects')!.requires_apps = ['people']; input.release.applications.find(a => a.id === 'people')!.requires_apps = ['projects']
    expect(() => compileEntitlements(input)).toThrow('dependency_cycle')
  })
  it('rejects a limit nothing in the release declares', () => {
    expect(() => compileEntitlements({ ...fixture(), limits: { ...AI_LIMITS, 'unknown.limit': 2 } })).toThrow('limit_not_supported')
  })
  it('exposes structured error codes and field', () => {
    const error = new CommercialError('dependency_missing', 'selections')
    expect(error.code).toBe('dependency_missing'); expect(error.field).toBe('selections')
  })
  it('refuses an input that leaves a non-derived platform limit unset, and allows an explicit null', () => {
    const input = fixture()
    input.release.applications.find(a => !a.selectable)!.features.push({ key: 'core.capacity', kind: 'limit', selectable: false, requires: [], enforcement_refs: ['probe'] })
    expect(() => compileEntitlements(input)).toThrowError(expect.objectContaining({ code: 'platform_limit_missing', field: 'limits' }))
    input.limits = { ...input.limits, 'core.capacity': null }
    expect(compileEntitlements(input).features['core.capacity']).toBeNull()
  })
  it('refuses a chosen quantity that cannot admit the required customer administrator', () => {
    expect(() => compileEntitlements({ ...fixture(), quantities: { users: 0, storage_mb: 0, extra_branches: 8 } }))
      .toThrowError(expect.objectContaining({ code: 'users_limit_admin_required', field: 'quantities' }))
  })
  it('bounds a limit by what a workspace accepts', () => {
    // subscription_effect.validate_features takes 0..1,000,000,000 per feature, so no limit may exceed it.
    expect(capacityMapSchema.safeParse({ 'tasks.limit': MAX_ENTITLEMENT_LIMIT }).success).toBe(true)
    expect(capacityMapSchema.safeParse({ 'tasks.limit': MAX_ENTITLEMENT_LIMIT + 1 }).success).toBe(false)
  })
  it('refuses a limit that overrides the chosen metered capacity', () => {
    for (const limit of [{ 'users.limit': 1 }, { 'storage.limit_mb': 1024 }] as Record<string, number>[])
      expect(() => compileEntitlements({ ...fixture(), limits: { ...AI_LIMITS, ...limit } })).toThrowError(expect.objectContaining({ code: 'platform_limit_derived', field: 'limits' }))
  })
  it('a users limit admits the required administrator', () => {
    expect([null, 1, 25].map(admitsRequiredAdmin)).toEqual([true, true, true])
    expect([0, -1, 1.5, undefined, '1'].map(admitsRequiredAdmin)).toEqual([false, false, false, false, false])
  })
  it('opens a non-selectable boolean of a core or included application', () => {
    const input = fixture()
    const core = input.release.applications.find(a => !a.selectable)!
    core.features.push({ ...core.features[0]!, key: 'core.always', kind: 'boolean', selectable: false, ceiling: undefined })
    expect(compileEntitlements(input).features['core.always']).toBe(true)
  })
  it('names an application unknown to the platform from its catalog tier', () => {
    const extended = structuredClone(release)
    extended.tiers.push({ id: 'probe', name: 'Probe', modules: ['liwan_registry_probe'], features: ['boolean:probe.enabled'] })
    const probe = catalogApplicationsFromSolution(extended, 'v1').find(a => a.id === 'probe')!
    expect([probe.name_ar, probe.name_en]).toEqual(['Probe', 'Probe'])
    expect(probe.features.map(f => [f.key, f.selectable])).toEqual([['probe.enabled', true]])
  })
})

describe('application is the grant unit', () => {
  const people = () => compileEntitlements({ ...fixture(), apps: ['people'], limits: AI_LIMITS })
  it('grants all eleven HR features when the people application is selected', () => {
    for (const k of ['hr.enabled', 'hr.recruitment', 'hr.shifts', 'hr.onboarding', 'hr.offboarding', 'hr.assets', 'hr.warnings', 'hr.insurance', 'hr.payroll', 'hr.expenses', 'hr.custody'])
      expect(people().features[k]).toBe(true)
  })
  it('does not grant a feature of an application that was not selected', () => {
    expect(people().features['pmo.enabled']).toBe(false)
    expect(people().features['finance.enabled']).toBeUndefined()
  })
})

describe('entitlement metered limits', () => {
  it('writes the chosen quantities into the platform limits', () => {
    const { features } = compileEntitlements({ ...fixture(), quantities: { users: 10, storage_mb: 20480, extra_branches: 8 } })
    expect(features['users.limit']).toBe(10)
    expect(features['storage.limit_mb']).toBe(20480)
  })
})
