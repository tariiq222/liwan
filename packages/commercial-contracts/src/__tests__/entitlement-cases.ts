import type { BundleRevision, CatalogRelease, CustomerTermsRevision, PlanRevision } from '../commercial/types.js'

/**
 * A hand-built release and the plan/bundle/terms inputs the equivalence suite compiles. Self-contained on purpose: the
 * digests it expects must not move when the checked-in catalog does.
 */
export const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const feat = (key: string, kind: 'boolean' | 'limit', selectable: boolean, extra: { requires?: string[]; ceiling?: number } = {}) =>
  ({ key, kind, selectable, requires: extra.requires ?? [], enforcement_refs: [], ...(extra.ceiling !== undefined ? { ceiling: extra.ceiling } : {}) })
const app = (appId: string, over: Record<string, unknown>) =>
  ({ id: appId, name_ar: appId, name_en: appId, modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true, sellable: true, features: [], ...over })

export const release = {
  id: id(1), version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), base_modules: ['liwan_base'],
  applications: [
    app('core', { selectable: false, sellable: undefined, modules: ['liwan_core', 'liwan_api'], features: [
      feat('users.limit', 'limit', false), feat('storage.limit_mb', 'limit', false), feat('branches.extra_limit', 'limit', false),
      feat('ai.balance.granted', 'limit', false), feat('ai.allowance.trial', 'limit', false), feat('ai.allowance.monthly', 'limit', false),
      feat('core.notes_limit', 'limit', false, { ceiling: 1000 }), feat('chat.enabled', 'boolean', false)] }),
    app('projects', { modules: ['liwan_pmo'], features: [
      feat('pmo.enabled', 'boolean', true), feat('pmo.evm', 'boolean', true, { requires: ['pmo.enabled'] }),
      feat('projects.max_projects', 'limit', false, { ceiling: 5 })] }),
    app('people', { modules: ['liwan_hr'], requires_apps: ['projects'], features: [
      feat('hr.enabled', 'boolean', true), feat('hr.payroll', 'boolean', true, { requires: ['hr.enabled'] }),
      feat('hr.max_employees', 'limit', false, { ceiling: 50 })] }),
    app('finance', { modules: ['liwan_finance'], requires_apps: ['people'], features: [feat('finance.enabled', 'boolean', true)] }),
    app('rival', { modules: ['liwan_rival'], conflicts_with_apps: ['projects'], features: [feat('rival.enabled', 'boolean', true)] }),
    app('hidden', { modules: ['liwan_hidden'], sellable: false, features: [feat('hidden.enabled', 'boolean', true)] }),
  ],
} as unknown as CatalogRelease

export const bundle = (n: number, appId: string, limits: Record<string, number | null> = {}, featureKeys: string[] = []): BundleRevision => ({
  id: id(n), bundle_id: id(n + 20), version: 1, edit_revision: 1, name: appId, description: appId, audience: { kind: 'public' }, status: 'published',
  available: true, catalog_release_id: release.id, selections: [{ app_id: appId, feature_keys: featureKeys }], domain_limits: limits, prices: [] })
export const bundles = {
  projects: bundle(2, 'projects', { 'projects.max_projects': 4 }), people: bundle(3, 'people', { 'hr.max_employees': 30 }), finance: bundle(4, 'finance'),
  rival: bundle(12, 'rival'),
}
export const plan = (over: Partial<PlanRevision> = {}): PlanRevision => ({
  id: id(5), plan_id: id(6), version: 1, edit_revision: 1, name: 'Plan', status: 'published', available: true, audience: { kind: 'public' }, term_months: 12,
  prices: [], platform_limits: { 'core.notes_limit': 100 }, included_bundle_revision_ids: [],
  optional_bundle_revision_ids: Object.values(bundles).map(b => b.id), included_extra_branches: 1, extra_branch_prices: [], extra_branches_limit: 3,
  included_users: 3, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400, user_prices: [],
  storage_prices: [], policy_revision_id: id(7), currency: 'SAR', trial_days: 0, grace_days: 0, auto_suspend: false, auto_renew_allowed: false, ...over })
export const terms = (over: Partial<CustomerTermsRevision> = {}): CustomerTermsRevision => ({ id: id(8), customer_id: id(9), reason: 'Special terms', ...over })

export type CaseInput = { release: CatalogRelease; plan: PlanRevision; bundles: BundleRevision[]; terms: CustomerTermsRevision | null; quantities: { users: number; storage_mb: number } }
const input = (over: Partial<CaseInput> = {}): CaseInput => ({ release, plan: plan(), bundles: [], terms: null, quantities: { users: 3, storage_mb: 0 }, ...over })

/** What a compile is expected to yield: a sealed digest, or the refusal `code:field`. */
export const digestCases: Record<string, CaseInput> = {
  core_only: input(),
  one_paid_app: input({ bundles: [bundles.projects] }),
  several_apps_with_dependencies: input({ bundles: [bundles.projects, bundles.people, bundles.finance], quantities: { users: 10, storage_mb: 10240 } }),
  terms_overrides_with_unlimited_branches: input({ bundles: [bundles.projects],
    terms: terms({ extra_branches_limit: null, limits: { 'core.notes_limit': 500, 'projects.max_projects': 9 } }) }),
  extra_storage_small_step: input({ plan: plan({ included_storage_mb: 5120 }), bundles: [bundles.projects], quantities: { users: 3, storage_mb: 5120 + 3 * 10240 } }),
  extra_storage_large_step: input({ plan: plan({ included_storage_mb: 5120 }), bundles: [bundles.projects], quantities: { users: 3, storage_mb: 5120 + 2 * 102400 } }),
}

