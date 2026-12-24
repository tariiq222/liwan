import { createHash } from 'node:crypto'
import { canonicalJson } from './calendar.js'
import { AI_ENTITLEMENT_KEYS } from './ai-topup.js'
import { admitsRequiredAdmin, USERS_LIMIT_KEY, usersWithinCap } from './schemas.js'
import { CommercialError } from './types.js'
import type { CapacityMap, CatalogApplication, CatalogRelease, EntitlementSnapshot } from './types.js'

export { CommercialError }
/** /2: modules are the whole release (every application is installed in every tenant) and
 * features carry every key of every release application (spec 3.6, rulings E2/E3/E6). /5:
 * an entitlement follows the latest published release for the applications its
 * subscription already owns, so an entitlement compiled against an older release (or an
 * older compiler) is recomputed and re-delivered. */
export const COMPILER_VERSION = 'commercial-compiler/5'

/**
 * Whether a customer may buy this application: only a tier that says so. A catalog that predates the flag declares
 * nothing, so it sells nothing — the control plane refuses to publish such a catalog at all, and this is the second
 * line of the same rule rather than a compatibility path.
 */
export function isSellable(app: Pick<CatalogApplication, 'selectable' | 'sellable'>): boolean {
  return app.sellable === true
}

/** Limits no input may set: the compiler derives them from the quantities, or the control plane delivers them from its
 * ledger (ai-topup.ts). */
export const DERIVED_LIMIT_KEYS: ReadonlySet<string> = new Set([USERS_LIMIT_KEY, 'storage.limit_mb', 'branches.extra_limit', ...AI_ENTITLEMENT_KEYS])

/** The limit keys a compile accepts: the platform's own (the core applications') and those of the chosen applications. */
export function limitScopes(release: CatalogRelease, appIds: Iterable<string>): { platformKeys: Set<string>; domainKeys: Set<string> } {
  const limitKeys = (apps: CatalogApplication[]) => apps.flatMap(a => a.features.filter(f => f.kind === 'limit').map(f => f.key))
  const chosen = new Set(appIds)
  return {
    platformKeys: new Set(limitKeys(release.applications.filter(a => !a.selectable))),
    domainKeys: new Set(limitKeys(release.applications.filter(a => chosen.has(a.id)))),
  }
}

/** The one rule for a capacity quantity: a non-negative safe integer; extra branches may also be null (unlimited). */
export function assertQuantities(quantities: { users: number; storage_mb: number; extra_branches: number | null }): void {
  const counted = (v: unknown) => Number.isSafeInteger(v) && (v as number) >= 0
  if (!counted(quantities.users) || !counted(quantities.storage_mb) || (quantities.extra_branches !== null && !counted(quantities.extra_branches)))
    throw new CommercialError('invalid_quantity', 'quantities')
}

/**
 * What an entitlement is compiled from: the release, the applications the customer owns, what they chose and the
 * limits set explicitly. It knows nothing of how those were agreed (plans, bundles or customer terms): whoever
 * agreed them reduces them to this. Error fields keep the names callers already surface (`selections`, `quantities`).
 */
export type EntitlementInput = {
  release: CatalogRelease
  /** Ids of the applications bought, besides the core ones every release installs. */
  apps: string[]
  /** Users and storage are chosen quantities. `extra_branches` is the extra-branch limit, null for unlimited. */
  quantities: { users: number; storage_mb: number; extra_branches: number | null }
  /** Every limit that is set explicitly: each non-derived platform limit must be present, an application limit left out keeps the catalog value. */
  limits: CapacityMap
  /** Opens applications the release installs but does not sell. Only the operator's manual grant sets it; nothing a customer buys does. */
  unsold?: true
}

