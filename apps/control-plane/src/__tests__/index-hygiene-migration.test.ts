import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool, type PoolClient } from 'pg'
import { migrate } from '../db.js'
import { suspensionReasonSql, tenantStatusSql } from '../commercial/suspension.js'
import { url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema_088 index hygiene and invoice number width', () => {
  const dbName = `liwan_control_scratch_idxhyg${randomUUID().slice(0, 8).replace(/-/g, '')}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })

  /** The plan with sequential scans disabled: an index the planner can use at all is then chosen over a table scan. */
  async function plan(sql: string, params: unknown[] = []) {
    const client: PoolClient = await pool.connect()
    try {
      await client.query('SET enable_seqscan=off')
      const result = await client.query(`EXPLAIN ${sql}`, params)
      return result.rows.map(row => row['QUERY PLAN']).join('\n')
    } finally { client.release() }
  }

  it('serves the dispatcher queue pick from the queued index', async () => {
    const text = await plan(`SELECT queued.id FROM shared_jobs queued WHERE queued.state='queued'
      AND (queued.lease_until IS NULL OR queued.lease_until<=clock_timestamp()) ORDER BY queued.created_at,queued.id LIMIT 1`)
    expect(text).toContain('shared_jobs_queued_idx')
  })
  it('serves the lease sweep and the operation feed state filter', async () => {
    expect(await plan("SELECT id FROM shared_jobs WHERE state='running' AND lease_until<=clock_timestamp()")).toContain('shared_jobs_running_lease_idx')
    expect(await plan('SELECT count(*) FROM shared_jobs WHERE state=ANY($1)', [['queued', 'running']])).toContain('shared_jobs_state_idx')
  })
  it('indexes the effect job, the nonce expiry and the pending tenant-status scan', async () => {
    expect(await plan('SELECT 1 FROM fulfillment_effects WHERE job_id=$1', [randomUUID()])).toContain('fulfillment_effects_job_idx')
    expect(await plan('DELETE FROM service_nonces WHERE expires_at < now()')).toContain('service_nonces_expires_idx')
    const pending = await plan(`SELECT s.id FROM subscriptions s WHERE (s.tenant_status_pushed IS DISTINCT FROM ${tenantStatusSql('s')}
      OR s.tenant_suspension_reason_pushed IS DISTINCT FROM ${suspensionReasonSql('s')})
      AND (s.tenant_status_next_at IS NULL OR s.tenant_status_next_at <= now())
      ORDER BY s.tenant_status_next_at NULLS FIRST, s.id LIMIT 5`)
    expect(pending).toContain('subscriptions_tenant_status_pending')
  })

  it('does not truncate the invoice number past six digits', async () => {
    const client = await pool.connect()
    try {
      await client.query('BEGIN')
      const numbers: string[] = []
      for (const value of [1, 999999, 1000000, 10000000]) {
        await client.query('SELECT setval(\'invoice_number_seq\', $1, false)', [value])
        numbers.push((await client.query('SELECT invoice_next_number() AS number')).rows[0].number.replace(/^NSQ-\d{4}-/, ''))
      }
      await client.query('ROLLBACK')
      expect(numbers).toEqual(['000001', '999999', '1000000', '10000000'])
    } finally { client.release() }
  })
  it('lets the invoice trigger assign numbers through the shared function', async () => {
    const definition = (await pool.query("SELECT pg_get_functiondef('invoice_guard'::regproc) AS sql")).rows[0].sql as string
    expect(definition).toContain('invoice_next_number()')
    expect(definition).not.toContain('lpad')
  })
})
