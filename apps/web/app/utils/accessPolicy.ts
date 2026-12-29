import { canUse, capabilityAllowed, featureForPath, hasFeature, pathIsWrite, pathOpensReadOnly, sectionOpen } from '../modules/registry'
import { activeManifests, appManifests, bellSources, manifestForPath, settingsPartForPath } from '../modules/manifests'
import { appSettingsPages, settingsPageOpeningPath, settingsPages, type SettingsPage } from '../composables/nav/settingsSections'
import type { AppSection } from '../modules/types'
import { isVendorSupportSession } from './customerCapabilities'
import { normalizedPath } from './routePath'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'

/** Demo administration stays closed even while a cached profile still carries elevated capabilities. */
export function demoPageRestricted(identity: AccessIdentity, path: string): boolean {
  if (identity?.platform?.is_demo !== true) return false
  const target = normalizedPath(path).toLowerCase()
  return /^\/(?:settings|subscription)(?:\/|$)/.test(target)
    || /^\/account\/(?:settings|mobile)(?:\/|$)/.test(target)
}

/** Server capabilities gate navigation; resource authorization remains on the API. */
export type AccessIdentity = {
  /** UI deployment context captured by useMe in this request; never a server capability grant. */
  customerCommercialEnabled?: boolean
  role?: string
  /** `/me` `commercial.mode`: the tenant's own mode inside a commercial deployment. */
  commercial?: { mode: 'saas' | 'non_saas' }
  capabilities?: readonly string[]
  /** What the account holds in its home company, where the personal pages are served from. */
  home_capabilities?: readonly string[]
  modules?: readonly string[]
  /** False in a branch company; owner-level pages and actions are refused there. Absent means a branch: only an explicit `true` is the root. */
  is_root_company?: boolean
  entitlements?: Record<string, boolean | number | null>
  /** The tenant's own switches for optional sections (`<app>.<section>`); see `sectionOpen`. */
  sections?: Readonly<Record<string, boolean>>
  platform?: {
    readable_features: readonly string[]
    writable_features: readonly string[]
    state?: string
    read_only?: boolean
    is_demo?: boolean
  }
} | null | undefined
/** Authenticated LiwanOS /api/v1/me identities carry a capabilities array. Portal/legacy role-only objects do not. */
export const INTERNAL_LIWAN_ACCESS = 'liwan.internal'
/** UI predicate for the shared inbox; this is not a server capability grant. */
export const NOTIFICATION_ACCESS = 'liwan.notifications'
/**
 * The personal identity: the same account with the capabilities it holds in its home company. Only the personal pages an
 * application declares `servedFromHomeCompany` follow these; every other page, including the other `/account` pages,
 * ordinary navigation, application landings and settings, stays on the working company's capabilities.
 */
export function personalIdentity<T extends AccessIdentity>(identity: T): T {
  return identity && identity.home_capabilities ? { ...identity, capabilities: identity.home_capabilities } : identity
}
// The discovered declarations are static; mutable test overrides keep live scans.
// No identity, capability or feature grant is retained in this metadata index.
const personalPathIndexes = new WeakMap<ReturnType<typeof activeManifests>, Set<string> | null>()
function personalPathIndex(): Set<string> | null {
  const manifests = activeManifests()
  if (personalPathIndexes.has(manifests)) return personalPathIndexes.get(manifests)!
  const immutable = manifests === appManifests || manifests.every(manifest => Object.isFrozen(manifest)
    && (!manifest.personal || (Object.isFrozen(manifest.personal) && manifest.personal.every(entry => Object.isFrozen(entry)))))
  const index = immutable ? new Set(manifests.flatMap(manifest => (manifest.personal ?? [])
    .filter(entry => entry.servedFromHomeCompany === true).map(entry => entry.to))) : null
  personalPathIndexes.set(manifests, index)
  return index
}
/** A path of a personal entry that declares `servedFromHomeCompany`: the entry's own page or a page beneath it. */
export function isPersonalPath(path: string): boolean {
  const normalized = normalizedPath(path)
  const index = personalPathIndex()
  if (index) {
    let end = normalized.length
    while (true) {
      if (index.has(normalized.slice(0, end))) return true
      end = normalized.lastIndexOf('/', end - 1)
      if (end < 0) return false
      if (end === 0) return index.has('')
    }
  }
  return activeManifests().some(manifest => (manifest.personal ?? []).some(entry =>
    entry.servedFromHomeCompany === true && (normalized === entry.to || normalized.startsWith(`${entry.to}/`))))
}
export function hasCapability(identity: AccessIdentity, capability: string): boolean {
  if (capability === INTERNAL_LIWAN_ACCESS) return Array.isArray(identity?.capabilities)
  if (capability === NOTIFICATION_ACCESS) {
    return bellSources().some(source => source.capabilities.some(key => identity?.capabilities?.includes(key)))
  }
  return identity?.capabilities?.includes(capability) ?? false
}

