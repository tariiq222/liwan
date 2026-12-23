// Real PostgreSQL: a paid reconfiguration of a workspace is delivered while an on-demand backup of the same workspace runs, as it is beside
// the scheduled capture. A running job of any other kind still holds it back. Gated on CONTROL_TEST_DATABASE_URL.
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { scratchUrl, seedOrder, setupScratch } from './shared-subscription-reconfigure.test.js'
import { processFulfillmentOutbox } from '../commercial/fulfillment.js'
import { dispatchSharedOnce } from '../shared/job-dispatcher.js'

describe.skipIf(!scratchUrl)('a paid reconfiguration beside another running job of its workspace', () => {
  const pool = new Pool({ connectionString: scratchUrl })
  beforeAll(() => setupScratch(pool))
  beforeEach(async () => { await pool.query('TRUNCATE shared_job_events, shared_jobs CASCADE') })
  // The running rows must not hold back the suites that share this database.
  afterAll(async () => { await pool.query('TRUNCATE shared_job_events, shared_jobs CASCADE'); await pool.end() })

  async function paidBeside(operation: 'capture' | 'backup') {
    const seeded = await seedOrder(pool)
    await processFulfillmentOutbox(pool, { limit: 100 })
    const id = (await pool.query('SELECT job_id AS id FROM fulfillment_effects WHERE order_id=$1', [seeded.order])).rows[0].id as string
    await pool.query("UPDATE shared_jobs SET state='failed' WHERE state='queued' AND id<>$1", [id])
    const beside = randomUUID()
    await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,fence,lease_until)
      VALUES($1::uuid,$2,$1::text,$3,$4,'platform',7,'Beside','running',$5,1,clock_timestamp()+interval '60 seconds')`, [beside, seeded.tenant, { operation, requestId: beside }, 'a'.repeat(64), randomUUID()])
    const subscriptionRunner = vi.fn(async () => seeded.receipt)
    const result = await dispatchSharedOnce(pool, { observe: vi.fn(), applyFenced: vi.fn(), subscriptionRunner: subscriptionRunner as never })
    const state = async (job: string) => (await pool.query('SELECT state FROM shared_jobs WHERE id=$1', [job])).rows[0].state
    const applied = (await pool.query('SELECT applied_revision_id AS id FROM subscriptions WHERE id=$1', [seeded.subscription])).rows[0].id
    return { seeded, result, subscriptionRunner, applied, states: { reconfigure: await state(id), beside: await state(beside) } }
  }

  it('is dispatched and applied while an on-demand backup runs', async () => {
    const { seeded, result, applied, states } = await paidBeside('capture')
    expect(result).toMatchObject({ state: 'verified' })
    expect(applied).toBe(seeded.target)
    expect(states).toEqual({ reconfigure: 'verified', beside: 'running' })
  })

  it('waits while a job of another kind runs', async () => {
    const { seeded, result, subscriptionRunner, applied, states } = await paidBeside('backup')
    expect(result).toEqual({ state: 'idle' })
    expect(subscriptionRunner).not.toHaveBeenCalled()
    expect(applied).toBe(seeded.previous)
    expect(states).toEqual({ reconfigure: 'queued', beside: 'running' })
  })
})
