import { z } from 'zod'

export const BACKUP_STATUS_PAGE_SIZE = 25

const time = z.iso.datetime()
export const backupOutcomeSchema = z.enum(['captured', 'failed', 'held', 'unknown'])
export const backupDailySchema = z.enum(['ok', 'owed', 'failed', 'unknown'])
export const backupPruneSchema = z.enum(['ok', 'failed', 'unknown'])
export const backupStorageSchema = z.enum(['local', 'offsite'])
const drillSchema = z.strictObject({
  finished_at: time,
  captured_at: time.nullable(),
  verified: z.boolean(),
  elapsed_seconds: z.number().nonnegative().nullable(),
})
const scheduledSchema = z.strictObject({
  state: z.enum(['reported', 'unknown', 'uncovered']),
  reported_at: time.nullable(),
  captured_at: time.nullable(),
  outcome: backupOutcomeSchema,
  daily: backupDailySchema,
  prune: backupPruneSchema,
  storage: backupStorageSchema.nullable(),
  rpo_breached: z.boolean().nullable(),
})
export const backupWatchSchema = z.strictObject({
  checked_at: time,
  status: z.enum(['fresh', 'stale', 'unknown', 'uncovered']),
})
const evidence = { scheduled: scheduledSchema, drill: drillSchema.nullable(), watch: backupWatchSchema.nullable() }
const workspaceSchema = z.strictObject({
  tenant_id: z.uuid(),
  tenant_name: z.string(),
  customer_id: z.uuid().nullable(),
  ...evidence,
  manual: z.strictObject({ backup_id: z.uuid(), created_at: time }).nullable(),
})

export const backupStatusSchema = z.strictObject({
  checked_at: time,
  control: z.strictObject(evidence).nullable(),
  items: z.array(workspaceSchema).max(BACKUP_STATUS_PAGE_SIZE),
  total: z.number().int().nonnegative(),
})
export type BackupStatus = z.infer<typeof backupStatusSchema>