/**
 * Whether the account is one of the customer's own people. The vendor support account administers the applications but
 * decides nothing, and the server refuses it (403 `support_cannot_decide`) whatever capability it holds.
 */
export function mayDecide(identity: AccessIdentity): boolean {
  return !isVendorSupportSession(identity)
}

/** The deployment mode already captured on this UI identity; policy evaluation needs no Nuxt context. */
export const isCustomerCommercialEnabled = (identity: AccessIdentity): boolean => identity?.customerCommercialEnabled === true
/** Whether `saasOnly` settings parts exist for this identity: a SaaS tenant of a commercial deployment (R8). */
export const showsSaasOnlyParts = (identity: AccessIdentity): boolean => isCustomerCommercialEnabled(identity) && identity?.commercial?.mode === 'saas'

type Destination = readonly [path: string, capability: string, anyCapabilities?: readonly string[], capabilityPaths?: Readonly<Record<string, string>>]
const FOUNDATION_RETURN_TO = ['/', '/account', '/search', '/notifications']
/** The destinations of a settings page's parts: a part with its own or full list page opens it, a card opens the page. */
function pageDestinations(pages: readonly SettingsPage[], commercialOn: boolean): Destination[] {
  return pages.flatMap(page => page.parts
    .filter(part => !part.saasOnly || commercialOn)
    .map((part): Destination => [part.to ?? part.within ?? page.to, part.capability, undefined, part.capabilityPaths]))
}
// Only immutable manifest/navigation metadata is shared. Identity and deployment mode are evaluated below per call.
const destinationIndexes = new WeakMap<ReturnType<typeof activeManifests>, Map<boolean, readonly Destination[]>>()
/** Application landings in rail order, then team settings, then the landings that sort after settings, the applications' settings pages, then company, integrations, messaging and system settings. */
function destinations(commercialOn: boolean): readonly Destination[] {
  const manifests = activeManifests()
  const variants = destinationIndexes.get(manifests) ?? new Map<boolean, readonly Destination[]>()
  const cached = variants.get(commercialOn)
  if (cached) return cached
  const landing = manifests.flatMap(manifest => manifest.landing ?? [])
  const pages = settingsPages()
  const settingsPage = (id: string) => pages.filter(page => page.id === id)
  const toDestination = (entry: { path: string; capability: string; anyCapabilities?: string[] }): Destination =>
    [entry.path, entry.capability, entry.anyCapabilities]
  const index: readonly Destination[] = [
    ...landing.filter(entry => !entry.late).map(toDestination),
    ...pageDestinations(settingsPage('team'), commercialOn),
    ...landing.filter(entry => entry.late).map(toDestination),
    ...pageDestinations(appSettingsPages(), commercialOn),
    ...pageDestinations(settingsPage('company'), commercialOn),
    ...pageDestinations(settingsPage('integrations'), commercialOn),
    ...pageDestinations(settingsPage('messaging'), commercialOn),
    ...pageDestinations(settingsPage('system'), commercialOn),
  ]
  variants.set(commercialOn, index)
  destinationIndexes.set(manifests, variants)
  return index
}
/**
 * A capability's own feature gate on `path`. A write capability needs its feature writable, except on a page that opens
 * read-only: there the capability only names who may open the page, so the readable feature is enough.
 */
function capabilityOpenOn(identity: AccessIdentity, capability: string, path: string | undefined, write: boolean): boolean {
  if (path && !write && pathOpensReadOnly(path)) return capabilityAllowed(identity, capability, false)
  return canUse(identity, capability, write)
}
/**
 * Whether the identity may see what a capability covers: it holds it and the capability's features are readable. A page
 * that opens read-only shows its content by this; offering a change is `canReach`, at the capability's own level.
 */
