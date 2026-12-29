import type { RouteLocationRaw } from 'vue-router'
import type { IconTint } from '@liwan/ui/app/types/shell'
// Relative imports: the `@/` alias does not resolve for value imports under a
// plain `vitest run`, and this module is unit-tested directly.
import { canReach, canReachPath, isCustomerCommercialEnabled, mayDecide, SETTINGS_ENTRY_PATH, showsSaasOnlyParts, type AccessIdentity } from '../../utils/accessPolicy'
import { hasFeature, sectionOpen } from '../../modules/registry'
import { activeManifests, appManifests } from '../../modules/manifests'
import { normalizedPath } from '../../utils/routePath'
import { LAUNCHER_MODULE_ID } from './activeRoute'
import {
  resolveDomainLabelKey,
  settingsDomains,
  settingsPartPath,
  settingsPages,
  type SettingsDomain,
  type SettingsDomainGroup,
  type SettingsPage,
} from './settingsSections'
import type { AppIcon, AppManifest, AppSettingsPart, AppSidebarMenu } from '../../modules/types'
import { CUSTOMER_COMMERCIAL_CAPABILITIES, isRootCompanySession, sessionCustomerCapabilities } from '../../utils/customerCapabilities'
import { SETUP_PATH } from '../setup/setupSteps'

// UIcon resolves these names from the local Lucide Iconify collection. Keep
// the names in this shared model so every shell consumer renders the same icon
// without importing Vue component implementations into navigation data.
const Settings = 'i-lucide-settings'
const House = 'i-lucide-house'

/** Rail module id; applications declare theirs in their manifest, the foundation adds home and settings. */
export type NavGroup = string
export type ShellModule = string
export interface NavItem { to: string; labelKey: string; icon: AppIcon; shortcut: string; goKey?: string; group?: NavGroup; module?: ShellModule; capability: string; anyCapabilities?: string[]; capabilityPaths?: Readonly<Record<string, string>>; feature?: string; rootOnly?: boolean; saasOnly?: boolean }

/** Search-page and go-key shortcuts of the foundation settings pages, by path (unique with the applications' nav shortcuts). */
const SETTINGS_KEYS: Readonly<Record<string, { shortcut: string; goKey?: string }>> = {
  '/settings/company?tab=settings#branding': { shortcut: 'i' },
  '/settings/system?tab=settings#maintenance': { shortcut: 'u' },
  '/settings/integrations#connections': { shortcut: 'w' },
  '/settings/team/users': { shortcut: '7', goKey: 'u' },
  '/settings/team/roles': { shortcut: '8', goKey: 'r' },
  '/settings/team/access-log': { shortcut: '9' },
  '/subscription': { shortcut: 'b' },
}

const homeItem: NavItem = { to: '/', labelKey: 'nav.home', icon: House, shortcut: 'h', goKey: 'h', module: 'home', capability: 'liwan.internal' }
const setupItem: NavItem = { to: SETUP_PATH, labelKey: 'setup.title', icon: 'i-lucide-list-checks', shortcut: '', group: 'settings', module: 'settings', capability: 'settings.company.manage', rootOnly: true }

/** The parts of every settings page as nav items (palette, search and rail visibility); registered parts carry no shortcut. */
function settingsNavItems(): NavItem[] {
  return settingsPages().flatMap(page => page.parts.map((part): NavItem => {
    const to = settingsPartPath(page, part)
    const keys = SETTINGS_KEYS[to]
    return {
      to: part.navTo ?? to,
      labelKey: part.labelKey, icon: part.icon, capability: part.capability,
      ...(part.anyCapabilities ? { anyCapabilities: part.anyCapabilities } : {}),
      ...(part.capabilityPaths ? { capabilityPaths: part.capabilityPaths } : {}),
      ...(part.feature ? { feature: part.feature } : {}),
      ...(part.rootOnly ? { rootOnly: part.rootOnly } : {}),
      ...(part.saasOnly ? { saasOnly: part.saasOnly } : {}),
      shortcut: keys?.shortcut ?? '', ...(keys?.goKey ? { goKey: keys.goKey } : {}), group: 'settings', module: 'settings',
    }
  }))
}
const FOUNDATION_MODULES: ReadonlySet<string> = new Set(['home', 'settings'])

