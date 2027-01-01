// Relative imports: unit-tested directly under plain vitest.
import { INBOX_HOURS_STEP } from '../../utils/inboxBoardLinks'
import type { IconTint } from '@liwan/ui/app/types/shell'
import { activeManifests, appManifests } from '../../modules/manifests'
import type { AppIcon, AppSettingsGroup, AppSettingsPage, AppSettingsPart, SettingsDomainId } from '../../modules/types'

export type SettingsPartTarget = string | { path: string; hash: string; query?: { tab: string } }
/** A settings page: the foundation's own (company, team, messaging, integrations, system, billing) and one per application manifest. */
export interface SettingsPage extends AppSettingsPage {
  /** Path prefix that marks the page as open. */
  within: string
  /** Locale key of the heading over the page's link in the sidebar's first card (the applications' pages). */
  group?: string
}

export type SettingsDomainGroup = 'platform' | 'apps'

export interface SettingsDomain {
  id: SettingsDomainId
  group: SettingsDomainGroup
  labelKey: string
  descriptionKey: string
  icon: AppIcon
  tint: IconTint
  pageIds: readonly string[]
}

const APPS_GROUP = 'settings.sections.apps.title'

// Alternative reminder-bearing application capabilities paired with `finance.setup.read` on the Messaging reminders
// part (matching the 5 reminder rows in `/settings/messaging`). Tenant mail domain (`mail.domain.manage`) is declared
// on its own `saasOnly` part so it stays hidden in `non_saas` deployments (R8).
const MESSAGING_REMINDER_CAPABILITIES = [
  'subscriptions.settings.manage',
  'pmo.settings.manage',
  'appointments.bookings.manage',
  'inbox.automation.manage',
]

