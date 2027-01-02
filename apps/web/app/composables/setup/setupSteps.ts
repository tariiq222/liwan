// Relative imports: unit-tested directly under plain vitest.
import { SETUP_STEP_KEYS, type SetupProgress, type SetupStepKey } from '@liwan/contracts'
import { canReach, canReachPath, type AccessIdentity } from '../../utils/accessPolicy'
import { isRootCompanySession, isVendorSupportSession, sessionCustomerCapabilities } from '../../utils/customerCapabilities'
import { connectFeatures, hasFeature } from '../../modules/registry'

/** Path of the wizard and the capability that opens it (the server's `settings.company.manage`, on the root company). */
export const SETUP_PATH = '/setup'

/** Where a step's work lives: the page that owns it, and the capability and feature that page needs (none: open to every session). */
interface SetupTarget {
  to: string
  path: string
  capability?: string
  feature?: string
  /** The step connects something of `feature`'s application, which names what that needs. */
  connects?: true
}
const TARGETS: Record<SetupStepKey, SetupTarget> = {
  company: { to: '/settings/company', path: '/settings/company', capability: 'settings.company.read' },
  apps: { to: '/apps', path: '/apps' },
  capacity: { to: '/subscription/change', path: '/subscription/change' },
  access: { to: '/settings/team/roles', path: '/settings/team/roles', capability: 'access.roles.read' },
  team: { to: '/settings/team/users', path: '/settings/team/users', capability: 'access.users.read' },
  // Connecting is a change, so the step asks for the create page: the channels tab itself also opens read-only.
  channels: {
    to: '/settings/apps/inbox?tab=channels#channels', path: '/settings/apps/inbox/channels/new', capability: 'inbox.channels.manage', feature: 'inbox.enabled',
    connects: true,
  },
  contacts: { to: '/customers', path: '/customers', capability: 'customers.read', feature: 'customers.enabled' },
}

/** Lucide icon for each setup step, shared between the welcome view and the step rail. */
export const SETUP_STEP_ICONS: Record<SetupStepKey, string> = {
  company: 'i-lucide-building-2',
  apps: 'i-lucide-layout-grid',
  capacity: 'i-lucide-sliders-horizontal',
  access: 'i-lucide-shield-check',
  team: 'i-lucide-users',
  channels: 'i-lucide-message-square',
  contacts: 'i-lucide-contact',
}

/** `open`: link to the page; `feature`: the tenant's plan does not include its application; `permission`: this user cannot open it. */
/** `support`: the step is a purchase, which the vendor support account never makes for the customer. */
export type SetupTargetAccess = { kind: 'open'; to: string } | { kind: 'feature' | 'permission' | 'support' }

export interface SetupTargetAccessOptions {
  /** Whether commercial SaaS billing is active for this runtime and tenant. Pass `false` in `non_saas` (Rule R8). */
  commercialEnabled?: boolean
}

export function setupTargetAccess(
  identity: AccessIdentity,
  key: SetupStepKey,
  options?: SetupTargetAccessOptions,
): SetupTargetAccess {
  const target = TARGETS[key]
  if (key === 'capacity') {
    if (options?.commercialEnabled === false) return { kind: 'feature' }
    if (isVendorSupportSession(identity)) return { kind: 'support' }
    const canManageBilling = isRootCompanySession(identity)
      && sessionCustomerCapabilities(identity).includes('subscription.manage')
    return canManageBilling ? { kind: 'open', to: target.to } : { kind: 'permission' }
  }
  // A tenant that may write the application but none of what a connection needs has nothing to do on this step.
  const needed = target.connects && target.feature ? connectFeatures(target.feature) : []
  if (needed.length && hasFeature(identity, target.feature ?? null, true)
    && !needed.some(feature => hasFeature(identity, feature, true))) return { kind: 'feature' }
  const reachable = target.capability ? canReach(identity, target.capability, target.path, target.feature) : canReachPath(identity, target.path)
  if (reachable) return { kind: 'open', to: target.to }
  return { kind: hasFeature(identity, target.feature ?? null) ? 'permission' : 'feature' }
}

/** Steps that already have an outcome, skipped counting as handled (the server's `complete` rule). */
export const handledSteps = (progress: SetupProgress): number => progress.steps.filter(step => step.outcome !== null).length
export const SETUP_STEP_COUNT = SETUP_STEP_KEYS.length

/** Setup steps relevant to the tenant's enabled plan (steps whose application is outside the plan are hidden). */
export function visibleSetupSteps(
  identity: AccessIdentity,
  progress: SetupProgress,
  options?: SetupTargetAccessOptions,
) {
  return progress.steps.filter(step => setupTargetAccess(identity, step.key, options).kind !== 'feature')
}

/** Handled steps among those visible for this tenant's plan. */
export function handledVisibleSteps(
  identity: AccessIdentity,
  progress: SetupProgress,
  options?: SetupTargetAccessOptions,
): number {
  return visibleSetupSteps(identity, progress, options).filter(step => step.outcome !== null).length
}

/** True when every visible step for this tenant's plan has an outcome (done or skipped). */
export function isVisibleSetupComplete(
  identity: AccessIdentity,
  progress: SetupProgress,
  options?: SetupTargetAccessOptions,
): boolean {
  const steps = visibleSetupSteps(identity, progress, options)
  return steps.length > 0 && steps.every(step => step.outcome !== null)
}

/** First step without an outcome yet, or null when all steps have been handled. */
export function firstOpenStep(progress: SetupProgress | undefined): SetupStepKey | null {
  return progress?.steps.find(step => step.outcome === null)?.key ?? null
}

/** The wizard belongs to the root company: a branch session never uses it, whatever it holds. */
export const isBranchSession = (identity: AccessIdentity): boolean => !isRootCompanySession(identity)

/** The setup bar and wizard show while the wizard is open, the session is in the root company and the user may use its route. */
export const canUseSetup = (identity: AccessIdentity): boolean => !isBranchSession(identity) && canReachPath(identity, SETUP_PATH)
export const setupIsOpen = (progress: SetupProgress | undefined): progress is SetupProgress => progress !== undefined && progress.closed_at === null
