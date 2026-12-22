// Real PostgreSQL: the break-glass CLI's host operator (operator/0) is accepted by the request gate of a stuck shared job's
// recovery and abandonment only, on a saas tenant with operations enabled; every other gate and actor keeps its refusal.
// Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { migrate, transaction } from '../db.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { requestSharedJobAbandon } from '../shared/job-abandon.js'
import { requestSharedJobRecovery } from '../shared/job-recovery.js'
import { enqueueSharedJob, requireJobAuthority, requireJobRequestAuthority } from '../shared/job-store.js'
import { approveOdooRestore } from '../shared/odoo-backup.js'
import type { SharedRuntimeConfig } from '../shared/runtime-config.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { vendorAccount } from './helpers/vendor-session.js'
import { sharedTenantWithBinding, stuckBackupJob } from './helpers/stuck-shared-job.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
if (!url) describe.skip('shared job host operator (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('shared job host operator', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const issuer = vendorActorIssuer('host-operator-installation')
  const vendorOperator = { issuer, actorUid: 7 }
  const reason = 'Break-glass from the host'
  let tenant = ''
  const requestAuthority = (controlTenant: string, actor: { issuer: string; actorUid: number }) => transaction(pool, client => requireJobRequestAuthority(client, controlTenant, actor))
  const authority = (controlTenant: string, actor: { issuer: string; actorUid: number }) => transaction(pool, client => requireJobAuthority(client, controlTenant, actor))

  beforeAll(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('TRUNCATE tenants, catalog_entries CASCADE')
    await pool.query('TRUNCATE vendor_accounts CASCADE')
    await pool.query('TRUNCATE service_nonces, audit_events, operation_events, operations, restore_approvals')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
    await vendorAccount(pool, ['support'], 9)
    tenant = await sharedTenantWithBinding(pool, vendorOperator, 'hostop')
  })
  afterAll(async () => { await pool.end() })

  it('accepts the host operator at the request gate on a saas tenant with operations enabled', async () => {
    await expect(requestAuthority(tenant, hostOperatorActor())).resolves.toBeUndefined()
  })
  it('refuses operator/0 at every other gate: the job authority, enqueueing and a restore approval', async () => {
    const hostOperator = hostOperatorActor()
    await expect(authority(tenant, hostOperator)).rejects.toThrow('shared_job_forbidden')
    await expect(authority(tenant, { issuer: 'operator', actorUid: 0 })).rejects.toThrow('shared_job_forbidden')
    await expect(enqueueSharedJob(pool, tenant, hostOperator, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, reason)).rejects.toThrow('shared_job_forbidden')
    await expect(approveOdooRestore(pool, {} as SharedRuntimeConfig, hostOperator, tenant, { backup_id: randomUUID(), reason })).rejects.toThrow('shared_job_forbidden')
    expect((await pool.query('SELECT 1 FROM shared_jobs WHERE control_tenant_id=$1 AND actor_uid=0', [tenant])).rowCount).toBe(0)
  })
  it('refuses the host operator on a non-saas tenant and on one with operations disabled', async () => {
    const nonSaas = randomUUID(), disabled = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES ($1,'Local tenant','non_saas','customer_hosted','scratch-one',true)", [nonSaas])
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,operations_enabled) VALUES ($1,'Paused tenant','saas','shared_managed','paused-gate','live-v1','core',false)", [disabled])
    for (const other of [nonSaas, disabled]) {
      await expect(requestAuthority(other, hostOperatorActor())).rejects.toThrow('tenant_operations_unavailable')
      await expect(requestSharedJobAbandon(pool, other, randomUUID(), hostOperatorActor(), reason)).rejects.toThrow('tenant_operations_unavailable')
      await expect(requestSharedJobRecovery(pool, other, randomUUID(), hostOperatorActor(), reason)).rejects.toThrow('tenant_operations_unavailable')
    }
  })
  it('still refuses every other actor at the request gate: operator issuer with another uid, a vendor actor without the capability, uid 0 under the vendor issuer', async () => {
    await expect(requestAuthority(tenant, { issuer: 'operator', actorUid: 1 })).rejects.toThrow('shared_job_forbidden')
    await expect(requestAuthority(tenant, { issuer, actorUid: 9 })).rejects.toThrow('shared_job_forbidden')
    await expect(requestAuthority(tenant, { issuer, actorUid: 0 })).rejects.toThrow('shared_job_forbidden')
    await expect(requestAuthority(tenant, { issuer: '', actorUid: 0 })).rejects.toThrow('shared_job_forbidden')
    await expect(requestAuthority(tenant, vendorOperator)).resolves.toBeUndefined()
  })
  const auditActors = async (action: string, subject: string) => (await pool.query('SELECT actor FROM audit_events WHERE action=$1 AND subject=$2', [action, subject])).rows
  it('lets the host operator request abandon and recovery of a stuck job, one audit row each under the CLI actor it names', async () => {
    const abandoned = await stuckBackupJob(pool, tenant, vendorOperator)
    expect(await requestSharedJobAbandon(pool, tenant, abandoned, hostOperatorActor(), reason, 'cli:alice')).toEqual({ job_id: abandoned, state: 'pending', replay: false })
    expect(await requestSharedJobAbandon(pool, tenant, abandoned, hostOperatorActor(), reason, 'cli:alice')).toEqual({ job_id: abandoned, state: 'pending', replay: true })
    expect(await auditActors('shared_job.abandon_requested', abandoned)).toEqual([{ actor: 'cli:alice' }])
    expect((await pool.query('SELECT issuer,actor_uid::int AS uid FROM shared_job_abandonments WHERE job_id=$1', [abandoned])).rows).toEqual([{ issuer: 'operator', uid: 0 }])
    await pool.query("UPDATE shared_jobs SET state='verified',receipt='{\"schemaVersion\":1,\"status\":\"verified\"}'::jsonb WHERE id=$1", [abandoned])

    const recovered = await stuckBackupJob(pool, tenant, vendorOperator)
    expect(await requestSharedJobRecovery(pool, tenant, recovered, hostOperatorActor(), reason, 'cli:alice')).toEqual({ job_id: recovered, state: 'pending', replay: false })
    expect(await auditActors('shared_job.recovery_requested', recovered)).toEqual([{ actor: 'cli:alice' }])
    expect((await pool.query('SELECT issuer,actor_uid::int AS uid FROM shared_job_recoveries WHERE job_id=$1', [recovered])).rows).toEqual([{ issuer: 'operator', uid: 0 }])
  })
  it('keeps the actor label as the audit actor when no audit actor is given, as the HTTP routes call them', async () => {
    const own = await sharedTenantWithBinding(pool, vendorOperator, 'hostlabel')
    const abandoned = await stuckBackupJob(pool, own, vendorOperator)
    await requestSharedJobAbandon(pool, own, abandoned, vendorOperator, reason)
    expect(await auditActors('shared_job.abandon_requested', abandoned)).toEqual([{ actor: 'account:7' }])
    await pool.query("UPDATE shared_jobs SET state='verified',receipt='{\"schemaVersion\":1,\"status\":\"verified\"}'::jsonb WHERE id=$1", [abandoned])
    const recovered = await stuckBackupJob(pool, own, vendorOperator)
    await requestSharedJobRecovery(pool, own, recovered, vendorOperator, reason)
    expect(await auditActors('shared_job.recovery_requested', recovered)).toEqual([{ actor: 'account:7' }])
  })
})