const COMPANY: SettingsPage = {
  id: 'company', labelKey: 'settings.sections.company.title', icon: 'i-lucide-building-2', to: '/settings/company', within: '/settings/company',
  domain: 'company', tint: 'ink',
  parts: [
    { id: 'profile', labelKey: 'settings.sections.company.profile', icon: 'i-lucide-building-2', capability: 'settings.company.read' },
    { id: 'address', labelKey: 'settings.sections.company.address', icon: 'i-lucide-map-pin', capability: 'settings.company.read' },
    { id: 'contact', labelKey: 'settings.sections.company.contact', icon: 'i-lucide-phone', capability: 'settings.company.read' },
    // Present only while the server addon carries `company_tax.enabled`; without that key the profile keeps its VAT switch.
    { id: 'tax', labelKey: 'settings.sections.company.tax', icon: 'i-lucide-percent', capability: 'settings.company.read', feature: 'company_tax.enabled' },
    { id: 'branding', labelKey: 'settings.sections.company.branding', icon: 'i-lucide-palette', capability: 'settings.branding.manage' },
  ],
  groups: [
    { id: 'identity', labelKey: 'settings.domains.company.tabs.identity', parts: ['profile', 'address', 'contact'] },
    { id: 'settings', labelKey: 'settings.domains.company.tabs.settings', parts: ['tax', 'branding'] },
  ],
}
// The team's lists are preview cards; each full list is a page of its own that keeps its card lit.
const TEAM: SettingsPage = {
  id: 'team', labelKey: 'settings.sections.team.title', icon: 'i-lucide-users', to: '/settings/team', within: '/settings/team',
  domain: 'team', tint: 'indigo',
  parts: [
    { id: 'users', labelKey: 'nav.users', icon: 'i-lucide-user-cog', capability: 'access.users.read', within: '/settings/team/users' },
    { id: 'roles', labelKey: 'nav.roles', icon: 'i-lucide-shield-check', capability: 'access.roles.read', within: '/settings/team/roles' },
    { id: 'branches', labelKey: 'access.branches.title', icon: 'i-lucide-git-branch', capability: 'access.users.assign_roles', anyCapabilities: ['settings.company.manage'], within: '/settings/team/branches' },
    { id: 'access-policy', labelKey: 'access.selfGrant.title', icon: 'i-lucide-user-lock', capability: 'access.roles.read' },
    { id: 'support-access', labelKey: 'access.supportAccess.title', icon: 'i-lucide-life-buoy', capability: 'access.roles.read' },
    { id: 'access-log', labelKey: 'nav.accessLog', icon: 'i-lucide-history', capability: 'access.audit.read', within: '/settings/team/access-log' },
  ],
  groups: [
    { id: 'people', labelKey: 'settings.domains.team.tabs.people', parts: ['users', 'roles'] },
    { id: 'branches', labelKey: 'settings.domains.team.tabs.branches', parts: ['branches'] },
    { id: 'settings', labelKey: 'settings.domains.team.tabs.settings', parts: ['access-policy', 'support-access', 'access-log'] },
  ],
}
// Automated reminders, tenant mail domain (SaaS only), SMS/voice communications, and messaging preferences.
const MESSAGING: SettingsPage = {
  id: 'messaging', labelKey: 'settings.domains.messaging.title', icon: 'i-lucide-mail', to: '/settings/messaging', within: '/settings/messaging',
  domain: 'messaging', tint: 'emerald',
  parts: [
    { id: 'reminders', labelKey: 'settings.domains.messaging.tabs.reminders', icon: 'i-lucide-bell-ring', capability: 'finance.setup.read', anyCapabilities: MESSAGING_REMINDER_CAPABILITIES, capabilityPaths: { 'finance.setup.read': '/settings/apps/finance' } },
    { id: 'templates', labelKey: 'settings.messageTemplates.title', icon: 'i-lucide-file-pen-line', capability: 'mail.templates.manage' },
    { id: 'mail', labelKey: 'settings.mail.title', icon: 'i-lucide-mail-check', capability: 'mail.domain.manage', saasOnly: true },
    { id: 'communications', labelKey: 'integrations.communications.title', icon: 'i-lucide-message-square-text', capability: 'integrations.read', anyCapabilities: ['integrations.log.read'], within: '/settings/integrations/communications' },
    { id: 'messaging-general', labelKey: 'settings.domains.messaging.tabs.settings', icon: 'i-lucide-sliders-horizontal', capability: 'chat.settings.manage', anyCapabilities: ['inbox.automation.manage', 'inbox.settings.manage'], capabilityPaths: { 'inbox.automation.manage': INBOX_HOURS_STEP, 'inbox.settings.manage': INBOX_HOURS_STEP } },
  ],
  groups: [
    { id: 'reminders', labelKey: 'settings.domains.messaging.tabs.reminders', parts: ['reminders', 'templates'] },
    { id: 'channels', labelKey: 'settings.domains.messaging.tabs.channels', parts: ['mail', 'communications'] },
    { id: 'settings', labelKey: 'settings.domains.messaging.tabs.settings', parts: ['messaging-general'] },
  ],
}
// One page for every connected outside account; its record pages and the create panel sit beneath it.
// Paired with Payments under the `integrations` domain.
const INTEGRATIONS: SettingsPage = {
  id: 'integrations', labelKey: 'integrations.title', icon: 'i-lucide-plug-zap', to: '/settings/integrations', within: '/settings/integrations',
  domain: 'integrations', tint: 'amber',
  parts: [
    { id: 'sites', labelKey: 'integrations.sites.title', icon: 'i-lucide-globe', capability: 'integrations.read', feature: 'integrations.sites' },
    { id: 'connections', labelKey: 'integrations.connections.title', icon: 'i-lucide-plug-zap', capability: 'integrations.read' },
    { id: 'keys', labelKey: 'integrations.keys.title', icon: 'i-lucide-key-round', capability: 'integrations.read' },
    { id: 'endpoints', labelKey: 'integrations.endpoints.title', icon: 'i-lucide-webhook', capability: 'integrations.read' },
    { id: 'deliveries', labelKey: 'integrations.endpoints.deliveries.title', icon: 'i-lucide-send', capability: 'integrations.log.read' },
    { id: 'providers', labelKey: 'integrations.providers.title', icon: 'i-lucide-plus', capability: 'integrations.manage' },
  ],
  groups: [
    { id: 'developers', labelKey: 'settings.domains.integrations.tabs.developers', parts: ['sites', 'connections', 'keys', 'endpoints', 'deliveries', 'providers'] },
  ],
}
const SYSTEM: SettingsPage = {
  id: 'system', labelKey: 'settings.sections.system.title', icon: 'i-lucide-server', to: '/settings/system', within: '/settings/system',
  domain: 'system', tint: 'ink',
  parts: [
    { id: 'storage', labelKey: 'settings.storage.title', icon: 'i-lucide-hard-drive', capability: 'settings.company.manage', within: '/settings/system/storage' },
    { id: 'maintenance', labelKey: 'settings.maintenance.title', icon: 'i-lucide-calendar-clock', capability: 'settings.maintenance.manage', rootOnly: true },
    // The export belongs to the root company: a branch session never sees the entry (`rootOnly`) and a direct link shows why.
    { id: 'export', labelKey: 'settings.tenantExport.title', icon: 'i-lucide-archive', capability: 'tenant.export', within: '/settings/system/export', rootOnly: true },
    // Kept after `maintenance` so maintenance booking sub-routes continue resolving their required capability to `settings.maintenance.manage`.
    {
      id: 'audit',
      labelKey: 'settings.domains.system.tabs.audit',
      icon: 'i-lucide-scroll-text',
      capability: 'access.audit.read',
      anyCapabilities: ['finance.audit.read', 'hr.payroll.audit.read'],
      capabilityPaths: {
        'finance.audit.read': '/settings/apps/finance/audit',
        'hr.payroll.audit.read': '/settings/apps/hr/audit',
      },
    },
  ],
  groups: [
    { id: 'storage', labelKey: 'settings.domains.system.tabs.storage', parts: ['storage', 'export'] },
    { id: 'audit', labelKey: 'settings.domains.system.tabs.audit', parts: ['audit'] },
    { id: 'settings', labelKey: 'settings.domains.system.tabs.settings', parts: ['maintenance'] },
  ],
}
// The customer's subscription lives at /subscription (the approved SaaS commercial spec, 2026-10-02): the settings shell
// only lists it, one page per part. /settings/billing stays absent: no billing placeholder under settings routes.
const BILLING: SettingsPage = {
  id: 'billing', labelKey: 'settings.sections.billing.title', icon: 'i-lucide-wallet', to: '/subscription', within: '/subscription',
  domain: 'billing', tint: 'sky',
  parts: [
    { id: 'subscription', labelKey: 'settings.sections.billing.package', icon: 'i-lucide-credit-card', capability: 'subscription.read', to: '/subscription' },
    { id: 'subscription-change', labelKey: 'settings.sections.billing.change', icon: 'i-lucide-repeat', capability: 'subscription.manage', to: '/subscription/change' },
    { id: 'subscription-status', labelKey: 'settings.sections.billing.status', icon: 'i-lucide-activity', capability: 'subscription.read', to: '/subscription/status' },
    { id: 'subscription-branches', labelKey: 'settings.sections.billing.branches', icon: 'i-lucide-git-branch', capability: 'subscription.read', to: '/subscription/branches' },
    { id: 'subscription-invoices', labelKey: 'settings.sections.billing.invoices', icon: 'i-lucide-receipt', capability: 'billing.read', to: '/subscription/invoices' },
  ],
}

