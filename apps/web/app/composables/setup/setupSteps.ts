// Relative imports: unit-tested directly under plain vitest.
import { SETUP_STEP_KEYS, type SetupProgress, type SetupStepKey } from '@liwan/contracts'
import { canReach, canReachPath, type AccessIdentity } from '../../utils/accessPolicy'
import { isRootCompanySession } from '../../utils/customerCapabilities'
import { hasFeature } from '../../modules/registry'

/** Path of the wizard and the capability that opens it (the server's `settings.company.manage`, on the root company). */
export const SETUP_PATH = '/setup'

/** Where a step's work lives: the page that owns it, and the capability and feature that page needs (none: open to every session). */
interface SetupTarget { to: string; path: string; capability?: string; feature?: string }
const TARGETS: Record<SetupStepKey, SetupTarget> = {
  company: { to: '/settings/company', path: '/settings/company', capability: 'settings.company.read' },
  apps: { to: '/apps', path: '/apps' },
  access: { to: '/settings/team/users', path: '/settings/team/users', capability: 'access.users.read' },
  team: { to: '/settings/team/users', path: '/settings/team/users', capability: 'access.users.read' },
  channels: { to: '/settings/apps/inbox?tab=channels#channels', path: '/settings/apps/inbox', capability: 'inbox.channels.manage', feature: 'inbox.enabled' },
  contacts: { to: '/customers', path: '/customers', capability: 'customers.read', feature: 'customers.enabled' },
}

/** `open`: link to the page; `feature`: the tenant's plan does not include its application; `permission`: this user cannot open it. */
export type SetupTargetAccess = { kind: 'open'; to: string } | { kind: 'feature' | 'permission' }

export function setupTargetAccess(identity: AccessIdentity, key: SetupStepKey): SetupTargetAccess {
  const target = TARGETS[key]
  const reachable = target.capability ? canReach(identity, target.capability, target.path, target.feature) : canReachPath(identity, target.path)
  if (reachable) return { kind: 'open', to: target.to }
  return { kind: hasFeature(identity, target.feature ?? null) ? 'permission' : 'feature' }
}

/** Steps that already have an outcome, skipped counting as handled (the server's `complete` rule). */
export const handledSteps = (progress: SetupProgress): number => progress.steps.filter(step => step.outcome !== null).length
export const SETUP_STEP_COUNT = SETUP_STEP_KEYS.length

/** Setup steps relevant to the tenant's enabled plan (steps whose application is outside the plan are hidden). */
export function visibleSetupSteps(identity: AccessIdentity, progress: SetupProgress) {
  return progress.steps.filter(step => setupTargetAccess(identity, step.key).kind !== 'feature')
}

/** Handled steps among those visible for this tenant's plan. */
export function handledVisibleSteps(identity: AccessIdentity, progress: SetupProgress): number {
  return visibleSetupSteps(identity, progress).filter(step => step.outcome !== null).length
}

/** True when every visible step for this tenant's plan has an outcome (done or skipped). */
export function isVisibleSetupComplete(identity: AccessIdentity, progress: SetupProgress): boolean {
  const steps = visibleSetupSteps(identity, progress)
  return steps.length > 0 && steps.every(step => step.outcome !== null)
}

/** The wizard belongs to the root company: a branch session never uses it, whatever it holds. */
export const isBranchSession = (identity: AccessIdentity): boolean => !isRootCompanySession(identity)

/** The home card shows while the wizard is open, the session is in the root company and the user may use its route. */
export const canUseSetup = (identity: AccessIdentity): boolean => !isBranchSession(identity) && canReachPath(identity, SETUP_PATH)
export const setupIsOpen = (progress: SetupProgress | undefined): progress is SetupProgress => progress !== undefined && progress.closed_at === null