interface ShellMetadata {
  owners: Map<string, AppManifest>
  nav: NavItem[]
  modules: ShellModuleDefinition[]
}

const metadataByManifests = new WeakMap<readonly AppManifest[], ShellMetadata | null>()

/** Only static declarations are retained; mutable test overrides keep their live semantics. */
function immutableMetadata(value: unknown): boolean {
  return value === null || typeof value !== 'object'
    || (Object.isFrozen(value) && Object.values(value).every(immutableMetadata))
}

function copyNavItem(item: NavItem): NavItem {
  return {
    ...item,
    ...(item.anyCapabilities ? { anyCapabilities: [...item.anyCapabilities] } : {}),
    ...(item.capabilityPaths ? { capabilityPaths: { ...item.capabilityPaths } } : {}),
  }
}

function shellMetadata(): ShellMetadata {
  const manifests = activeManifests()
  const cached = metadataByManifests.get(manifests)
  if (cached) return cached
  // Discovered manifests have a stable lifetime by contract, even without runtime freezing.
  const reusable = cached === undefined && (manifests === appManifests || manifests.every(manifest =>
    Object.isFrozen(manifest) && immutableMetadata(manifest.rail) && immutableMetadata(manifest.nav)
    && immutableMetadata(manifest.settings),
  ))
  const owners = new Map<string, AppManifest>()
  const applications: NavItem[] = []
  for (const manifest of manifests) {
    for (const entry of manifest.rail) {
      // Match find/some: the first manifest declaring an id owns its feature and sidebar.
      if (!owners.has(entry.id)) owners.set(entry.id, manifest)
    }
    for (const item of manifest.nav) {
      applications.push(copyNavItem({ ...item, group: manifest.defaultRail ?? manifest.id, module: item.module ?? manifest.id }))
    }
  }
  const metadata = {
    owners,
    nav: [homeItem, ...applications, ...settingsNavItems(), setupItem].map(copyNavItem),
    modules: buildShellModuleList(manifests),
  }
  metadataByManifests.set(manifests, reusable ? metadata : null)
  return metadata
}

/** Application items in manifest (rail) order, then the settings pages and root-company setup wizard. */
export function allNavItems(): NavItem[] {
  return shellMetadata().nav.map(copyNavItem)
}

/**
 * The application feature behind a rail module: null for foundation modules, undefined for a module
 * no manifest declares (callers treat that as gated, never as open).
 */
export function featureForRailModule(id: string | undefined): string | null | undefined {
  if (!id) return undefined
  if (FOUNDATION_MODULES.has(id)) return null
  return shellMetadata().owners.get(id)?.feature
}
const COMMERCIAL_CAPABILITIES: readonly string[] = CUSTOMER_COMMERCIAL_CAPABILITIES

/** Target path whose route gate governs a capability: an aggregator override when declared, else the entry's own path. */
const capabilityTargetPath = (capability: string, fallbackPath: string | undefined, capabilityPaths?: Readonly<Record<string, string>>) =>
  capabilityPaths?.[capability] ?? fallbackPath

