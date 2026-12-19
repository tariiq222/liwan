import { AI_ENTITLEMENT_KEYS } from './ai-topup.js'
import { assertQuantities, compileEntitlements, DERIVED_LIMIT_KEYS, isSellable, limitScopes } from './entitlements.js'
import { fitsStorageSteps } from './schemas.js'
import { CommercialError } from './types.js'
import type { BundleRevision, CapacityMap, CatalogRelease, CustomerTermsRevision, EntitlementSnapshot, PlanRevision } from './types.js'

/**
 * The only place that knows plans, bundles and customer terms. It turns them into what `compileEntitlements` takes (the
 * applications, the quantities and one limits map) and keeps every refusal they carried, with the same code and field,
 * and the same fault winning when several apply. Delete this file with the plans and bundles themselves.
 */
const LIMIT_STAGE_CODES = new Set(['platform_limit_derived', 'limit_not_supported', 'platform_limit_missing', 'users_limit_admin_required', 'users_limit_exceeded'])

export function compilePlanEntitlements(input: {
  release: CatalogRelease; plan: PlanRevision; bundles: BundleRevision[]; terms: CustomerTermsRevision | null
  quantities: { users: number; storage_mb: number }
}): EntitlementSnapshot {
  const { release, plan, bundles, terms, quantities } = input
  const extraBranches = terms?.extra_branches_limit !== undefined ? terms.extra_branches_limit : plan.extra_branches_limit
  assertQuantities({ ...quantities, extra_branches: extraBranches })
  // A6/A8: the last gate before a quantity becomes an entitlement enforces the plan's own storage steps rather than trusting
  // that every caller came through `computeQuote`. Same rule, same refusal code.
  if (Number.isInteger(plan.included_storage_mb) && quantities.storage_mb > 0
    && !fitsStorageSteps(Math.max(0, quantities.storage_mb - plan.included_storage_mb), plan))
    throw new CommercialError('storage_step_invalid', 'quantities')

  for (const b of bundles) if (b.catalog_release_id !== release.id) throw new CommercialError('catalog_release_mismatch', 'bundle_revision_ids')
  const allowed = new Set([...plan.included_bundle_revision_ids, ...plan.optional_bundle_revision_ids])
  for (const b of bundles) if (!allowed.has(b.id)) throw new CommercialError('bundle_not_allowed', 'bundle_revision_ids')
  const present = new Set(bundles.map(b => b.id))
  for (const id of plan.included_bundle_revision_ids) if (!present.has(id)) throw new CommercialError('bundle_missing', 'bundle_revision_ids')

  const appIds = selectedAppIds(release, bundles)
  const limits: CapacityMap = Object.assign({}, ...bundles.map(b => b.domain_limits), plan.platform_limits, terms?.limits)

  // The compiler checks the limits as one map. A refusal about them, or about the users, comes after the dependency checks
  // and after the faults of the plan, the bundles and the terms; so those are named here once the compile has had its say.
  let snapshot: EntitlementSnapshot | undefined
  let failure: CommercialError | undefined
  try { snapshot = compileEntitlements({ release, apps: [...appIds], quantities: { ...quantities, extra_branches: extraBranches }, limits }) }
  catch (e) {
    if (!(e instanceof CommercialError) || !LIMIT_STAGE_CODES.has(e.code)) throw e
    failure = e
  }
  assertLimitSources(release, appIds, plan, bundles, terms)
  if (failure) throw failure
  return snapshot as EntitlementSnapshot
}

/** The applications the bundles select. Stops at the first one the compiler refuses (unknown or not sold), so that refusal
 * wins over a bad feature key in a later selection, as it always did. */
function selectedAppIds(release: CatalogRelease, bundles: BundleRevision[]): Set<string> {
  const apps = new Map(release.applications.map(a => [a.id, a]))
  const ids = new Set<string>()
  for (const b of bundles) for (const sel of b.selections) {
    ids.add(sel.app_id)
    const app = apps.get(sel.app_id)
    if (!app || !isSellable(app)) return ids
    // The list is validated for shape so existing rows parse, but it is no longer the grant unit.
    for (const key of sel.feature_keys) {
      const f = app.features.find(x => x.key === key)
      if (!f || !f.selectable || f.kind !== 'boolean') throw new CommercialError('feature_not_selectable', 'selections')
    }
  }
  return ids
}

/** Which source a limit came from decides its refusal: a bundle's domain limit, the plan's platform limit or a terms override. */
function assertLimitSources(release: CatalogRelease, appIds: Set<string>, plan: PlanRevision, bundles: BundleRevision[], terms: CustomerTermsRevision | null): void {
  const { platformKeys, domainKeys } = limitScopes(release, appIds)
  const domain: CapacityMap = {}
  for (const b of bundles) for (const [k, v] of Object.entries(b.domain_limits)) {
    if (AI_ENTITLEMENT_KEYS.includes(k)) throw new CommercialError('platform_limit_derived', 'domain_limits')
    if (platformKeys.has(k)) throw new CommercialError('invalid_limit_scope', 'domain_limits')
    if (!domainKeys.has(k)) throw new CommercialError('limit_not_supported', 'domain_limits')
    if (k in domain && domain[k] !== v) throw new CommercialError('ambiguous_limit', 'domain_limits')
    domain[k] = v
  }
  for (const k of Object.keys(plan.platform_limits)) {
    if (DERIVED_LIMIT_KEYS.has(k)) throw new CommercialError('platform_limit_derived', 'platform_limits')
    if (!platformKeys.has(k)) throw new CommercialError('limit_not_supported', 'platform_limits')
  }
  for (const k of platformKeys) if (!DERIVED_LIMIT_KEYS.has(k) && !Object.hasOwn(plan.platform_limits, k)) throw new CommercialError('platform_limit_missing', 'platform_limits')
  for (const k of Object.keys(terms?.limits ?? {})) {
    // Capacity is the customer's chosen quantity, changed only by a new subscription quote;
    // a terms revision may not grant or remove users/storage outside that agreement.
    if (DERIVED_LIMIT_KEYS.has(k)) throw new CommercialError('platform_limit_derived', 'limits')
    if (!platformKeys.has(k) && !domainKeys.has(k)) throw new CommercialError('limit_not_supported', 'limits')
  }
}
