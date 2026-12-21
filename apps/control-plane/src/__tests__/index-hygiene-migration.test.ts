import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate, transaction } from '../db.js'
import { PENDING_STATUS_SQL } from '../entitlements/lifecycle.js'
import { NEXT_SHARED_JOB_SQL } from '../shared/job-dispatcher.js'
import { EXPIRE_SHARED_LEASES_SQL } from '../shared/job-worker.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema_089 index hygiene and invoice number width', () => {
  const dbName = `liwan_control_scratch_idxhyg${randomUUID().slice(0, 8).replace(/-/g, '')}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    await migrate(pool)
    // One job per binding. Most running leases are far in the future; exactly one is due now.
    await pool.query(`INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled)
      SELECT md5('index_fixture_' || n)::uuid,'Index fixture','saas','shared_managed','index_fixture_' || n,true
      FROM generate_series(1,11000) AS g(n);
      INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision)
      SELECT id,inventory_target,inventory_target,inventory_target,inventory_target,true,1 FROM tenants;
      INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,lease_until)
      SELECT gen_random_uuid(),md5('index_fixture_' || n)::uuid,'fixture','{"operation":"reconfigure","restore":true}',repeat('a',64),
        'index-fixture',1,'Index fixture',CASE WHEN n<=10000 THEN 'running' ELSE 'queued' END,
        CASE WHEN n<=10000 THEN gen_random_uuid() END,
        CASE WHEN n<=10000 THEN now() + (n - 1) * interval '1 hour' END
      FROM generate_series(1,11000) AS g(n);
      INSERT INTO customers(id,name,tenant_id) SELECT gen_random_uuid(),'Index fixture',id FROM tenants;
      INSERT INTO subscriptions(id,customer_id,tenant_id,state)
      SELECT gen_random_uuid(),c.id,c.tenant_id,'active' FROM customers c;
      UPDATE entitlement_state st SET status_pushed=NULL FROM tenants t WHERE t.id=st.control_tenant_id AND t.inventory_target LIKE '%0';
      ANALYZE tenants, shared_registry_bindings, shared_jobs, subscriptions, entitlement_state`)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })

  async function explain(client: Pick<Pool, 'query'>, sql: string, params: unknown[] = []) {
    const result = await client.query<{ 'QUERY PLAN': string }>(`EXPLAIN ${sql}`, params)
    return result.rows.map(row => row['QUERY PLAN']).join('\n')
  }

  it('serves the real dispatcher queue pick from the queued index', async () => {
    const plan = await explain(pool, NEXT_SHARED_JOB_SQL)
    expect(plan, plan).toContain('shared_jobs_queued_idx')
  })
  it('range-scans only the expired running leases in the real sweep', async () => {
    const plan = await explain(pool, EXPIRE_SHARED_LEASES_SQL)
    expect(plan, plan).toMatch(/shared_jobs_running_lease_idx[^\n]*\n\s+Index Cond: \(lease_until <= now\(\)\)/)
    expect(plan, plan).not.toContain('Seq Scan on shared_jobs')
  })
  it('serves the real pending tenant-status scan from its partial index', async () => {
    const plan = await explain(pool, PENDING_STATUS_SQL)
    expect(plan, plan).toContain('entitlement_state_status_pending')
    expect(plan, plan).not.toContain('Seq Scan on entitlement_state')
  })
  it('provides indexes for state counts, effect job lookups, and nonce expiry', async () => {
    // These index eligibility probes have no production selectivity requirement.
    await transaction(pool, async client => {
      await client.query('SET LOCAL enable_seqscan=off')
      expect(await explain(client, 'SELECT count(*) FROM shared_jobs WHERE state=ANY($1)', [['queued', 'running']])).toContain('shared_jobs_state_idx')
      expect(await explain(client, 'SELECT 1 FROM fulfillment_effects WHERE job_id=$1', [randomUUID()])).toContain('fulfillment_effects_job_idx')
      expect(await explain(client, 'DELETE FROM service_nonces WHERE expires_at < now()')).toContain('service_nonces_expires_idx')
    })
  })

  it('stores full, distinct invoice numbers across 999999 on issue by insert and update', async () => {
    await transaction(pool, async client => {
      const issuedBefore = randomUUID(), draft = randomUUID(), issuedAfter = randomUUID()
      const { id: subscription, customer_id: customer } = (await client.query('SELECT id, customer_id FROM subscriptions LIMIT 1')).rows[0]
      const insert = `INSERT INTO invoices(id,customer_id,subscription_id,kind,status,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end)
        VALUES($1,$2,$3,'initial',$4,'SAR',2,100,15,115,'2026-01-01','2026-02-01')`
      await client.query("SELECT setval('invoice_number_seq', 999999, false)")
      await client.query(insert, [issuedBefore, customer, subscription, 'issued'])
      await client.query(insert, [draft, customer, subscription, 'draft'])
      await client.query("UPDATE invoices SET status='issued' WHERE id=$1", [draft])
      await client.query(insert, [issuedAfter, customer, subscription, 'issued'])
      const { rows } = await client.query<{ number: string }>('SELECT number FROM invoices WHERE id=ANY($1::uuid[]) ORDER BY array_position($1::uuid[], id)', [[issuedBefore, draft, issuedAfter]])
      expect(rows.map(row => row.number)).toEqual([
        expect.stringMatching(/^NSQ-\d{4}-999999$/),
        expect.stringMatching(/^NSQ-\d{4}-1000000$/),
        expect.stringMatching(/^NSQ-\d{4}-1000001$/),
      ])
    })
  })
})
