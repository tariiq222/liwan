import { commercialModeSchema, type HostingModel, type TenantDeletionRequest } from '@liwan/commercial-contracts'
import { platformDeletionWithdrawInputSchema } from '@liwan/commercial-contracts/platform'
import type { PlatformDemo, PlatformWorkspace, PlatformWorkspaceBackups } from '@liwan/commercial-contracts/platform/read'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { platformCenterErrorCode, platformCenterErrorKey } from '../../../utils/platformCenter'

export const WORKSPACES_PATH = '/platform-center/workspaces'

export const workspacePath = (id: string) => `${WORKSPACES_PATH}/${encodeURIComponent(id)}`

export const HOSTING_MODELS = ['shared_managed', 'dedicated_managed', 'customer_hosted'] as const satisfies readonly HostingModel[]

export const WORKSPACE_STATUS_TONES: Record<PlatformWorkspace['status'], StatusTone> = {
  registered: 'neutral', provisioning: 'info', active: 'success', needs_intervention: 'warning', deleting: 'destructive', deleted: 'neutral',
}
export const DEMO_STATE_TONES: Record<PlatformDemo['state'], StatusTone> = {
  provisioning: 'info', active: 'success', dropping: 'warning', dropped: 'neutral', failed: 'destructive',
}
export const RESTORE_STATE_TONES: Record<PlatformWorkspaceBackups['items'][number]['restores'][number]['state'], StatusTone> = {
  queued: 'neutral', running: 'info', verified: 'success', needs_intervention: 'warning', failed: 'destructive',
}

/** The `mode` filter of the address; anything but a commercial mode is no filter. */
export function workspaceMode(value: unknown): PlatformWorkspace['commercial_mode'] | undefined {
  const parsed = commercialModeSchema.safeParse(value)
  return parsed.success ? parsed.data : undefined
}

export type PolicyValue = boolean | number | null
export type PolicyRow = { key: string; desired?: PolicyValue; observed?: PolicyValue; differs: boolean }

/** Desired and observed policy side by side, one row per feature key. A side that reported no policy at all differs from nothing. */
export function policyRows(desired: Record<string, PolicyValue> | null, observed: Record<string, PolicyValue> | null): PolicyRow[] {
  const keys = [...new Set([...Object.keys(desired ?? {}), ...Object.keys(observed ?? {})])].sort()
  return keys.map(key => ({ key, desired: desired?.[key], observed: observed?.[key], differs: desired !== null && observed !== null && desired[key] !== observed[key] }))
}

export const validWithdrawReason = (reason: string) => platformDeletionWithdrawInputSchema.safeParse({ reason }).success

/** The text of a failed withdrawal: the point of no return has its own sentence, the rest are the centre's. */
export function withdrawErrorKey(error: unknown): string {
  return platformCenterErrorCode(error) === 'deletion_in_progress' ? 'platformCenterWorkspaces.withdraw.errors.deletion_in_progress' : platformCenterErrorKey(error)
}

/** A withdrawn request whose access had already been stopped is still being reinstated. */
export const isReinstating = (deletion: TenantDeletionRequest) => deletion.state === 'withdrawn' && deletion.deleting_at !== null
