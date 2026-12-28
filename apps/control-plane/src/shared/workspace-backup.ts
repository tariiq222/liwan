import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import type { PlatformWorkspaceBackupJobState, PlatformWorkspaceBackupRefusal } from '@liwan/commercial-contracts/platform'
import { actorLabel } from '../admin-auth/grants.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { isTenantRetiring } from '../commercial/tenant-deletion-read.js'
import { transaction } from '../db.js'
import { onSharedRuntime } from '../entitlements/source.js'
import { platformJobActor, type PlatformAuthority } from '../platform/actors.js'
import { findBlockingJob, lockTenantJobs, requireCaptureGrant } from './job-store.js'
import { bindJob, businessKey, payloadDigest } from './provisioning.js'
import { resolveRegistryBinding } from './registry-store.js'

type Db = Pick<Pool, 'query'>
type TenantFacts = { status: string; hosting_model: string; commercial_mode: string; operations_enabled: boolean }
type Refusal = { code: PlatformWorkspaceBackupRefusal; operation_id: string | null }

/** How many on-demand backups one workspace may have asked for in a window, whatever became of them. */
const LIMITS = [{ hours: 1, max: 3 }, { hours: 24, max: 6 }]
const RATE_LIMITED_STATUS = 429
const REFUSED_STATUS = 409

async function tenantFacts(db: Db, tenantId: string, lock = false): Promise<TenantFacts | undefined> {
  return (await db.query(`SELECT status,hosting_model,commercial_mode,operations_enabled FROM tenants WHERE id=$1${lock ? ' FOR SHARE' : ''}`, [tenantId])).rows[0]
}

/** Whether this workspace asked for as many backups as one of the windows allows. */
async function rateLimited(db: Db, tenantId: string): Promise<boolean> {
  for (const { hours, max } of LIMITS) {
    const asked = await db.query(`SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='capture'
      AND created_at>clock_timestamp()-$2::int*interval '1 hour'`, [tenantId, hours])
    if (asked.rows[0].n >= max) return true
  }
  return false
}

/** Why a backup of the workspace cannot start now; null when it can. The one rule for the request and for the state it is read from. */
async function refusalOf(db: Db, tenantId: string, tenant: TenantFacts): Promise<Refusal | null> {
  const refuse = (code: PlatformWorkspaceBackupRefusal, operation_id: string | null = null): Refusal => ({ code, operation_id })
  if (process.env.LIWAN_TENANCY_MODE !== 'shared') return refuse('shared_execution_unavailable')
  if (!process.env.LIWAN_BACKUP_SOCKET) return refuse('backup_unavailable')
  if (!onSharedRuntime(tenant.hosting_model)) return refuse('tenant_hosted_elsewhere')
  const binding = (await db.query('SELECT enabled,retired FROM shared_registry_bindings WHERE control_tenant_id=$1', [tenantId])).rows[0]
  if (tenant.status === 'deleting' || tenant.status === 'deleted' || binding?.retired || await isTenantRetiring(db, tenantId)) return refuse('tenant_retiring')
  if (tenant.commercial_mode !== 'saas' || !tenant.operations_enabled) return refuse('tenant_operations_unavailable')
  if (!binding?.enabled) return refuse('workspace_not_ready')
  const open = (await db.query("SELECT id FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='capture' AND state IN ('queued','running') LIMIT 1", [tenantId])).rows[0]
  if (open) return refuse('shared_backup_in_progress', open.id)
  const blocking = await findBlockingJob(db, tenantId, { aiPush: false })
  if (blocking) return refuse('shared_reconciliation_required', blocking)
  return await rateLimited(db, tenantId) ? refuse('backup_rate_limited') : null
}

/** What the grant check and the deletion guard of the database raise by name, with the status the caller gets. */
const RAISED = new Map([['shared_job_forbidden', 403], ['tenant_retiring', REFUSED_STATUS]])

export type WorkspaceBackupRequest = { tenant_id: string; request_id: string; actor: PlatformAuthority; reason: string }

