import { z } from 'zod'
import { backupStatusSchema } from '../../backup-status.js'
import { sharedBackupListSchema } from '../../index.js'
import { platformInstantSchema, platformListSchema, platformPageInputSchema } from './common.js'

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

export const platformWorkspaceBackupsInputSchema = platformPageInputSchema
export type PlatformWorkspaceBackupsInput = z.infer<typeof platformWorkspaceBackupsInputSchema>

/** The most restores listed under one backup; the newest come first. */
export const PLATFORM_BACKUP_MAX_RESTORES = 25

const consoleBackup = sharedBackupListSchema.shape.items.element
const platformBackupSchema = consoleBackup.extend({ restores: z.array(consoleBackup.shape.restores.element).max(PLATFORM_BACKUP_MAX_RESTORES) })

/**
 * A page of the verified backups of one shared workspace, newest first, their unused restore approvals and the restores started from them, and
 * whether a backup can start now. The console lists at most its newest 100 (`BACKUP_LIST_LIMIT`), so a page past the fourth is empty even when
 * `total` counts older backups.
 */
export const platformWorkspaceBackupsSchema = platformListSchema(platformBackupSchema).extend({
  start: sharedBackupListSchema.shape.start,
  /** True when the answer leaves something out: the console's reader cut the backups at its cap, or a backup's restores were cut at `PLATFORM_BACKUP_MAX_RESTORES`. */
  truncated: z.boolean(),
})
export type PlatformWorkspaceBackups = z.infer<typeof platformWorkspaceBackupsSchema>
