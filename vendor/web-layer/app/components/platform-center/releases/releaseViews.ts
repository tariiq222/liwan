import type { PlatformCatalogVersion, PlatformHostRelease } from '@liwan/commercial-contracts/platform/read'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

export type HostState = { state: 'fresh' | 'stale' | 'unreadable'; tone: StatusTone; icon: `i-lucide-${string}` }

/** An unreadable report is named as such; a readable one that is too old is stale. */
export function hostState(host: Pick<PlatformHostRelease, 'state' | 'stale'>): HostState {
  if (host.state === 'unreadable') return { state: 'unreadable', tone: 'destructive', icon: 'i-lucide-file-x' }
  if (host.stale) return { state: 'stale', tone: 'destructive', icon: 'i-lucide-server-off' }
  return { state: 'fresh', tone: 'success', icon: 'i-lucide-circle-check' }
}

export const shortCommit = (commit: string): string => commit.slice(0, 7)

export const CATALOG_STATUS_TONE: Record<PlatformCatalogVersion['status'], StatusTone> = { draft: 'neutral', validated: 'info', published: 'success' }

/** The applications a version offers for sale; the base tier is not one. */
export const sellableTierNames = (version: Pick<PlatformCatalogVersion, 'solution'>): string[] =>
  version.solution.tiers.filter(tier => tier.sellable && tier.id !== 'core').map(tier => tier.name || tier.id)
