import { describe, expect, it } from 'vitest'
import { PLATFORM_READ_PAGE_SIZE } from '../platform/read/common.js'
import { PLATFORM_BACKUP_MAX_RESTORES, platformBackupStatusSchema, platformBackupWorkspaceSchema, platformWorkspaceBackupsInputSchema, platformWorkspaceBackupsSchema } from '../platform/read/backups.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const evidence = {
  scheduled: { state: 'reported', reported_at: at, captured_at: at, outcome: 'captured', daily: 'ok', prune: 'ok', storage: 'offsite', rpo_breached: false },
  drill: { finished_at: at, captured_at: at, verified: true, elapsed_seconds: 73 },
  watch: { checked_at: at, status: 'fresh' },
}
const workspace = { workspace_id: id, workspace_name: 'Acme', customer_id: null, ...evidence, manual: { backup_id: id, created_at: at } }
const status = { items: [workspace], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, checked_at: at, control: evidence }
const backups = {
  start: { allowed: false, reason: 'job_in_progress', job_id: id }, total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, truncated: false,
  items: [{ backup_id: id, job_id: id, created_at: at, started_by: 'Staff', approval: { approval_id: id, expires_at: at, approved_by: null }, restores: [{ job_id: id, approval_id: id, state: 'queued', created_at: at }] }],
}

describe('platform read contracts: backups', () => {
  it('accepts the status and refuses an extra key at every level', () => {
    expect(platformBackupStatusSchema.safeParse(status).success).toBe(true)
    expect(platformBackupStatusSchema.safeParse({ ...status, extra: 1 }).success).toBe(false)
    expect(platformBackupWorkspaceSchema.safeParse({ ...workspace, host: 'h' }).success).toBe(false)
    expect(platformBackupWorkspaceSchema.safeParse({ ...workspace, tenant_id: id }).success).toBe(false)
    expect(platformBackupWorkspaceSchema.safeParse({ ...workspace, drill: { ...evidence.drill, artifact_path: '/p' } }).success).toBe(false)
    expect(platformBackupWorkspaceSchema.safeParse({ ...workspace, manual: { backup_id: id, created_at: at, digest: 'd' } }).success).toBe(false)
    expect(platformBackupStatusSchema.safeParse({ ...status, control: { ...evidence, extra: 1 } }).success).toBe(false)
  })
  it('accepts a status with no control entry and no evidence', () => {
    expect(platformBackupStatusSchema.safeParse({ ...status, control: null, items: [{ ...workspace, drill: null, watch: null, manual: null }] }).success).toBe(true)
  })
  it('accepts the backups of a workspace and refuses an extra key in it or in its parts', () => {
    expect(platformWorkspaceBackupsSchema.safeParse(backups).success).toBe(true)
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, extra: 1 }).success).toBe(false)
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, items: [{ ...backups.items[0], artifact_path: '/p' }] }).success).toBe(false)
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, items: [{ ...backups.items[0], approval: { approval_id: id, expires_at: at, approved_by: null, reason: 'r' } }] }).success).toBe(false)
  })
  it('requires the truncated flag', () => {
    const { truncated: _truncated, ...without } = backups
    expect(platformWorkspaceBackupsSchema.safeParse(without).success).toBe(false)
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, truncated: true }).success).toBe(true)
  })
  it('is a page of at most 25 backups, each with at most 25 restores', () => {
    const [item] = backups.items
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, items: Array.from({ length: PLATFORM_READ_PAGE_SIZE }, () => item) }).success).toBe(true)
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, items: Array.from({ length: PLATFORM_READ_PAGE_SIZE + 1 }, () => item) }).success).toBe(false)
    const restore = item!.restores[0]
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, items: [{ ...item, restores: Array.from({ length: PLATFORM_BACKUP_MAX_RESTORES }, () => restore) }] }).success).toBe(true)
    expect(platformWorkspaceBackupsSchema.safeParse({ ...backups, items: [{ ...item, restores: Array.from({ length: PLATFORM_BACKUP_MAX_RESTORES + 1 }, () => restore) }] }).success).toBe(false)
  })
  it('takes a page for one workspace and nothing else', () => {
    expect(platformWorkspaceBackupsInputSchema.parse({})).toEqual({ page: 1 })
    expect(platformWorkspaceBackupsInputSchema.safeParse({ page: 2 }).success).toBe(true)
    expect(platformWorkspaceBackupsInputSchema.safeParse({ page: 0 }).success).toBe(false)
    expect(platformWorkspaceBackupsInputSchema.safeParse({ extra: 1 }).success).toBe(false)
  })
})
