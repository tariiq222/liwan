import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution, catalogDigest } from '../commercial/catalog.js'
import { CommercialError, LimitChoiceError } from '../commercial/entitlements.js'
import { compilePlanEntitlements } from '../commercial/plan-entitlements.js'
import { admitsRequiredAdmin, bundleCreateSchema, customerTermsRevisionSchema, INT4_MAX, MAX_ENTITLEMENT_LIMIT, planCreateSchema, planEditSchema, planRevisionSchema } from '../commercial/schemas.js'
import type { BundleRevision, CatalogRelease, PlanRevision } from '../commercial/types.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
/** The catalog's non-derived AI limits: a plan must carry every one of them. */
const AI_PLAN_LIMITS = { 'ai.messages.monthly': 500, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100, 'ai.tool_calls.per_run': 8, 'ai.output_tokens.per_run': 2000 }
// The release policy of the fixture composition when projects and people are bought: the plan quantities override the
// metered limits, every other key is the catalog's own value.
const RELEASE_FEATURES = {
  'users.limit': 20, 'storage.limit_mb': 0, 'branches.extra_limit': 8,
  'tasks.enabled': true, 'chat.enabled': true, 'meetings.enabled': true, 'ai.enabled': true, 'ai.knowledge': true,
  'ai.messages.monthly': 500, 'ai.tool_calls.per_run': 8, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100,
  'ai.output_tokens.per_run': 2000, 'ai.balance.granted': 0, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0,
  'payments.enabled': true, 'payments.buy_links': true, 'integrations.enabled': true, 'integrations.sites': true,
  'pmo.enabled': true, 'pmo.change_control': true, 'pmo.baselines': true, 'pmo.evm': true, 'projects.max_projects': 1,
  'hr.enabled': true, 'hr.recruitment': true, 'hr.shifts': true, 'hr.onboarding': true, 'hr.offboarding': true,
  'hr.assets': true, 'hr.warnings': true, 'hr.insurance': true, 'hr.payroll': true, 'hr.expenses': true,
}
// The compiler fixture is the release catalog itself, narrowed to the core, projects and people applications so a
// bundle may select either sold one. These tests are about the compiler; what release 1 sells is covered by the
// `commercial-release1-*` suites.
const release = JSON.parse(readFileSync(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))
const solution = { ...release, tiers: release.tiers.filter((tier: { id: string }) => ['core', 'projects', 'people'].includes(tier.id)) }
function fixture() {
  const release: CatalogRelease = { id: id(1), version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), applications: catalogApplicationsFromSolution(solution, 'v1') }
  const bundle = (n: number, app: string, keys: string[], limits = {}): BundleRevision => ({ id: id(n), bundle_id: id(n + 20), version: 1, edit_revision: 1, name: app, description: app, audience: { kind: 'public' }, status: 'published', available: true, catalog_release_id: release.id, selections: [{ app_id: app, feature_keys: keys }], domain_limits: limits, prices: [] })
  const bundles = [bundle(2, 'projects', ['pmo.enabled'], { 'projects.max_projects': 0 }), bundle(3, 'people', ['hr.enabled'])]
  const plan: PlanRevision = { id: id(4), plan_id: id(5), version: 1, edit_revision: 1, name: 'Plan', status: 'published', available: true, audience: { kind: 'public' }, term_months: 12, prices: [], platform_limits: AI_PLAN_LIMITS, included_bundle_revision_ids: [], optional_bundle_revision_ids: bundles.map(b => b.id), included_extra_branches: 1, extra_branch_prices: [], extra_branches_limit: 8, included_users: 20, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [], storage_prices: [], policy_revision_id: id(6), currency: 'SAR', trial_days: 0, grace_days: 0, auto_suspend: false, auto_renew_allowed: false }
  return { release, plan, bundles, terms: null, quantities: { users: 20, storage_mb: 0 } }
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
  it('installs the whole release, keeps 0/null, and overrides only explicit domain limits', () => {
    const input = fixture()
    const result = compilePlanEntitlements({ ...input, terms: { id: id(9), customer_id: id(10), reason: 'Special terms', limits: { 'projects.max_projects': 1 } } })
    expect(result.modules).toEqual(['liwan_ai', 'liwan_api', 'liwan_chat', 'liwan_core', 'liwan_documents', 'liwan_hr', 'liwan_integrations_sa', 'liwan_meetings', 'liwan_operations', 'liwan_payments', 'liwan_platform', 'liwan_pmo', 'liwan_tasks'])
    expect(result.features).toEqual(RELEASE_FEATURES)
    expect(result.compiler_version).toBe('commercial-compiler/5')
    expect(input.quantities.users).toBe(20)
  })
  it('closes every application the plan leaves out (booleans false, limits 0)', () => {
    const input = fixture()
    input.plan.optional_bundle_revision_ids = [input.bundles[1]!.id]
    const result = compilePlanEntitlements({ ...input, bundles: [input.bundles[1]!] })
    expect(result.features).toEqual({ ...RELEASE_FEATURES, 'pmo.enabled': false, 'pmo.change_control': false, 'pmo.baselines': false, 'pmo.evm': false, 'projects.max_projects': 0 })
    expect(result.modules).toEqual(compilePlanEntitlements(fixture()).modules)
  })
  it('keeps the catalog value for an included application limit no bundle sets', () => {
    const input = fixture()
    input.bundles[0]!.domain_limits = {}
    expect(compilePlanEntitlements(input).features['projects.max_projects']).toBeNull()
  })
  it('opens every selectable boolean of a selected application', () => {
    const input = fixture()
    input.bundles[0]!.selections[0]!.feature_keys = ['pmo.enabled']
    expect(compilePlanEntitlements(input).features['pmo.baselines']).toBe(true)
  })
  it('is deterministic across bundle, selection, feature and object-key ordering', () => {
    const input = fixture()
    const first = compilePlanEntitlements(input)
    const other = structuredClone(input)
    other.bundles.reverse(); other.bundles.forEach(b => b.selections.reverse().forEach(s => s.feature_keys.reverse()))
    other.release.applications.reverse()
    expect(compilePlanEntitlements(other).digest).toBe(first.digest)
    expect(catalogDigest(other.release)).toBe(catalogDigest(input.release))
    expect(first.digest).toMatch(/^[a-f0-9]{64}$/)
  })
  it.each(['missing', 'users.limit'])('rejects an unsupported/nonselectable feature %s', key => {
    const input = fixture(); input.bundles[0].selections[0].feature_keys = [key]
    expect(() => compilePlanEntitlements(input)).toThrow('feature_not_selectable')
  })
  it('rejects selecting the always-included core as a bundle app', () => {
    const input = fixture(); input.bundles[0].selections = [{ app_id: 'core', feature_keys: [] }]
    expect(() => compilePlanEntitlements(input)).toThrow('app_not_selectable')
  })
  it('rejects missing app dependencies, feature dependencies, conflicts and cycles', () => {
    let input = fixture(); input.release.applications.find(a => a.id === 'projects')!.requires_apps = ['messaging']
    expect(() => compilePlanEntitlements(input)).toThrow('dependency_missing')
    input = fixture(); input.release.applications.find(a => a.id === 'projects')!.features[0].requires = ['finance.enabled']
    expect(() => compilePlanEntitlements(input)).toThrow('dependency_missing')
    input = fixture(); input.release.applications.find(a => a.id === 'projects')!.conflicts_with_apps = ['people']
    expect(() => compilePlanEntitlements(input)).toThrow('app_conflict')
    input = fixture(); input.release.applications.find(a => a.id === 'projects')!.requires_apps = ['people']; input.release.applications.find(a => a.id === 'people')!.requires_apps = ['projects']
    expect(() => compilePlanEntitlements(input)).toThrow('dependency_cycle')
  })
  it('rejects inconsistent releases, disallowed bundles and missing included bundles', () => {
    let input = fixture(); input.bundles[0].catalog_release_id = id(99)
    expect(() => compilePlanEntitlements(input)).toThrow('catalog_release_mismatch')
    input = fixture(); input.plan.optional_bundle_revision_ids = []
    expect(() => compilePlanEntitlements(input)).toThrow('bundle_not_allowed')
    input = fixture(); input.plan.included_bundle_revision_ids = [id(99)]
    expect(() => compilePlanEntitlements(input)).toThrow('bundle_missing')
  })
  it('rejects conflicting domain limits even with customer terms; allows identical limits', () => {
    const input = fixture(); input.bundles[1].domain_limits = { 'projects.max_projects': null }
    expect(() => compilePlanEntitlements(input)).toThrow('ambiguous_limit')
    input.bundles[1].domain_limits = { 'projects.max_projects': 0 }
    expect(compilePlanEntitlements(input).features['projects.max_projects']).toBe(0)
  })
  it('rejects platform capacities in bundles and unknown capacities', () => {
    const input = fixture(); input.bundles[0].domain_limits = { 'users.limit': 2 }
    expect(() => compilePlanEntitlements(input)).toThrow('invalid_limit_scope')
    input.bundles[0].domain_limits = { 'unknown.limit': 2 }
    expect(() => compilePlanEntitlements(input)).toThrow('limit_not_supported')
  })
  it('exposes structured error codes and field', () => {
    const error = new CommercialError('dependency_missing', 'selections')
    expect(error.code).toBe('dependency_missing'); expect(error.field).toBe('selections')
  })
  it('refuses a plan that leaves a non-derived platform limit unset, and allows an explicit null', () => {
    const input = fixture()
    input.release.applications.find(a => !a.selectable)!.features.push({ key: 'core.capacity', kind: 'limit', selectable: false, requires: [], enforcement_refs: ['probe'] })
    expect(() => compilePlanEntitlements(input)).toThrowError(expect.objectContaining({ code: 'platform_limit_missing', field: 'platform_limits' }))
    input.plan.platform_limits = { ...AI_PLAN_LIMITS, 'core.capacity': null }
    expect(compilePlanEntitlements(input).features['core.capacity']).toBeNull()
  })
  it('refuses a chosen quantity that cannot admit the required customer administrator', () => {
    expect(() => compilePlanEntitlements({ ...fixture(), quantities: { users: 0, storage_mb: 0 } }))
      .toThrowError(expect.objectContaining({ code: 'users_limit_admin_required', field: 'quantities' }))
  })
  it('bounds plan numbers by the integer columns and by what a workspace accepts', () => {
    const { plan } = fixture()
    const { id: _i, plan_id: _p, version: _v, edit_revision: _e, status: _s, available: _a, ...fields } = plan
    const parsed = (over: Record<string, unknown>) => planCreateSchema.safeParse({ ...fields, ...over })
    // subscription_effect.validate_features takes 0..1,000,000,000 per feature, so no plan, bundle or terms limit may exceed it.
    expect(parsed({ platform_limits: { 'tasks.limit': MAX_ENTITLEMENT_LIMIT } }).success).toBe(true)
    expect(parsed({ platform_limits: { 'tasks.limit': MAX_ENTITLEMENT_LIMIT + 1 } }).success).toBe(false)
    for (const field of ['included_users', 'included_storage_mb', 'included_extra_branches', 'extra_branches_limit']) {
      expect(parsed({ [field]: MAX_ENTITLEMENT_LIMIT }).success, field).toBe(true)
      expect(parsed({ [field]: INT4_MAX + 1 }).success, field).toBe(false)
    }
    expect(planEditSchema.safeParse({ ...fields, edit_revision: INT4_MAX + 1, reason: 'Check' }).success).toBe(false)
    expect(bundleCreateSchema.safeParse({ name: 'b', description: 'd', audience: { kind: 'public' }, catalog_release_id: id(1), selections: [], domain_limits: { 'crm.contacts': MAX_ENTITLEMENT_LIMIT + 1 }, prices: [] }).success).toBe(false)
  })
  it('refuses a terms revision that overrides the chosen metered capacity', () => {
    const terms = (limits: Record<string, number | null>) => ({ id: id(9), customer_id: id(10), reason: 'Special terms', limits })
    expect(() => compilePlanEntitlements({ ...fixture(), terms: terms({ 'users.limit': 1 }) }))
      .toThrowError(expect.objectContaining({ code: 'platform_limit_derived', field: 'limits' }))
    expect(() => compilePlanEntitlements({ ...fixture(), terms: terms({ 'storage.limit_mb': 1024 }) }))
      .toThrowError(expect.objectContaining({ code: 'platform_limit_derived', field: 'limits' }))
  })
  it('shares one users.limit floor across the plan input', () => {
    expect([null, 1, 25].map(admitsRequiredAdmin)).toEqual([true, true, true])
    expect([0, -1, 1.5, undefined, '1'].map(admitsRequiredAdmin)).toEqual([false, false, false, false, false])
    const { plan } = fixture()
    const { id: _i, plan_id: _p, version: _v, edit_revision: _e, status: _s, available: _a, ...fields } = plan
    const planInput = (limit: number | null) => ({ ...fields, platform_limits: { 'users.limit': limit, 'storage.limit_mb': null } })
    expect(planCreateSchema.safeParse(planInput(1)).success).toBe(true)
    // A6/A8: unlimited is above the release cap, so `users.limit: null` is no longer an accepted plan limit.
    expect(planCreateSchema.safeParse(planInput(null)).success).toBe(false)
    expect(planCreateSchema.safeParse(planInput(100)).success).toBe(true)
    expect(planCreateSchema.safeParse(planInput(101)).success).toBe(false)
    const refused = planCreateSchema.safeParse(planInput(0))
    expect(refused.success).toBe(false)
    expect(refused.error?.issues[0]?.path).toEqual(['platform_limits', 'users.limit'])
    const terms = (limits: Record<string, number | null>) => ({ id: id(9), customer_id: 'cust', reason: 'Special terms', limits })
    expect(customerTermsRevisionSchema.safeParse(terms({ 'users.limit': 1 })).success).toBe(false)
    expect(customerTermsRevisionSchema.safeParse(terms({ 'storage.limit_mb': 1024 })).success).toBe(false)
    expect(customerTermsRevisionSchema.safeParse(terms({ 'projects.max_projects': 1 })).success).toBe(true)
    expect(planRevisionSchema.safeParse({ ...plan, platform_limits: { 'users.limit': 0, 'storage.limit_mb': null } }).success).toBe(false)
  })
  it('opens a non-selectable boolean of a core or included application', () => {
    const input = fixture()
    const core = input.release.applications.find(a => !a.selectable)!
    core.features.push({ ...core.features[0]!, key: 'core.always', kind: 'boolean', selectable: false, ceiling: undefined })
    expect(compilePlanEntitlements(input).features['core.always']).toBe(true)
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
  const release: CatalogRelease = { id: id(1), version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), applications: catalogApplicationsFromSolution(solution, 'v1') }
  const bundle = (n: number, app: string): BundleRevision => ({ id: id(n), bundle_id: id(n + 20), version: 1, edit_revision: 1, name: app, description: app, audience: { kind: 'public' }, status: 'published', available: true, catalog_release_id: release.id, selections: [{ app_id: app, feature_keys: [] }], domain_limits: {}, prices: [] })
  const plan: PlanRevision = { id: id(4), plan_id: id(5), version: 1, edit_revision: 1, name: 'Plan', status: 'published', available: true, audience: { kind: 'public' }, term_months: 12, prices: [], platform_limits: AI_PLAN_LIMITS, included_bundle_revision_ids: [], optional_bundle_revision_ids: [id(2), id(3)], included_extra_branches: 1, extra_branch_prices: [], extra_branches_limit: 8, included_users: 20, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [], storage_prices: [], policy_revision_id: id(6), currency: 'SAR', trial_days: 0, grace_days: 0, auto_suspend: false, auto_renew_allowed: false }
  it('grants the HR base and all nine modules when the people application is selected', () => {
    const snap = compilePlanEntitlements({ release, plan, bundles: [bundle(3, 'people')], terms: null, quantities: { users: 20, storage_mb: 0 } })
    for (const k of ['hr.enabled', 'hr.recruitment', 'hr.shifts', 'hr.onboarding', 'hr.offboarding', 'hr.assets', 'hr.warnings', 'hr.insurance', 'hr.payroll', 'hr.expenses'])
      expect(snap.features[k]).toBe(true)
  })
  it('does not grant a feature of an application that was not selected', () => {
    const snap = compilePlanEntitlements({ release, plan, bundles: [bundle(3, 'people')], terms: null, quantities: { users: 20, storage_mb: 0 } })
    expect(snap.features['pmo.enabled']).toBe(false)
    expect(snap.features['finance.enabled']).toBeUndefined()
  })
})

describe('entitlement metered limits', () => {
  it('writes the chosen quantities into the platform limits', () => {
    const input = fixture()
    const snap = compilePlanEntitlements({ ...input, quantities: { users: 10, storage_mb: 20480 } })
    expect(snap.features['users.limit']).toBe(10)
    expect(snap.features['storage.limit_mb']).toBe(20480)
  })
  it('refuses a plan that still carries a users limit', () => {
    const input = fixture()
    input.plan.platform_limits = { 'users.limit': 10 }
    expect(() => compilePlanEntitlements({ ...input, quantities: { users: 10, storage_mb: 20480 } }))
      .toThrowError(expect.objectContaining({ code: 'platform_limit_derived', field: 'platform_limits' }))
  })
})

describe('limit refusals', () => {
  it('names the code, the field and what is at fault', () => {
    const refusal = new LimitChoiceError('limit_derived', { app: 'inbox', feature: 'users.limit' })
    expect(refusal).toBeInstanceOf(CommercialError)
    expect(refusal).toMatchObject({ name: 'LimitChoiceError', code: 'limit_derived', field: 'limits', fault: { app: 'inbox', feature: 'users.limit' } })
  })
})
