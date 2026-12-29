import { activeManifests } from '../../modules/manifests'
import type { AppPersonalEntry, PersonalSection } from '../../modules/types'
import { canReach, canReachPath, personalIdentity, type AccessIdentity } from '../../utils/accessPolicy'
import type { ShellContextLink } from './shellModules'

// Everyday employee services lead both the /account hub and its sidebar, ahead of occasional read-only records.
// `/account/profile` stays at rank 0 so the user menu still locates the employment profile summary first.
const ROUTE_RANK: Readonly<Record<string, number>> = {
  '/account/profile': 0,
  '/account/insurance': 5,
  '/account/onboarding': 8,
  '/account/warnings': 9,
}

const SECTION_RANK: Readonly<Record<PersonalSection, number>> = {
  profile: 10,
  leave: 1,
  requests: 2,
  schedule: 3,
  pay: 4,
  assets: 6,
  documents: 7,
}

const personalRank = (entry: AppPersonalEntry) => ROUTE_RANK[entry.to] ?? SECTION_RANK[entry.section]

/** The identity an entry is judged by: the home company's capabilities only for an entry the server serves from there. */
const identityFor = (entry: AppPersonalEntry, account: AccessIdentity) => entry.servedFromHomeCompany ? personalIdentity(account) : account

/** Visibility is evaluated before any summary query is constructed. */
export function personalEntries(account: AccessIdentity): AppPersonalEntry[] {
  return activeManifests().flatMap(manifest => manifest.personal ?? []).filter((entry) => {
    const identity = identityFor(entry, account)
    return canReach(identity, entry.capability, entry.to, entry.feature)
      && canReachPath(identity, entry.to)
      && (entry.requiredCapabilities ?? []).every(key => canReach(identity, key))
  }).sort((a, b) => personalRank(a) - personalRank(b))
}

export function personalContextLinks(identity: AccessIdentity): ShellContextLink[] {
  return [
    { id: 'personal-overview', labelKey: 'account.overview', icon: 'i-lucide-layout-dashboard', to: '/account', capability: 'liwan.internal', exact: true },
    ...personalEntries(identity).map(entry => ({ id: `personal-${entry.section}`, labelKey: entry.labelKey, icon: entry.icon, to: entry.to, capability: entry.capability })),
    ...(canReachPath(identity, '/account/settings') ? [{ id: 'personal-settings', labelKey: 'account.settings', icon: 'i-lucide-settings-2', to: '/account/settings', capability: 'liwan.internal' } satisfies ShellContextLink] : []),
  ]
}

export function personalAction(entry: AppPersonalEntry, account: AccessIdentity) {
  const identity = identityFor(entry, account)
  const action = entry.primaryAction
  return action && canReach(identity, action.capability, action.to) && canReachPath(identity, action.to) ? action : null
}
