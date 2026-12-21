import type { ShellRailGroups, ShellRailItem } from '@liwan/ui/app/types/shell'
import { CATALOG_TABS } from './vendorCatalog'

/** `to`: the section's own route when it is not `/<id>`; `alsoUnder`: further path prefixes that belong to this section (workspaces without a customer sit under customers, and the catalog's tabs and records sit under the catalog). */
interface AdminNavEntry { id: string, icon: string, capability: string, to?: string, alsoUnder?: readonly string[] }

// Display order. The control plane enforces every capability; hiding an entry here is presentation only.
const ENTRIES: readonly AdminNavEntry[] = [
  { id: 'overview', icon: 'i-lucide-house', capability: 'vendor.read' },
  { id: 'analytics', icon: 'i-lucide-chart-line', capability: 'vendor.billing.manage' },
  { id: 'customers', icon: 'i-lucide-users', capability: 'vendor.read', alsoUnder: ['/tenants'] },
  { id: 'leads', icon: 'i-lucide-inbox', capability: 'vendor.leads.manage' },
  { id: 'catalog', icon: 'i-lucide-boxes', capability: 'vendor.read', alsoUnder: CATALOG_TABS.map(tab => tab.to) },
  { id: 'invoices', icon: 'i-lucide-receipt', capability: 'vendor.invoices.read' },
  { id: 'billing-settings', icon: 'i-lucide-settings-2', capability: 'vendor.billing.manage' },
  { id: 'ai-billing-settings', icon: 'i-lucide-sparkles', capability: 'vendor.billing.manage' },
  { id: 'operations', icon: 'i-lucide-wrench', capability: 'vendor.read' },
  { id: 'backup-status', icon: 'i-lucide-database-backup', capability: 'vendor.read' },
  { id: 'releases', icon: 'i-lucide-layers', capability: 'vendor.read', to: '/catalog/releases' },
  { id: 'audit', icon: 'i-lucide-history', capability: 'vendor.audit.read' },
  { id: 'ai-provider', icon: 'i-lucide-bot', capability: 'vendor.ai.manage' },
  { id: 'team', icon: 'i-lucide-user-cog', capability: 'vendor.accounts.manage' },
]

const EXTRA_PREFIXES: Record<string, readonly string[] | undefined> = Object.fromEntries(ENTRIES.map(entry => [entry.id, entry.alsoUnder]))

/** The sections these capabilities may see, in display order. */
export function adminNav(capabilities: readonly string[]): ShellRailItem[] {
  return ENTRIES
    .filter(entry => capabilities.includes(entry.capability))
    .map(entry => ({ id: entry.id, labelKey: `app.nav.${entry.id}`, icon: entry.icon, to: entry.to ?? `/${entry.id}` }))
}

/**
 * The id of the item whose section contains `path`; the root belongs to the overview.
 * A section's own landing path is matched on its own (or by `alsoUnder`) BEFORE any
 * other section's `alsoUnder` is consulted: `/billing-settings` is listed under
 * `invoices` as a sibling billing destination, and the first pass keeps the highlight
 * on the `billing-settings` item instead of letting the earlier `invoices` entry win.
 * The longest own path wins, so a standalone view nested in another section (`/catalog/releases`)
 * keeps its own item instead of being read as its parent (`/catalog`).
 */
export function activeNavId(items: readonly ShellRailItem[], path: string): string | null {
  const target = path.split(/[?#]/, 1)[0]!.replace(/\/+$/, '') || '/'
  if (target === '/') return items.find(item => item.id === 'overview')?.id ?? null
  const within = (prefix: string) => target === prefix || target.startsWith(`${prefix}/`)
  const own = items.filter(item => within(item.to)).sort((a, b) => b.to.length - a.to.length)[0]
  return own?.id
    ?? items.find(item => EXTRA_PREFIXES[item.id]?.some(within))?.id
    ?? null
}

const UTILITY_IDS: readonly string[] = ['audit', 'ai-provider', 'team']

/** The rail's two groups: the commercial sections, then the administration of the console itself. */
export function splitRail(items: readonly ShellRailItem[]): ShellRailGroups {
  return {
    top: [],
    applications: items.filter(item => !UTILITY_IDS.includes(item.id)),
    utility: items.filter(item => UTILITY_IDS.includes(item.id)),
  }
}