const BASE_SETTINGS_DOMAINS: readonly SettingsDomain[] = [
  // Platform (6)
  { id: 'company', group: 'platform', labelKey: 'settings.domains.company.title', descriptionKey: 'settings.domains.company.description', icon: 'i-lucide-building-2', tint: 'ink', pageIds: ['company'] },
  { id: 'team', group: 'platform', labelKey: 'settings.domains.team.title', descriptionKey: 'settings.domains.team.description', icon: 'i-lucide-users', tint: 'indigo', pageIds: ['team'] },
  { id: 'messaging', group: 'platform', labelKey: 'settings.domains.messaging.title', descriptionKey: 'settings.domains.messaging.description', icon: 'i-lucide-mail', tint: 'emerald', pageIds: ['messaging', 'chat'] },
  { id: 'integrations', group: 'platform', labelKey: 'settings.domains.integrations.title', descriptionKey: 'settings.domains.integrations.description', icon: 'i-lucide-plug-zap', tint: 'amber', pageIds: ['integrations', 'payments'] },
  { id: 'system', group: 'platform', labelKey: 'settings.domains.system.title', descriptionKey: 'settings.domains.system.description', icon: 'i-lucide-server', tint: 'ink', pageIds: ['system'] },
  { id: 'billing', group: 'platform', labelKey: 'settings.domains.billing.title', descriptionKey: 'settings.domains.billing.description', icon: 'i-lucide-wallet', tint: 'sky', pageIds: ['billing'] },
  // Apps (9)
  { id: 'finance', group: 'apps', labelKey: 'settings.domains.finance.title', descriptionKey: 'settings.domains.finance.description', icon: 'i-lucide-landmark', tint: 'emerald', pageIds: ['finance'] },
  { id: 'hr', group: 'apps', labelKey: 'settings.domains.hr.title', descriptionKey: 'settings.domains.hr.description', icon: 'i-lucide-id-card', tint: 'coral', pageIds: ['hr'] },
  { id: 'sales-customers', group: 'apps', labelKey: 'settings.domains.sales-customers.title', descriptionKey: 'settings.domains.sales-customers.description', icon: 'i-lucide-briefcase-business', tint: 'blue', pageIds: ['crm', 'sales', 'customers', 'products', 'subscriptions'] },
  { id: 'customer-support', group: 'apps', labelKey: 'settings.domains.customer-support.title', descriptionKey: 'settings.domains.customer-support.description', icon: 'i-lucide-messages-square', tint: 'teal', pageIds: ['inbox', 'helpdesk'] },
  { id: 'telephony-appointments', group: 'apps', labelKey: 'settings.domains.telephony-appointments.title', descriptionKey: 'settings.domains.telephony-appointments.description', icon: 'i-lucide-phone-call', tint: 'violet', pageIds: ['telephony', 'appointments'] },
  { id: 'inventory-purchase', group: 'apps', labelKey: 'settings.domains.inventory-purchase.title', descriptionKey: 'settings.domains.inventory-purchase.description', icon: 'i-lucide-package', tint: 'amber', pageIds: ['inventory', 'purchase'] },
  { id: 'work-projects', group: 'apps', labelKey: 'settings.domains.work-projects.title', descriptionKey: 'settings.domains.work-projects.description', icon: 'i-lucide-folder-kanban', tint: 'indigo', pageIds: ['projects', 'operations', 'meetings'] },
  { id: 'healthcare', group: 'apps', labelKey: 'healthcare.title', descriptionKey: 'healthcare.settings.description', icon: 'i-lucide-stethoscope', tint: 'teal', pageIds: ['healthcare'] },
  { id: 'ai', group: 'apps', labelKey: 'settings.domains.ai.title', descriptionKey: 'settings.domains.ai.description', icon: 'i-lucide-sparkles', tint: 'ink', pageIds: ['ai'] },
]