export function canView(identity: AccessIdentity, capability: string): boolean {
  return hasCapability(identity, capability) && capabilityAllowed(identity, capability, false)
}
/** A route rule's `anyFeatures`: the tenant holds at least one of them at this level, or the rule lists none. */
function anyFeatureOpen(identity: AccessIdentity, keys: readonly string[] | undefined, write: boolean): boolean {
  return !keys || keys.some(key => hasFeature(identity, key, write))
}
/** `feature` is an entry's explicit sub-feature (manifest `feature`), required on top of the capability's own gates. */
export function canReach(identity: AccessIdentity, capability: string, path?: string, feature?: string): boolean {
  if (path && demoPageRestricted(identity, path)) return false
  if (path && isPersonalPath(path)) identity = personalIdentity(identity)
  if (capability === INTERNAL_LIWAN_ACCESS && path === '/') return hasCapability(identity, capability)
  if (capability === NOTIFICATION_ACCESS) {
    return hasCapability(identity, capability) && canUse(identity, capability)
  }
  if (!hasCapability(identity, capability)) return false
  const write = path ? pathIsWrite(path) : false
  const rule = path ? ownedRouteRule(path) : undefined
  if (!sectionOpen(identity, rule?.section)) return false
  if (!anyFeatureOpen(identity, rule?.anyFeatures, write)) return false
  const capabilityFeature = rule?.capability === capability ? rule.capabilityFeature : undefined
  const pathFeature = path ? featureForPath(path) : null
  if (!moduleOpen(identity, rule?.openModule, pathFeature)) return false
  if (capabilityFeature) return hasFeature(identity, capabilityFeature, write) && hasFeature(identity, feature ?? null, write)
  if (!capabilityOpenOn(identity, capability, path, write)) return false
  return hasFeature(identity, pathFeature, write) && hasFeature(identity, feature ?? null, write)
}
/**
 * Why a path the identity cannot open is closed: the plan, not the user's permissions. The tenant's
 * feature gate (the application, an area sub-feature, or the route's capability feature) is closed
 * at the level the path needs. Null means the closure is about permissions.
 * `tenant_read_only` marks a write-only closure on a read-only tenant, `feature_not_included` any other, and
 * `section_disabled` an optional section the tenant switched off in its own settings (not a plan matter).
 */
export function planDenialCode(identity: AccessIdentity, path: string): 'feature_not_included' | 'tenant_read_only' | 'section_disabled' | null {
  if (isPersonalPath(path)) identity = personalIdentity(identity)
  const capability = requiredCapabilityForPath(path, showsSaasOnlyParts(identity))
  const rule = ownedRouteRule(path)
  const capabilityFeature = rule?.capabilityFeature
  const featuresClosed = (write: boolean) => !anyFeatureOpen(identity, rule?.anyFeatures, write)
    || [capabilityFeature ?? featureForPath(path), requiredFeatureForPath(path)].some(key => !hasFeature(identity, key ?? null, write))
  if (featuresClosed(false)) return 'feature_not_included'
  if (!sectionOpen(identity, rule?.section)) return 'section_disabled'
  // A write capability or a write page is open only while the tenant allows writes of its features.
  const writeClosed = (pathIsWrite(path) && featuresClosed(true)) || Boolean(capability && !capabilityFeature && !capabilityOpenOn(identity, capability, path, pathIsWrite(path)))
  if (writeClosed) return identity?.platform?.read_only ? 'tenant_read_only' : 'feature_not_included'
  return null
}
/** The first destination the identity may open: its own right, or one of the alternatives it declares. */
export function firstAllowedPath(identity: AccessIdentity): string {
  const opened = destinations(showsSaasOnlyParts(identity)).find(([path, capability, anyCapabilities, capabilityPaths]) => (
    (canReach(identity, capability, capabilityPaths?.[capability] ?? path)
      || (anyCapabilities ?? []).some(key => canReach(identity, key, capabilityPaths?.[key] ?? path)))
    && canReachPath(identity, path)
  ))
  return opened?.[0] ?? '/account'
}
/**
 * Where an application's rail root sends an identity that cannot open the root itself: the first landing of that
 * application it can reach. Null for any other path, or when the application offers it nothing.
 */
