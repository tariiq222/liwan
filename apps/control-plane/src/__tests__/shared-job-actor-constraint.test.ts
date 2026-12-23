// Real PostgreSQL: schema_101 lets the request tables of a shared job's recovery and abandonment hold the host operator
// (issuer 'operator', uid 0) and nobody else with a uid below 1. Gated on CONTROL_TEST_DATABASE_URL.
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { migrate } from '../db.js'
import { vendorActorIssuer } from '../admin-auth/grants.js'
import { vendorAccount } from './helpers/vendor-session.js'
import { sharedTenantWithBinding, stuckBackupJob } from './helpers/stuck-shared-job.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url) {
  const parsed = new URL(url)
  if (!['127.0.0.1', 'localhost', '::1'].includes(parsed.hostname) || !/^liwan_control_scratch_[a-z0-9]+$/.test(parsed.pathname.slice(1))) throw new Error('CONTROL_TEST_DATABASE_URL must select a unique loopback liwan_control_scratch database')
}
if (!url) describe.skip('shared job request actor constraint (requires CONTROL_TEST_DATABASE_URL)', () => {})
else describe('shared job request actor constraint', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  const vendorOperator = { issuer: vendorActorIssuer('actor-constraint-installation'), actorUid: 7 }
  let jobId = ''

  beforeAll(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('TRUNCATE tenants, catalog_entries CASCADE')
    await pool.query('TRUNCATE vendor_accounts CASCADE')
    await pool.query('TRUNCATE service_nonces, audit_events, operation_events, operations, restore_approvals')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
    jobId = await stuckBackupJob(pool, await sharedTenantWithBinding(pool, vendorOperator, 'actorck'), vendorOperator)
  })
  afterAll(async () => { await pool.end() })

  it.each(['shared_job_recoveries', 'shared_job_abandonments'])('%s accepts operator/0 and a positive uid, and refuses every other uid below 1', async table => {
    const insert = (issuer: string, uid: number) => pool.query(`INSERT INTO ${table}(job_id,issuer,actor_uid,reason) VALUES($1,$2,$3,'Constraint check')`, [jobId, issuer, uid])
    const clear = () => pool.query(`DELETE FROM ${table} WHERE job_id=$1`, [jobId])
    await insert('operator', 0); await clear()
    await insert(vendorOperator.issuer, 7); await clear()
    await insert('operator', 3); await clear()
    await expect(insert(vendorOperator.issuer, 0)).rejects.toThrow(`${table}_actor_uid_check`)
    await expect(insert('operator', -1)).rejects.toThrow(`${table}_actor_uid_check`)
    await expect(insert(vendorOperator.issuer, -1)).rejects.toThrow(`${table}_actor_uid_check`)
    expect((await pool.query(`SELECT 1 FROM ${table} WHERE job_id=$1`, [jobId])).rowCount).toBe(0)
  })

  it('keeps the host operator out of the legacy operations table except as uid 0 on a read kind', async () => {
    const tenantId = (await pool.query('SELECT id FROM tenants LIMIT 1')).rows[0].id
    const insert = (issuer: string, uid: number, type: string) => pool.query("INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,request_id,reason,payload,payload_digest) VALUES($1,$2,$3,$4,$5,$6,'Constraint check','{}','constraint-check')", [randomUUID(), tenantId, uid, issuer, type, randomUUID()])
    await expect(insert('operator', 0, 'restore')).rejects.toThrow('operations_host_operator_kind_check')
    await expect(insert('operator', 3, 'tenant.inspect')).rejects.toThrow('operations_host_operator_kind_check')
    await insert('operator', 0, 'tenant.inspect')
    await insert(vendorOperator.issuer, 7, 'restore')
  })
})