const FOUNDATION_SETTINGS_PAGES = [COMPANY, TEAM, MESSAGING, INTEGRATIONS, SYSTEM, BILLING]
const appSettingsPage = (page: AppSettingsPage): SettingsPage => ({ ...page, within: page.to, group: APPS_GROUP })

/** The applications' settings pages, from the active manifests' `settings`, in manifest order. */
export function appSettingsPages(): SettingsPage[] {
  return activeManifests().flatMap(manifest => manifest.settings ? [appSettingsPage(manifest.settings)] : [])
}

/** The settings pages in their fixed order: company, team, messaging, integrations, system, billing, then the applications. */
export function settingsPages(): SettingsPage[] {
  return [...FOUNDATION_SETTINGS_PAGES, ...appSettingsPages()]
}

/**
 * The 15 mental settings domains (6 platform + 9 apps), plus a fallback app domain for any dynamically injected
 * manifest settings page not already assigned to one of the 15 domains.
 */
export function settingsDomains(): SettingsDomain[] {
  const domains: Array<Omit<SettingsDomain, 'pageIds'> & { pageIds: string[] }> = BASE_SETTINGS_DOMAINS.map(domain => ({
    ...domain,
    pageIds: [...domain.pageIds],
  }))
  const byId = new Map<string, (typeof domains)[number]>(domains.map(domain => [domain.id, domain]))
  for (const page of appSettingsPages()) {
    const declared = page.domain ? byId.get(page.domain) : undefined
    if (declared) {
      if (!declared.pageIds.includes(page.id)) declared.pageIds.push(page.id)
      continue
    }
    if (domains.some(domain => domain.pageIds.includes(page.id))) continue
    const fallback = {
      id: page.id as SettingsDomainId,
      group: 'apps' as const,
      labelKey: page.labelKey,
      descriptionKey: page.labelKey,
      icon: page.icon,
      tint: page.tint ?? ('ink' as IconTint),
      pageIds: [page.id],
    }
    domains.push(fallback)
    byId.set(fallback.id, fallback)
  }
  return domains
}