const otherRelease = { ...release, id: id(99) }
const strayBundle = { ...bundles.projects, id: id(50) }
const twoProjects = { ...bundles.projects, id: id(51), domain_limits: { 'projects.max_projects': 7 } }
const withKeys = (b: BundleRevision, keys: string[]) => ({ ...b, selections: [{ ...b.selections[0]!, feature_keys: keys }] })
const unknownAppBundle = bundle(52, 'nowhere')
const everything = { optional_bundle_revision_ids: [...Object.values(bundles).map(b => b.id), strayBundle.id, twoProjects.id, unknownAppBundle.id, bundle(53, 'hidden').id] }
/** Inputs with one or several faults. The expected `code:field` is what the original compiler gave, so the order in which
 * faults win is part of the contract. */
export const errorCases: Record<string, CaseInput> = {
  invalid_quantity_before_storage_step: input({ plan: plan({ included_storage_mb: 5120 }), quantities: { users: -1, storage_mb: 5121 } }),
  storage_step_before_bundle_mismatch: input({ plan: plan({ included_storage_mb: 5120 }), bundles: [{ ...bundles.projects, catalog_release_id: otherRelease.id }], quantities: { users: 3, storage_mb: 5121 } }),
  bundle_release_mismatch: input({ bundles: [{ ...bundles.projects, catalog_release_id: otherRelease.id }] }),
  bundle_not_allowed_before_missing: input({ plan: plan({ included_bundle_revision_ids: [bundles.people.id], optional_bundle_revision_ids: [] }), bundles: [bundles.projects] }),
  included_bundle_missing: input({ plan: plan({ included_bundle_revision_ids: [bundles.people.id] }), bundles: [bundles.projects] }),
  unknown_app: input({ plan: plan(everything), bundles: [unknownAppBundle] }),
  hidden_app_not_selectable: input({ plan: plan(everything), bundles: [bundle(53, 'hidden')] }),
  bad_feature_key_on_a_valid_app: input({ plan: plan(everything), bundles: [withKeys(bundles.projects, ['nope'])] }),
  bad_feature_key_before_a_later_unknown_app: input({ plan: plan(everything), bundles: [withKeys(bundles.projects, ['nope']), unknownAppBundle] }),
  unknown_app_before_a_later_bad_key: input({ plan: plan(everything), bundles: [unknownAppBundle, withKeys(bundles.projects, ['nope'])] }),
  dependency_missing_before_a_bad_domain_limit: input({ bundles: [bundle(3, 'people', { 'hr.max_employees': 30, 'nope.limit': 1 })] }),
  app_conflict_before_a_bad_domain_limit: input({ bundles: [bundles.projects, bundle(12, 'rival', { 'nope.limit': 1 })] }),
  domain_limit_scope: input({ bundles: [bundle(2, 'projects', { 'core.notes_limit': 1 })] }),
  domain_limit_derived_ai_key: input({ bundles: [bundle(2, 'projects', { 'ai.balance.granted': 1 })] }),
  domain_limit_not_supported: input({ bundles: [bundle(2, 'projects', { 'hr.max_employees': 1 })] }),
  domain_limit_ambiguous: input({ plan: plan(everything), bundles: [bundles.projects, twoProjects] }),
  domain_limit_before_users_cap: input({ bundles: [bundle(2, 'projects', { 'core.notes_limit': 1 })], quantities: { users: 101, storage_mb: 0 } }),
  plan_limit_derived: input({ plan: plan({ platform_limits: { 'core.notes_limit': 1, 'users.limit': 5 } }) }),
  plan_limit_names_a_domain_key: input({ bundles: [bundles.projects], plan: plan({ platform_limits: { 'core.notes_limit': 1, 'projects.max_projects': 5 } }) }),
  plan_limit_names_an_unselected_domain_key: input({ plan: plan({ platform_limits: { 'core.notes_limit': 1, 'projects.max_projects': 5 } }) }),
  plan_limit_missing: input({ plan: plan({ platform_limits: {} }) }),
  plan_limit_missing_before_terms_derived: input({ plan: plan({ platform_limits: {} }), terms: terms({ limits: { 'users.limit': 5 } }) }),
  plan_limit_missing_filled_by_terms: input({ plan: plan({ platform_limits: {} }), terms: terms({ limits: { 'core.notes_limit': 5 } }) }),
  terms_limit_derived: input({ terms: terms({ limits: { 'users.limit': 5 } }) }),
  terms_limit_derived_before_users_cap: input({ terms: terms({ limits: { 'storage.limit_mb': 5 } }), quantities: { users: 101, storage_mb: 0 } }),
  terms_limit_not_supported: input({ terms: terms({ limits: { 'projects.max_projects': 5 } }) }),
  users_limit_admin_required: input({ quantities: { users: 0, storage_mb: 0 } }),
  users_limit_exceeded: input({ quantities: { users: 101, storage_mb: 0 } }),
  dependency_missing_before_users_cap: input({ bundles: [bundles.people], quantities: { users: 101, storage_mb: 0 } }),
}