export function appRootFallback(identity: AccessIdentity, path: string): string | null {
  const manifest = activeManifests().find(item => item.rail.some(entry => entry.to === path))
  if (!manifest || canReachPath(identity, path)) return null
  return (manifest.landing ?? []).find(entry => (
    (canReach(identity, entry.capability, entry.path) || (entry.anyCapabilities ?? []).some(key => canReach(identity, key, entry.path)))
    && canReachPath(identity, entry.path)
  ))?.path ?? null
}
export function postLoginPath(identity: AccessIdentity, next: unknown): string {
  // An identity that is not loaded yet (right after sign-in) lands on `/`, which the route guard resolves with the real identity.
  const fallback = !identity || Array.isArray(identity.capabilities) ? '/' : firstAllowedPath(identity)
  const target = safeReturnTo(next, fallback, [...destinations(showsSaasOnlyParts(identity)).map(([path]) => path), ...FOUNDATION_RETURN_TO, ...activeManifests().flatMap(manifest => manifest.returnToPaths ?? [])])
  const pathname = new URL(target, 'http://liwan.local').pathname
  return canReachPath(identity, pathname) ? target : fallback
}
/** A route rule's `openModule`: readable, and not switched off on a tenant that may write the application. */
function moduleOpen(identity: AccessIdentity, key: string | undefined, application: string | null): boolean {
  return !key || (hasFeature(identity, key) && (hasFeature(identity, key, true) || !hasFeature(identity, application, true)))
}
/** The settings entry address: it redirects to the first reachable settings page, and every settings page lives beneath it, so it matches only itself. */
export const SETTINGS_ENTRY_PATH = '/settings'
export function isNavPathActive(path: string, target: string): boolean {
  if (target === SETTINGS_ENTRY_PATH) return path === target
  for (const manifest of activeManifests()) {
    const active = manifest.isNavActive?.(path, target)
    if (active !== undefined) return active
  }
  return path === target || path.startsWith(`${target}/`)
}
/** The rule of the manifest that claims `path` by prefix, or whose settings page contains it (a settings sub-page with a capability of its own). */
function ownedRouteRule(path: string) {
  const normalized = normalizedPath(path)
  return (manifestForPath(normalized) ?? settingsPartForPath(normalized)?.manifest)?.routeCapabilities
    ?.find(rule => rule.pattern.test(normalized) && (rule.link === undefined || rule.link === path))
}
/** The optional section the tenant switched off that owns `path`, with where its switch lives; null when the path's section is open or it has none. */
export function disabledSectionForPath(identity: AccessIdentity, path: string): AppSection | null {
  const normalized = normalizedPath(path)
  const key = ownedRouteRule(normalized)?.section
  if (!key || sectionOpen(identity, key)) return null
  return (manifestForPath(normalized) ?? settingsPartForPath(normalized)?.manifest)?.sections?.find(section => section.key === key) ?? null
}
/** The explicit sub-feature of the manifest rule that owns `path`, if it declares one. */
export function requiredFeatureForPath(path: string): string | undefined {
  return ownedRouteRule(path)?.feature
}
export function requiredCapabilityForPath(path: string, commercialOn = false): string | null {
  const normalized = normalizedPath(path)
  const owned = ownedRouteRule(normalized)
  if (owned) return owned.capability
  // Sub-pages of the branches and members parts: the part scope claims them, but they carry their own capability.
  if (/^\/settings\/team\/branches\/(new|[^/]+\/edit)$/.test(normalized)) return 'settings.company.manage'
  if (normalized === '/settings/team/members/new' || /^\/settings\/team\/members\/[^/]+\/edit$/.test(normalized)) return 'access.users.grant'
  const registered = settingsPartForPath(normalized)
  if (registered) return registered.part.capability
  if (normalized === '/') return INTERNAL_LIWAN_ACCESS
  if (normalized === '/notifications') return NOTIFICATION_ACCESS
  if (normalized === '/setup') return 'settings.company.manage'
  if (normalized === '/settings/integrations/new' || normalized === '/settings/integrations/communications/senders/new') return 'integrations.manage'
  if (normalized === '/settings/team/users/new') return 'access.users.grant'
  if (/^\/settings\/team\/users\/[^/]+\/(access|branches)$/.test(normalized)) return 'access.users.assign_roles'
  if (/^\/settings\/team\/roles\/(new|[^/]+\/edit)$/.test(normalized)) return 'access.roles.manage'
  if (/^\/settings\/messaging\/templates(\/|$)/.test(normalized)) return 'mail.templates.manage'
  const targets = destinations(commercialOn)
  const exact = targets.find(([target]) => target === normalized)
  if (exact) return exact[1]
  return targets
    .filter(([target]) => isNavPathActive(normalized, target))
    .sort((a, b) => b[0].length - a[0].length)[0]?.[1] ?? null
}
/** The cards of a settings page when `path` is that page itself: it opens for anyone who may see one of them. */
function settingsCardsOpeningPage(identity: AccessIdentity, path: string): Array<{ capability: string; path: string }> | null {
  const normalized = normalizedPath(path)
  const page = settingsPageOpeningPath(normalized)
  if (!page) return null
  const commercialOn = showsSaasOnlyParts(identity)
  const cards = page.parts.filter(part => part.to === undefined && (!part.saasOnly || commercialOn))
  return cards.length
    ? cards.flatMap(({ capability, anyCapabilities, capabilityPaths }) =>
        [capability, ...(anyCapabilities ?? [])].map(key => ({ capability: key, path: capabilityPaths?.[key] ?? normalized })),
      )
    : null
}
/**
 * Route-level gate. A path with a capability rule goes through `canReach`; a path an application
 * claims by prefix but no rule covers still needs that application's feature (never fail-open).
 */