/** Whether the identity may see a nav or context target: the customer commercial capabilities are derived and flag-gated. */
function navAllowed(identity: AccessIdentity, capability: string, to?: string, feature?: string): boolean {
  return COMMERCIAL_CAPABILITIES.includes(capability)
    ? isCustomerCommercialEnabled(identity) && (sessionCustomerCapabilities(identity) as string[]).includes(capability)
    : canReach(identity, capability, to, feature) && (!to || canReachPath(identity, to.split(/[?#]/, 1)[0]!))
}
export function useNav(identity: AccessIdentity): NavItem[] {
  // Shared-inbox access has no capability key: an authenticated identity may use the application when its feature is open.
  // A rail module no manifest declares stays gated.
  const metadata = shellMetadata()
  const internalAccess = (item: NavItem) => {
    const feature = !item.module ? undefined : FOUNDATION_MODULES.has(item.module) ? null : metadata.owners.get(item.module)?.feature
    return Array.isArray(identity?.capabilities) && feature !== undefined && hasFeature(identity, feature)
      && canReachPath(identity, item.to)
  }
  return metadata.nav.filter((item) => {
    if (item.rootOnly && !isRootCompanySession(identity)) return false
    if (item.saasOnly && !showsSaasOnlyParts(identity)) return false
    if (item.capability === 'liwan.internal') return internalAccess(item)
    return [item.capability, ...(item.anyCapabilities ?? [])].some(key =>
      navAllowed(identity, key, capabilityTargetPath(key, item.to, item.capabilityPaths), item.feature),
    )
  }).map(copyNavItem)
}

export interface ShellModuleDefinition {
  id: ShellModule
  labelKey: string
  shortLabelKey?: string
  icon: AppIcon
  to: string
  /** Position in the icon row of the free base-system applications; set on those only. */
  core?: number
  /** Position in the sidebar's «التطبيقات الأساسية» section (documents, operations); set on those entries only. */
  base?: number
  /** A destination only: no pin, not listed in «تطبيقاتي» or the application switcher. */
  unpinned?: true
}

/** Whether the user can pin the module to «تطبيقاتي»: the core, base and unpinned entries have their own place. */
export const isPinnable = (module: ShellModuleDefinition): boolean => module.core === undefined && module.base === undefined && !module.unpinned

/** The start page of an application (`/apps/<id>`); it is not a manifest module, so no navigation item or capability belongs to it. */
export const LAUNCHER_MODULE: ShellModuleDefinition = { id: LAUNCHER_MODULE_ID, labelKey: 'nav.apps', icon: 'i-lucide-layout-grid', to: '/' }

/** Every rail module: home, the applications by manifest `order`, then settings (the rail places each by `core` or `base`). */
function buildShellModuleList(manifests: readonly AppManifest[]): ShellModuleDefinition[] {
  const applications = manifests.flatMap(manifest => manifest.rail).sort((a, b) => a.order - b.order)
  return [
    { id: 'home', labelKey: 'nav.home', icon: House, to: '/' },
    ...applications.map(({ id, labelKey, shortLabelKey, icon, to, core, base, unpinned }) => ({ id, labelKey, shortLabelKey, icon, to, ...(core ? { core } : {}), ...(base ? { base } : {}), ...(unpinned ? { unpinned } : {}) })),
    // Settings is administration only: the account card is in the sidebar footer and the appearance button in the top bar.
    { id: 'settings', labelKey: 'nav.settings', icon: Settings, to: SETTINGS_ENTRY_PATH },
  ]
}

export function shellModuleList(): ShellModuleDefinition[] {
  return shellMetadata().modules.map(module => ({ ...module }))
}

export function visibleShellModules(identity: AccessIdentity): ShellModuleDefinition[] {
  const destinations = new Map<string, { first: string; paths: Set<string> }>()
  for (const item of useNav(identity)) {
    if (item.module === undefined) continue
    const existing = destinations.get(item.module)
    if (existing) existing.paths.add(item.to)
    else destinations.set(item.module, { first: item.to, paths: new Set([item.to]) })
  }
  return shellModuleList().flatMap(module => {
    const target = destinations.get(module.id)
    if (!target) return []
    // Settings opens its redirect; other modules prefer their rail target, then the first reachable item.
    return [{ ...module, to: module.id === 'settings' || target.paths.has(module.to) ? module.to : target.first }]
  })
}

export interface ShellContextLink {
  id: string
  labelKey: string
  icon: AppIcon
  tint?: IconTint
  to: RouteLocationRaw
  capability: string
  anyCapabilities?: string[]
  capabilityPaths?: Readonly<Record<string, string>>
  decision?: true
  feature?: string
  active?: boolean
  pinned?: boolean
  section?: string
  /** Locale key of a heading inside the first card over this link and the consecutive ones with the same key. */
  group?: string
  /** Active only on exactly this path (the account overview, a page with sibling pages beneath it). */
  exact?: boolean
  /** Path prefix that marks the link active, when it is not the link's own target (a settings page opens its first card). */
  within?: string
  /** Multiple path prefixes that mark a grouped domain link active across all its member pages. */
  withinPaths?: readonly string[]
  /** Sub-prefixes owned by another domain that must not light this link. */
  excludeWithin?: readonly string[]
}

/** Hide the pinned create on the projects list/form and inside a project workspace. */
export function hidePinnedNewProject(path: string): boolean {
  const target = normalizedPath(path)
  return target === '/projects' || target === '/projects/new' || /^\/projects\/[1-9]\d*(?:\/|$)/.test(target)
}

/** The path the identity must reach for a part: its own page, or the page holding it when it is a card. */
const partNavPath = (page: SettingsPage, part: AppSettingsPart) => part.to ?? page.to

export interface VisibleSettingsPageEntry {
  page: SettingsPage
  parts: AppSettingsPart[]
}

export interface VisibleSettingsDomain {
  domain: SettingsDomain
  entries: VisibleSettingsPageEntry[]
  labelKey: string
  to: string
  withinPaths: string[]
}

/** The settings pages with at least one part this identity may open (all of them without an identity: the breadcrumb). */
export function visibleSettingsPages(identity?: AccessIdentity): VisibleSettingsPageEntry[] {
  return settingsPages()
    .map(page => ({
      page,
      parts: page.parts
        // A root-only part (the data export) needs the root company; without an identity the breadcrumb lists every part.
        .filter(part => !part.rootOnly || !identity || isRootCompanySession(identity))
        // A SaaS-only part (tenant mail domain) stays hidden in non_saas deployments (R8).
        .filter(part => !part.saasOnly || !identity || showsSaasOnlyParts(identity))
        // A card the tenant switched off (analytic accounting) is not listed; a part with its own page is gated by its route rule.
        .filter(part => !identity || sectionOpen(identity, part.section))
        .filter(part => {
          if (identity === undefined) return true
          const path = partNavPath(page, part)
          return [part.capability, ...(part.anyCapabilities ?? [])].some(key =>
            navAllowed(identity, key, capabilityTargetPath(key, path, part.capabilityPaths), part.feature),
          )
        }),
    }))
    .filter(({ parts }) => parts.length > 0)
}

function pageWithinPaths(page: SettingsPage): string[] {
  const paths = new Set<string>([page.within])
  for (const part of page.parts) {
    if (part.within) paths.add(part.within)
    if (part.to) paths.add(part.to)
  }
  return [...paths]
}

/**
 * The visible settings domains (up to 15: 6 platform + 9 apps, plus any ad-hoc manifest fallback), omitting domains
 * with zero visible pages and computing dynamic single-app titles for paired app domains.
 */
export function visibleSettingsDomains(identity?: AccessIdentity): VisibleSettingsDomain[] {
  const byId = new Map(visibleSettingsPages(identity).map(entry => [entry.page.id, entry]))
  return settingsDomains().flatMap((domain): VisibleSettingsDomain[] => {
    const entries = domain.pageIds
      .map(id => byId.get(id))
      .filter((entry): entry is VisibleSettingsPageEntry => entry !== undefined)
    if (!entries.length) return []
    const first = entries[0]!
    const withinPaths = [...new Set(entries.flatMap(entry => pageWithinPaths(entry.page)))]
    return [{
      domain,
      entries,
      labelKey: resolveDomainLabelKey(domain, entries.map(entry => entry.page)),
      to: first.parts[0]?.to ?? first.page.to,
      withinPaths,
    }]
  })
}

/**
 * The capability that opens one visible part: its own, or the held `anyCapabilities` key that admitted a part serving
 * two rights (a channels list that also serves a templates-only manager). A page link must name a capability the
 * identity holds, or the sidebar drops the page it just admitted.
 */
function openingCapability(identity: AccessIdentity | undefined, page: SettingsPage, part: AppSettingsPart): string {
  const path = partNavPath(page, part)
  if (!identity || navAllowed(identity, part.capability, capabilityTargetPath(part.capability, path, part.capabilityPaths), part.feature)) {
    return part.capability
  }
  return (part.anyCapabilities ?? []).find(key =>
    navAllowed(identity, key, capabilityTargetPath(key, path, part.capabilityPaths), part.feature),
  ) ?? part.capability
}

const DOMAIN_GROUP_KEYS: Readonly<Record<SettingsDomainGroup, string>> = {
  platform: 'settings.domains.groups.platform',
  apps: 'settings.domains.groups.apps',
}

/**
 * The flat settings sidebar: up to 15 domain links grouped into Platform (6) and Apps (9), with no nested sub-lists.
 * Tabs and progressive-disclosure rows live inside each domain page.
 */
function settingsContextLinks(_path: string | undefined, identity?: AccessIdentity): ShellContextLink[] {
  const visible = visibleSettingsDomains(identity)
  if (!visible.length) return []
  const allDomainPaths = settingsDomains().flatMap(domain => {
    const pages = settingsPages().filter(page => domain.pageIds.includes(page.id))
    return pages.flatMap(page => pageWithinPaths(page).map(prefix => ({ id: domain.id, prefix })))
  })
  return visible.map(({ domain, entries, labelKey, to, withinPaths }): ShellContextLink => {
    const first = entries[0]!
    const firstPart = first.parts[0]!
    const excludeWithin = [...new Set(
      allDomainPaths
        .filter(other => other.id !== domain.id && withinPaths.some(own => other.prefix.startsWith(`${own}/`)))
        .map(other => other.prefix),
    )]
    const capability = openingCapability(identity, first.page, firstPart)
    const capabilityPath = firstPart.capabilityPaths?.[capability]
    return {
      id: `settings-${domain.id}`,
      labelKey,
      icon: domain.icon,
      tint: domain.tint,
      to,
      capability,
      ...(capabilityPath ? { capabilityPaths: { [capability]: capabilityPath } } : {}),
      ...(firstPart.feature ? { feature: firstPart.feature } : {}),
      group: DOMAIN_GROUP_KEYS[domain.group],
      within: withinPaths[0],
      withinPaths,
      ...(excludeWithin.length ? { excludeWithin } : {}),
    }
  })
}

function resolveContextLinks(module: ShellModule, path: string | undefined, identity?: AccessIdentity): ShellContextLink[] {
  const owner = shellMetadata().owners.get(module)
  if (owner) return owner.contextLinks?.(path) ?? []
  return module === 'settings' ? settingsContextLinks(path, identity) : []
}

/** The flat sidebar menu the application behind a rail module declares, or undefined for the generic context-link menu. */
export function sidebarMenuForModule(module: ShellModule): AppSidebarMenu | undefined {
  return shellMetadata().owners.get(module)?.sidebar
}

/** A module's context links before capability filtering (the breadcrumb names the page the user is on). */
export function moduleContextLinks(module: ShellModule, path?: string): ShellContextLink[] {
  return resolveContextLinks(module, path)
}

export function contextLinksForModule(module: ShellModule, identity: AccessIdentity, path?: string): ShellContextLink[] {
  return resolveContextLinks(module, path, identity).filter((link) => {
    if (link.decision && !mayDecide(identity)) return false
    const linkPath = typeof link.to === 'string' ? link.to : link.to.path
    return [link.capability, ...(link.anyCapabilities ?? [])].some(capability =>
      navAllowed(identity, capability, capabilityTargetPath(capability, linkPath, link.capabilityPaths), link.feature),
    )
  })
}