/** The settings domain owning `pageId`, or null when unknown. */
export function settingsDomainForPage(pageId: string): SettingsDomain | null {
  return settingsDomains().find(domain => domain.pageIds.includes(pageId)) ?? null
}

const pathnameOf = (path: string) => path.split(/[?#]/, 1)[0] ?? path
const matchesPrefix = (pathname: string, prefix: string) => pathname === prefix || pathname.startsWith(`${prefix}/`)

interface SettingsPathIndex {
  prefixes: Map<string, AppSettingsPage>
  pagePaths: Set<string>
}
// Only static declarations are indexed, never access decisions. Mutable overrides
// keep live scans, including mutations inside a frozen manifest or page.
const settingsPathIndexes = new WeakMap<ReturnType<typeof activeManifests>, SettingsPathIndex | null>()
function settingsPathIndex(): SettingsPathIndex | null {
  const manifests = activeManifests()
  if (settingsPathIndexes.has(manifests)) return settingsPathIndexes.get(manifests)!
  const immutable = manifests === appManifests || manifests.every(manifest => Object.isFrozen(manifest)
    && (!manifest.settings || (Object.isFrozen(manifest.settings) && Object.isFrozen(manifest.settings.parts)
      && manifest.settings.parts.every(part => Object.isFrozen(part)))))
  if (!immutable) {
    settingsPathIndexes.set(manifests, null)
    return null
  }
  const index: SettingsPathIndex = { prefixes: new Map(), pagePaths: new Set() }
  const add = (prefix: string | undefined, page: AppSettingsPage) => {
    if (prefix && !index.prefixes.has(prefix)) index.prefixes.set(prefix, page)
  }
  for (const manifest of manifests) {
    const page = manifest.settings
    if (!page) continue
    index.pagePaths.add(page.to)
    add(page.to, page)
    for (const part of page.parts) {
      add(part.within, page)
      add(part.to, page)
    }
  }
  settingsPathIndexes.set(manifests, index)
  return index
}

/**
 * The page a path belongs to, or null for the overview and for paths outside Settings.
 * Checks both `page.within` and each part's `within`/`to`, preferring the longest matching prefix so a moved sub-page
 * such as `/settings/integrations/communications` resolves to `messaging` rather than `integrations`.
 */
export function settingsPageForPath(path: string): SettingsPage | null {
  const pathname = pathnameOf(path)
  let matched: SettingsPage | null = null
  let bestLength = -1
  const consider = (page: SettingsPage, prefix: string | undefined) => {
    if (prefix && matchesPrefix(pathname, prefix) && prefix.length > bestLength) {
      matched = page
      bestLength = prefix.length
    }
  }
  const index = settingsPathIndex()
  for (const page of index ? FOUNDATION_SETTINGS_PAGES : settingsPages()) {
    consider(page, page.within)
    for (const part of page.parts) {
      consider(page, part.within)
      consider(page, part.to)
    }
  }
  if (index) {
    // Exact slash boundaries, longest first. Equal prefixes retain the earlier
    // foundation page or the first application declaration, as the scan does.
    let end = pathname.length
    while (end > 0) {
      const page = index.prefixes.get(pathname.slice(0, end))
      if (page) {
        if (end > bestLength) matched = appSettingsPage(page)
        break
      }
      end = pathname.lastIndexOf('/', end - 1)
    }
  }
  return matched
}

/** A settings page opened by its own URL, preserving moved-part and prefix ownership. */
export function settingsPageOpeningPath(path: string): SettingsPage | null {
  const pathname = pathnameOf(path)
  const index = settingsPathIndex()
  if (index && !index.pagePaths.has(pathname) && !FOUNDATION_SETTINGS_PAGES.some(page => page.to === pathname)) return null
  const page = settingsPageForPath(pathname)
  return page?.to === pathname ? page : null
}

/** The settings domain a path belongs to, or null for the overview and for paths outside Settings. */
export function settingsDomainForPath(path: string): SettingsDomain | null {
  const page = settingsPageForPath(path)
  return page ? settingsDomainForPage(page.id) : null
}

/**
 * The sidebar/header label key of a settings domain: for a multi-app paired domain where the user can only see one app,
 * returns that single app's own label key instead of the compound domain title.
 */
export function resolveDomainLabelKey(domain: SettingsDomain, visiblePages: readonly SettingsPage[]): string {
  if (domain.group === 'apps' && domain.pageIds.length > 1 && visiblePages.length === 1) {
    return visiblePages[0]!.labelKey
  }
  return domain.labelKey
}

/** The group a part belongs to on its page, or undefined when it sits above the page's tabs. */
export function settingsPartGroup(page: SettingsPage, partId: string): string | undefined {
  return page.groups?.find(group => group.parts.includes(partId))?.id
}

/** Tab group attached to a part's URL only when its page actually renders multiple tabs. */
const tabGroupForUrl = (page: SettingsPage, partId: string): string | undefined =>
  (page.groups?.length ?? 0) > 1 ? settingsPartGroup(page, partId) : undefined

/** Where a part leads when it is not scrolled to: its own page, else the page on the part's tab with its id as the hash. */
export function settingsPartTarget(page: SettingsPage, part: AppSettingsPart): SettingsPartTarget {
  if (part.to) return part.to
  const hash = `#${part.id}`
  // A part with a full list page (`within`) names its card on the page itself, not on a tab.
  const group = part.within ? undefined : tabGroupForUrl(page, part.id)
  return group ? { path: page.to, query: { tab: group }, hash } : { path: page.to, hash }
}

/** The path a nav item (palette, search, shortcuts) opens for a part: its own or full page, else the page with the hash. */
export function settingsPartPath(page: SettingsPage, part: AppSettingsPart): string {
  const ownTarget = part.to ?? part.within
  if (ownTarget) return ownTarget
  const group = tabGroupForUrl(page, part.id)
  return group ? `${page.to}?tab=${group}#${part.id}` : `${page.to}#${part.id}`
}

/** The page's groups that keep at least one visible part, in page order, each holding only those visible parts. */
export function visibleSettingsGroups(groups: readonly AppSettingsGroup[] | undefined, visiblePartIds: readonly string[]): AppSettingsGroup[] {
  return (groups ?? []).flatMap(group => {
    const parts = group.parts.filter(id => visiblePartIds.includes(id))
    return parts.length ? [{ ...group, parts }] : []
  })
}

/**
 * The tab a settings page shows: the group of the part the hash names (when that part is visible), else the `tab`
 * query when it names a visible group, else the first visible group; null when no group is visible.
 */
export function settingsActiveGroup(groups: readonly AppSettingsGroup[], hash: string, tab: unknown): string | null {
  const anchored = groups.find(group => group.parts.includes(hash.replace(/^#/, '')))?.id
  if (anchored) return anchored
  const wanted = typeof tab === 'string' ? tab : undefined
  return groups.find(group => group.id === wanted)?.id ?? groups[0]?.id ?? null
}

/** A part whose page has sibling pages beneath it must match only itself, not its siblings. */
export function partIsExact(part: AppSettingsPart, siblings: readonly AppSettingsPart[]): boolean {
  return part.to !== undefined && siblings.some(other => other.to?.startsWith(`${part.to}/`))
}