export function canReachPath(identity: AccessIdentity, path: string): boolean {
  if (demoPageRestricted(identity, path)) return false
  const normalized = normalizedPath(path)
  if (isPersonalPath(normalized)) identity = personalIdentity(identity)
  if (manifestForPath(normalized)?.membersOnly && isVendorSupportSession(identity)) return false
  if (/^\/settings\/team\/users\/[^/]+\/branches$/.test(normalized) && !hasCapability(identity, 'access.roles.read')) return false
  // Editing a member needs the delegation keys on top of the grant the members part asks for.
  if (/^\/settings\/team\/members\/[^/]+\/edit$/.test(normalized) && !(hasCapability(identity, 'access.users.assign_roles') && hasCapability(identity, 'access.roles.read'))) return false
  // The branches page serves two rights: editing the branch access policy, and adding a branch (company administration).
  if (normalized === '/settings/team/branches') {
    return (canReach(identity, 'access.users.assign_roles', normalized) && hasCapability(identity, 'access.roles.read')) || canReach(identity, 'settings.company.manage', normalized)
  }
  // The communications page serves two rights: the senders and limits, and the message and call logs.
  if (normalized === '/settings/integrations/communications') return ['integrations.read', 'integrations.log.read'].some(key => canReach(identity, key, normalized))
  const rule = ownedRouteRule(normalized)
  const feature = requiredFeatureForPath(normalized)
  // A rule's keys are read as the server reads them (`liwan_api` `requires_capability`): with `match: 'any'` holding
  // one of the capability or its alternatives opens the route, and by default the capability and one alternative are
  // both required (CRM's create route needs read *and* work-or-assign).
  if (rule?.match === 'any') {
    return [rule.capability, ...(rule.anyCapabilities ?? [])].some(key => canReach(identity, key, normalized, feature))
      && (rule.requiredCapabilities ?? []).every(key => canReach(identity, key))
  }
  if (rule?.anyCapabilities && !rule.anyCapabilities.some(key => hasCapability(identity, key))) return false
  if (rule?.requiredCapabilities && !rule.requiredCapabilities.every(key => canReach(identity, key))) return false
  const cards = settingsCardsOpeningPage(identity, normalized)
  if (cards) return cards.some(({ capability, path: target }) => canReach(identity, capability, target))
  const capability = requiredCapabilityForPath(normalized, showsSaasOnlyParts(identity))
  if (capability) return canReach(identity, capability, normalized, feature)
  const manifest = manifestForPath(normalized)
  return !manifest || hasFeature(identity, manifest.feature, pathIsWrite(normalized))
}
