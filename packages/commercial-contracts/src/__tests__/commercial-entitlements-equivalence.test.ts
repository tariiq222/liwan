import { describe, expect, it } from 'vitest'
import { CommercialError } from '../commercial/entitlements.js'
import { compilePlanEntitlements } from '../commercial/plan-entitlements.js'
import { digestCases, errorCases, type CaseInput } from './entitlement-cases.js'

/**
 * Every expected value below was computed by the compiler as it was before it stopped knowing plans, bundles and terms
 * (the original `compileEntitlements`, same fixtures), never by the current code. A digest that moves here means a
 * tenant's entitlement would be redelivered.
 */
const DIGESTS: Record<string, string> = {
  core_only: '8107f8601b6e1d8ad11b74756dc78e135497697ebeb93f08a7fb363f2a102771',
  one_paid_app: '11e166197be3ee0b39bf46f9ea99fe7194c6db44c05dfa2dafdfaaf981eddf0e',
  several_apps_with_dependencies: '113a79beed5a9c223bb09bc2482a4f0b0da6593f80492a6837ec8eedeada5dad',
  terms_overrides_with_unlimited_branches: '076fb793dc59f30afaba22ca7412f6fcece6959654eadd292317725f2d960046',
  extra_storage_small_step: '9fc212d26a61987e04e3e44ce3a9ffa4b582f1b21ab415cf09a39a1ed049e1eb',
  extra_storage_large_step: '0899e9778cc4daf9a98759a9481eb5161de7652088b4358812f99d2e61d8d960',
}
/** The refusal `code:field` of the original compiler, which fault won when several applied included. */
const REFUSALS: Record<string, string> = {
  invalid_quantity_before_storage_step: 'invalid_quantity:quantities',
  storage_step_before_bundle_mismatch: 'storage_step_invalid:quantities',
  bundle_release_mismatch: 'catalog_release_mismatch:bundle_revision_ids',
  bundle_not_allowed_before_missing: 'bundle_not_allowed:bundle_revision_ids',
  included_bundle_missing: 'bundle_missing:bundle_revision_ids',
  unknown_app: 'unknown_app:selections',
  hidden_app_not_selectable: 'app_not_selectable:selections',
  bad_feature_key_on_a_valid_app: 'feature_not_selectable:selections',
  bad_feature_key_before_a_later_unknown_app: 'feature_not_selectable:selections',
  unknown_app_before_a_later_bad_key: 'unknown_app:selections',
  dependency_missing_before_a_bad_domain_limit: 'dependency_missing:selections',
  app_conflict_before_a_bad_domain_limit: 'app_conflict:selections',
  domain_limit_scope: 'invalid_limit_scope:domain_limits',
  domain_limit_derived_ai_key: 'platform_limit_derived:domain_limits',
  domain_limit_not_supported: 'limit_not_supported:domain_limits',
  domain_limit_ambiguous: 'ambiguous_limit:domain_limits',
  domain_limit_before_users_cap: 'invalid_limit_scope:domain_limits',
  plan_limit_derived: 'platform_limit_derived:platform_limits',
  plan_limit_names_a_domain_key: 'limit_not_supported:platform_limits',
  plan_limit_names_an_unselected_domain_key: 'limit_not_supported:platform_limits',
  plan_limit_missing: 'platform_limit_missing:platform_limits',
  plan_limit_missing_before_terms_derived: 'platform_limit_missing:platform_limits',
  plan_limit_missing_filled_by_terms: 'platform_limit_missing:platform_limits',
  terms_limit_derived: 'platform_limit_derived:limits',
  terms_limit_derived_before_users_cap: 'platform_limit_derived:limits',
  terms_limit_not_supported: 'limit_not_supported:limits',
  users_limit_admin_required: 'users_limit_admin_required:quantities',
  users_limit_exceeded: 'users_limit_exceeded:quantities',
  dependency_missing_before_users_cap: 'dependency_missing:selections',
}

const refusal = (input: CaseInput) => {
  try { compilePlanEntitlements(input) } catch (e) { if (e instanceof CommercialError) return `${e.code}:${e.field ?? ''}`; throw e }
  throw new Error('compiled')
}

describe('plan compile keeps the original compiler result', () => {
  it('covers every case', () => {
    expect(Object.keys(DIGESTS).sort()).toEqual(Object.keys(digestCases).sort())
    expect(Object.keys(REFUSALS).sort()).toEqual(Object.keys(errorCases).sort())
  })
  it.each(Object.keys(DIGESTS))('seals the same digest: %s', name => {
    expect(compilePlanEntitlements(digestCases[name]!).digest).toBe(DIGESTS[name])
  })
  it('refuses extra branches no plan or terms revision may carry', () => {
    const bad = (extra_branches_limit: unknown) => refusal({ ...digestCases.core_only!, plan: { ...digestCases.core_only!.plan, extra_branches_limit: extra_branches_limit as number } })
    expect(bad(Number.NaN)).toBe('invalid_quantity:quantities')
    expect(bad(undefined)).toBe('invalid_quantity:quantities')
    expect(bad(-1)).toBe('invalid_quantity:quantities')
    expect(refusal({ ...digestCases.core_only!, terms: { ...digestCases.terms_overrides_with_unlimited_branches!.terms!, extra_branches_limit: 1.5 } })).toBe('invalid_quantity:quantities')
  })
  it.each(Object.keys(REFUSALS))('refuses with the same code and field: %s', name => {
    expect(refusal(errorCases[name]!)).toBe(REFUSALS[name])
  })
})