/**
 * Queues one backup of a workspace for the shared worker, as a Liwan user: the only job a person of the platform API can start. The same
 * `request_id` by the same person is answered with the backup it already made, whatever has changed since; a refusal queues nothing.
 */
export async function requestWorkspaceBackup(pool: Pool, request: WorkspaceBackupRequest): Promise<{ id: string; state: PlatformWorkspaceBackupJobState; replay: boolean }> {
  const actor = platformJobActor(request.actor)
  try {
    return await transaction(pool, async client => {
      await requireCaptureGrant(client, actor)
      const tenant = await tenantFacts(client, request.tenant_id, true)
      if (!tenant) throw new CommercialHttpError('not_found', 404)
      // The request id is unique across workspaces, so it is locked before the workspace's own jobs.
      await client.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))', [`workspace-backup:${request.request_id}`])
      await lockTenantJobs(client, request.tenant_id)
      const made = (await client.query("SELECT id,state,control_tenant_id,issuer,actor_uid FROM shared_jobs WHERE payload->>'operation'='capture' AND payload->>'requestId'=$1", [request.request_id])).rows[0]
      if (made) {
        if (made.control_tenant_id !== request.tenant_id || made.issuer !== actor.issuer || Number(made.actor_uid) !== actor.actorUid) throw new CommercialHttpError('idempotency_conflict', REFUSED_STATUS)
        return { id: made.id, state: made.state, replay: true }
      }
      const refusal = await refusalOf(client, request.tenant_id, tenant)
      if (refusal) throw new CommercialHttpError(refusal.code, refusal.code === 'backup_rate_limited' ? RATE_LIMITED_STATUS : REFUSED_STATUS)
      return { id: await queueCapture(client, request, actor), state: 'queued', replay: false }
    })
  } catch (error) {
    const status = error instanceof Error ? RAISED.get(error.message) : undefined
    throw status ? new CommercialHttpError((error as Error).message, status) : error
  }
}

async function queueCapture(client: PoolClient, { tenant_id, request_id, reason }: WorkspaceBackupRequest, actor: ReturnType<typeof platformJobActor>): Promise<string> {
  const { enabled, ...binding } = await resolveRegistryBinding(client, tenant_id)
  if (!enabled) throw new CommercialHttpError('workspace_not_ready', REFUSED_STATUS)
  const job = bindJob({ schemaVersion: 1, operation: 'capture', requestId: request_id, binding })
  const id = randomUUID()
  await client.query('INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason) VALUES($1,$2,$3,$4,$5,$6,$7,$8)',
    [id, tenant_id, businessKey(job), job, payloadDigest(job), actor.issuer, actor.actorUid, reason])
  // The typed reason stays on the job: the console's audit list shows this column to every reader of it.
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)', [randomUUID(), actorLabel(actor), 'workspace_backup.requested', id, 'requested'])
  return id
}

/** Whether a backup of the workspace can start now, and its latest on-demand backup; null for an unknown workspace. */
export async function workspaceBackupState(pool: Pool, tenantId: string) {
  const tenant = await tenantFacts(pool, tenantId)
  if (!tenant) return null
  const refusal = await refusalOf(pool, tenantId, tenant)
  const latest = (await pool.query(`SELECT id,state,created_at,actor_uid,journal->>'captured_at' AS captured_at,journal->>'error_code' AS error_code
    FROM shared_jobs WHERE control_tenant_id=$1 AND payload->>'operation'='capture' ORDER BY created_at DESC,id DESC LIMIT 1`, [tenantId])).rows[0]
  return {
    start: { allowed: refusal === null, reason: refusal?.code ?? null, operation_id: refusal?.operation_id ?? null },
    latest: latest ? {
      operation_id: latest.id as string, state: latest.state as PlatformWorkspaceBackupJobState, requested_at: (latest.created_at as Date).toISOString(),
      captured_at: latest.captured_at as string | null, error_code: latest.error_code as string | null, requested_by_user_id: Number(latest.actor_uid),
    } : null,
  }
}