export function compileEntitlements(input: EntitlementInput): EntitlementSnapshot {
  const { release, quantities, limits } = input
  assertQuantities(quantities)
  const apps = new Map(release.applications.map(a => [a.id, a]))
  const coreApps = release.applications.filter(a => !a.selectable)

  const selectedApps = new Set<string>()
  const booleanFeatures = new Set<string>()
  for (const id of input.apps) {
    const app = apps.get(id)
    if (!app) throw new CommercialError('unknown_app', 'selections')
    // A tier the release installs but does not sell is granted only when the input opens unsold tiers, and a core tier
    // never is. A catalog published before the flag existed declares nothing, so it sells nothing.
    if (!(input.unsold ? app.selectable : isSellable(app))) throw new CommercialError('app_not_selectable', 'selections')
    selectedApps.add(app.id)
  }
  // Selecting an application grants every selectable boolean it owns (spec §4.2.7): the
  // customer buys the application whole, so its internal feature keys must not be a second
  // purchasing decision stored beside it.
  for (const id of selectedApps) for (const f of (apps.get(id) as CatalogApplication).features)
    if (f.kind === 'boolean' && f.selectable) booleanFeatures.add(f.key)

  // Dependency cycles across selected apps' requires graph
  const state = new Map<string, number>()
  const visit = (id: string): void => {
    if (state.get(id) === 2) return
    if (state.get(id) === 1) throw new CommercialError('dependency_cycle', 'selections')
    state.set(id, 1)
    for (const dep of apps.get(id)?.requires_apps ?? []) if (apps.has(dep)) visit(dep)
    state.set(id, 2)
  }
  for (const id of [...selectedApps].sort()) visit(id)

  const availableApps = new Set([...selectedApps, ...coreApps.map(a => a.id)])
  for (const id of selectedApps) {
    const app = apps.get(id) as CatalogApplication
    for (const dep of app.requires_apps) if (!availableApps.has(dep)) throw new CommercialError('dependency_missing', 'selections')
    for (const other of app.conflicts_with_apps) if (selectedApps.has(other)) throw new CommercialError('app_conflict', 'selections')
  }
  const knownBool = new Set([...booleanFeatures, ...coreApps.flatMap(a => a.features.filter(f => f.kind === 'boolean').map(f => f.key))])
  for (const id of selectedApps) for (const f of (apps.get(id) as CatalogApplication).features)
    if (booleanFeatures.has(f.key)) for (const r of f.requires) if (!knownBool.has(r)) throw new CommercialError('dependency_missing', 'selections')

  // Modules: the whole release. They decide nothing about access; features do.
  const modules = [...new Set([...(release.base_modules ?? []), ...release.applications.flatMap(a => a.modules)])].sort()

  // Limits. Users and storage are customer-chosen quantities, never limits to set: one source of truth.
  // The AI keys are derived too: the control plane delivers them from its ledger and vendor settings (ai-topup.ts).
  const { platformKeys, domainKeys } = limitScopes(release, selectedApps)
  for (const k of Object.keys(limits)) {
    if (DERIVED_LIMIT_KEYS.has(k)) throw new CommercialError('platform_limit_derived', 'limits')
    if (!platformKeys.has(k) && !domainKeys.has(k)) throw new CommercialError('limit_not_supported', 'limits')
  }
  // Code never invents a commercial value: every other platform limit is set by the input
  // (an explicit null means unlimited).
  for (const k of platformKeys) if (!DERIVED_LIMIT_KEYS.has(k) && !Object.hasOwn(limits, k)) throw new CommercialError('platform_limit_missing', 'limits')

  const features: Record<string, boolean | number | null> = {}
  for (const k of booleanFeatures) features[k] = true
  Object.assign(features, limits, { [USERS_LIMIT_KEY]: quantities.users, 'storage.limit_mb': quantities.storage_mb })
  // The snapshot carries the AI keys closed: the control plane overlays the live values on every delivery (deliveredEntitlement),
  // so a value frozen here could only ever be stale, and an open default (null is unlimited) must never be what a tenant gets.
  // Only a release that declares them carries them; an earlier catalog never registered the keys.
  for (const k of AI_ENTITLEMENT_KEYS) if (platformKeys.has(k)) features[k] = 0
  if (!admitsRequiredAdmin(quantities.users))
    throw new CommercialError('users_limit_admin_required', 'quantities')
  // The entitlement a tenant receives never exceeds the release cap, whatever its agreement asks for.
  if (!usersWithinCap(quantities.users)) throw new CommercialError('users_limit_exceeded', 'quantities')
  features['branches.extra_limit'] = quantities.extra_branches

  // Release-complete: every key of every application is present. A left-out application
  // is closed (booleans false, limits 0); a core or included one keeps the catalog value
  // for a limit nobody set. Odoo refuses a policy write that misses a key.
  for (const app of release.applications) for (const f of app.features) {
    if (Object.hasOwn(features, f.key)) continue
    const open = !app.selectable || selectedApps.has(app.id)
    features[f.key] = f.kind === 'boolean' ? open && !f.selectable : open ? (f.ceiling ?? null) : 0
  }

  return sealEntitlement({ catalog_release_id: release.id, modules, features })
}

/**
 * Sorts the feature map and stamps the digest. The one place a digest is made, so an entitlement a caller adjusts after
 * compiling (the free-base lock that keeps every limit as it was) is sealed exactly as a compiled one.
 */
export function sealEntitlement(input: { catalog_release_id: string; modules: string[]; features: Record<string, boolean | number | null> }): EntitlementSnapshot {
  const sorted = Object.fromEntries(Object.keys(input.features).sort().map(k => [k, input.features[k] as boolean | number | null]))
  const digest = createHash('sha256').update(canonicalJson({
    catalog_release_id: input.catalog_release_id, modules: input.modules, features: sorted, compiler_version: COMPILER_VERSION,
  })).digest('hex')
  return { catalog_release_id: input.catalog_release_id, modules: input.modules, features: sorted, compiler_version: COMPILER_VERSION, digest }
}
