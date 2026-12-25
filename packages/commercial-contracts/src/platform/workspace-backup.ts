import { z } from 'zod'
import { platformReasonSchema } from './actions.js'
import { platformInstantSchema } from './read/common.js'

/** Back up one workspace now. `request_id` makes the call repeatable: the same id always names the same backup. */
export const platformWorkspaceBackupStartInputSchema = z.strictObject({ request_id: z.uuid().transform(id => id.toLowerCase()), reason: platformReasonSchema })
export type PlatformWorkspaceBackupStartInput = z.infer<typeof platformWorkspaceBackupStartInputSchema>

/** `verified` when the copy was captured. A backup that could not be made is `failed`, and asking again is a new request. */
export const platformWorkspaceBackupJobStateSchema = z.enum(['queued', 'running', 'verified', 'failed'])
export type PlatformWorkspaceBackupJobState = z.infer<typeof platformWorkspaceBackupJobStateSchema>

/** The backup's operation and its state now; `replay` when the same request was made before. */
export const platformWorkspaceBackupStartSchema = z.strictObject({ operation_id: z.uuid(), state: platformWorkspaceBackupJobStateSchema, replay: z.boolean() })
export type PlatformWorkspaceBackupStart = z.infer<typeof platformWorkspaceBackupStartSchema>

export const platformWorkspaceBackupStateInputSchema = z.strictObject({})

/** Why a backup cannot start now. `start` refuses with the same codes. */
export const platformWorkspaceBackupRefusalSchema = z.enum([
  'shared_execution_unavailable', 'backup_unavailable', 'tenant_hosted_elsewhere', 'tenant_retiring', 'tenant_operations_unavailable', 'workspace_not_ready',
  'shared_backup_in_progress', 'shared_reconciliation_required', 'backup_rate_limited',
])
export type PlatformWorkspaceBackupRefusal = z.infer<typeof platformWorkspaceBackupRefusalSchema>

/** Whether a backup can start now, and the workspace's latest on-demand backup. Codes, dates and ids only. */
export const platformWorkspaceBackupStateSchema = z.strictObject({
  /** `operation_id` names the operation that blocks the start, when one does. */
  start: z.strictObject({ allowed: z.boolean(), reason: platformWorkspaceBackupRefusalSchema.nullable(), operation_id: z.uuid().nullable() }),
  latest: z.strictObject({
    operation_id: z.uuid(), state: platformWorkspaceBackupJobStateSchema, requested_at: platformInstantSchema, captured_at: platformInstantSchema.nullable(),
    error_code: z.string().regex(/^[a-z0-9_]{1,64}$/).nullable(), requested_by_user_id: z.int().positive(),
  }).nullable(),
})
export type PlatformWorkspaceBackupState = z.infer<typeof platformWorkspaceBackupStateSchema>
