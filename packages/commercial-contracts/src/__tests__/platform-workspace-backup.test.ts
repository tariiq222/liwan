import { randomUUID } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import { AUDIT_ACTIONS } from '../audit'
import {
  platformWorkspaceBackupRefusalSchema, platformWorkspaceBackupStartInputSchema, platformWorkspaceBackupStartSchema, platformWorkspaceBackupStateInputSchema, platformWorkspaceBackupStateSchema,
} from '../platform/index'
import { PLATFORM_AUDIT_REASON_ACTIONS } from '../platform/read/audit'
import { sharedJobSchema, sharedReceiptSchema } from '../shared/provisioning'

const at = '2026-12-23T09:00:00.000Z'
const reason = 'Before the customer imports its files'

describe('platform workspace backup contracts', () => {
  it('takes a request id, lower-cased, and a reason, and nothing that names an operation or a tenant', () => {
    const request_id = randomUUID()
    expect(platformWorkspaceBackupStartInputSchema.parse({ request_id: request_id.toUpperCase(), reason: `  ${reason}  ` })).toEqual({ request_id, reason })
    for (const input of [{ reason }, { request_id }, { request_id: 'one', reason }, { request_id, reason: 'no' }, { request_id, reason, operation: 'restore' }, { request_id, reason, tenant_id: randomUUID() }]) {
      expect(platformWorkspaceBackupStartInputSchema.safeParse(input).success, JSON.stringify(input)).toBe(false)
    }
    expect(platformWorkspaceBackupStateInputSchema.safeParse({ reason }).success).toBe(false)
  })

  it('answers with the operation and its state only', () => {
    const answer = { operation_id: randomUUID(), state: 'queued', replay: false }
    expect(platformWorkspaceBackupStartSchema.parse(answer)).toEqual(answer)
    expect(platformWorkspaceBackupStartSchema.safeParse({ ...answer, state: 'needs_intervention' }).success).toBe(false)
    expect(platformWorkspaceBackupStartSchema.safeParse({ ...answer, database: 'x' }).success).toBe(false)
  })

  it('carries the state by codes, dates and ids, and refuses a host, a database, free text or the typed reason', () => {
    const latest = { operation_id: randomUUID(), state: 'failed', requested_at: at, captured_at: null, error_code: 'workspace_held', requested_by_user_id: 7 }
    const start = { allowed: false, reason: 'shared_backup_in_progress', operation_id: randomUUID() }
    expect(platformWorkspaceBackupStateSchema.parse({ start, latest })).toEqual({ start, latest })
    expect(platformWorkspaceBackupStateSchema.parse({ start: { allowed: true, reason: null, operation_id: null }, latest: null }).latest).toBeNull()
    for (const extra of [{ host: 'a.example' }, { database: 'x' }, { reason }, { digest: 'a'.repeat(64) }, { error_code: 'lost /srv/db' }]) {
      expect(platformWorkspaceBackupStateSchema.safeParse({ start, latest: { ...latest, ...extra } }).success, JSON.stringify(extra)).toBe(false)
    }
    expect(platformWorkspaceBackupStateSchema.safeParse({ start: { ...start, reason: 'other' }, latest }).success).toBe(false)
    expect(platformWorkspaceBackupRefusalSchema.options).toContain('backup_rate_limited')
  })

  it('is a shared job of its own, with a receipt and four audit actions whose reasons are not shown', () => {
    const binding = { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 }
    const job = { schemaVersion: 1, operation: 'capture', requestId: randomUUID(), binding }
    expect(sharedJobSchema.parse(job)).toEqual(job)
    expect(sharedJobSchema.safeParse({ ...job, approvalId: randomUUID() }).success).toBe(false)
    expect(sharedReceiptSchema.safeParse({ schemaVersion: 1, operation: 'capture', binding, businessKey: 'k', payloadDigest: 'a'.repeat(64), attemptId: randomUUID(), sequence: 2, status: 'verified' }).success).toBe(true)
    const actions = AUDIT_ACTIONS.filter(action => action.startsWith('workspace_backup.'))
    expect(actions).toEqual(['workspace_backup.failed', 'workspace_backup.finished', 'workspace_backup.requested', 'workspace_backup.started'])
    expect(actions.filter(action => PLATFORM_AUDIT_REASON_ACTIONS.includes(action))).toEqual([])
  })
})
