import { platformOperationListInputSchema, type PlatformOperation, type PlatformOperationDetail } from '@liwan/commercial-contracts/platform/read'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

export const OPERATIONS_PATH = '/platform-center/operations'
/** The status choices of the list; any other valid status stays usable from a link. */
export const OPERATION_STATUS_FILTERS = ['all', 'pending', 'attention', 'succeeded', 'verified'] as const

const STATUS_TONES: Record<PlatformOperation['status'], StatusTone> = {
  queued: 'neutral', running: 'info', succeeded: 'success', verified: 'success', failed: 'destructive', needs_intervention: 'warning',
}
/** The tone of an operation's or an event's status; an unknown one reads neutral. */
export const operationStatusTone = (status: string): StatusTone => Object.hasOwn(STATUS_TONES, status) ? STATUS_TONES[status as PlatformOperation['status']] : 'neutral'

/** The list filters of the URL query; anything the control plane would reject reads as no filter. */
export function operationFilters(query: Record<string, unknown>) {
  const workspaceId = platformOperationListInputSchema.shape.workspace_id.safeParse(query.workspace_id)
  const status = platformOperationListInputSchema.shape.status.safeParse(query.status)
  return { workspaceId: (workspaceId.success && workspaceId.data) || '', status: (status.success && status.data) || 'all' as const }
}

/** The list's time cell: a shared job's last event (else its creation), a legacy operation's last update (else its creation). */
export function operationTime(operation: Pick<PlatformOperation, 'source' | 'created_at' | 'updated_at' | 'last_event_at'>): { kind: 'lastEvent' | 'updated' | 'created'; at: string } {
  if (operation.source === 'shared' && operation.last_event_at) return { kind: 'lastEvent', at: operation.last_event_at }
  if (operation.source === 'legacy' && operation.updated_at) return { kind: 'updated', at: operation.updated_at }
  return { kind: 'created', at: operation.created_at }
}

export const operationTo = (operation: Pick<PlatformOperation, 'id' | 'source'>, returnTo: string) =>
  ({ path: `${OPERATIONS_PATH}/${operation.id}`, query: { source: operation.source, returnTo } })

export const workspaceTo = (workspaceId: string) => ({ path: `/platform-center/workspaces/${workspaceId}` })

/** The record's way back: the filtered list or the workspace page it was opened from. */
export const operationBackTo = (returnTo: unknown) => safeReturnTo(returnTo, OPERATIONS_PATH, [OPERATIONS_PATH, '/platform-center/workspaces'])

export const operationNeedsAttention = (operation: Pick<PlatformOperationDetail, 'status' | 'stage' | 'deployment_incomplete'>) =>
  operation.status === 'needs_intervention' || operation.deployment_incomplete || operation.stage === 'deployment_incomplete'
