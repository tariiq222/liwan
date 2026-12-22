import { z } from 'zod'
import { backupStatusSchema } from '../../backup-status.js'
import { sharedBackupListSchema } from '../../index.js'
import { platformInstantSchema, platformListSchema } from './common.js'

// The evidence parts are the console's own: what the scheduled backup reported, the independent watch and the restore drill.
// Hosts, database names, filestores, registry revisions and binding digests are never part of them.
const { customer_id, scheduled, drill, watch, manual } = backupStatusSchema.shape.items.element.shape

/** One workspace's backup facts: the scheduled backup evidence, the independent watch, the restore drill and the latest manual backup. */
export const platformBackupWorkspaceSchema = z.strictObject({ workspace_id: z.uuid(), workspace_name: z.string(), customer_id, scheduled, drill, watch, manual })
export type PlatformBackupWorkspace = z.infer<typeof platformBackupWorkspaceSchema>

/** A page of workspaces, and the control plane's own backup evidence (`control`). */
export const platformBackupStatusSchema = platformListSchema(platformBackupWorkspaceSchema).extend({
  checked_at: platformInstantSchema,
  control: backupStatusSchema.shape.control,
})
export type PlatformBackupStatus = z.infer<typeof platformBackupStatusSchema>

export const platformWorkspaceBackupsInputSchema = z.strictObject({})
export type PlatformWorkspaceBackupsInput = z.infer<typeof platformWorkspaceBackupsInputSchema>

/** The verified backups of one shared workspace (at most the console's 100), their unused restore approvals and the restores started from them, and whether a backup can start now. */
export const platformWorkspaceBackupsSchema = sharedBackupListSchema
export type PlatformWorkspaceBackups = z.infer<typeof platformWorkspaceBackupsSchema>
