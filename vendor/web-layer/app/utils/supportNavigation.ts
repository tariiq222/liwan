import type { PlatformWorkspace } from '@liwan/commercial-contracts/platform/read'
import { supportEntryAction, supportLaunchAllowed } from './supportLaunch'

export type SupportWorkspace = Pick<PlatformWorkspace, 'id' | 'status' | 'commercial_mode' | 'hosting_model' | 'operations_enabled'>
type Customer = { id: number; active: boolean; erased: boolean }
type Subscription = { id: number; revision: number; status: string; customer: { id: number } }
type SubscriptionState = {
  subscription_id: number; revision: number; status: string
  entitlement: { status: string } | null
  workspace: (SupportWorkspace & { host: string | null }) | null
}

/** Subscription identity establishes the binding. The product-code mapping is unrelated to workspace identity. */
export function customerSupportWorkspace(customer: Customer, subscription: Subscription, state: SubscriptionState | null): SupportWorkspace | null {
  if (!customer.active || customer.erased || subscription.customer.id !== customer.id || subscription.status !== 'active'
    || !state || state.subscription_id !== subscription.id || state.revision !== subscription.revision || state.status !== 'active'
    || state.entitlement && state.entitlement.status !== 'active' || !state.workspace?.host) return null
  try { supportEntryAction(state.workspace.host) } catch { return null }
  return state.workspace
}

/** These are observable broker prerequisites; the broker rechecks grants, binding and operational locks at issue time. */
export function supportVisitAccess(context: {
  workspace: SupportWorkspace | null; current: boolean; canRead: boolean; canEnter: boolean; expectedWorkspaceId?: string
}): { to: string | null; reason: 'permission' | 'unavailable' | null } {
  if (!context.canRead || !context.canEnter) return { to: null, reason: 'permission' }
  const workspace = context.workspace
  if (!context.current || !workspace || workspace.status !== 'active' || workspace.commercial_mode !== 'saas'
    || workspace.hosting_model !== 'shared_managed' || !workspace.operations_enabled
    || context.expectedWorkspaceId !== undefined && workspace.id !== context.expectedWorkspaceId
    || !supportLaunchAllowed({ workspaceId: workspace.id, hydrated: true, canRead: true, canEnter: true })) return { to: null, reason: 'unavailable' }
  return { to: `/platform-center/workspaces/support/${workspace.id}`, reason: null }
}
