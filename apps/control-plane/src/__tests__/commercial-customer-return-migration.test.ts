import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { loadMigrations, migrate } from '../db.js'
import { seedCharge, seedRelease, url } from './commercial-helpers.js'

const suite = url ? describe : describe.skip

suite('schema 102: a cancelled customer can return', () => {
  const dbName = `liwan_control_scratch_return${randomUUID().replace(/-/g, '').slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })
  beforeEach(async () => { await pool.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public') })

  /** A database that really stopped at 101: every earlier file applied as it is. */
  async function stateAt101() {
    await pool.query('CREATE TABLE schema_migrations(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
    const client = await pool.connect()
    try {
      for (const [version, body] of await loadMigrations()) {
        if (version > 101) continue
        await client.query('BEGIN')
        await client.query("SET LOCAL liwan.seal_payment_tokens = 'on'")
        await client.query(body)
        await client.query('INSERT INTO schema_migrations(version) VALUES($1)', [version])
        await client.query('COMMIT')
      }
    } finally { client.release() }
  }
  /** A subscription that ended before schema 074 recorded when: its time is unknown. */
  async function endedUnrecorded() {
    const customer = randomUUID(), id = randomUUID()
    await pool.query("INSERT INTO customers(id,name) VALUES($1,'Co')", [customer])
    await pool.query("INSERT INTO subscriptions(id,customer_id,state) VALUES($1,$2,'cancelled')", [id, customer])
    await pool.query('UPDATE subscriptions SET left_service_at=NULL WHERE id=$1', [id])
    return id
  }
  const ended = (id: string, at: string) => pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata,created_at) VALUES($1,'system','subscription.cancellation_effective',$2,'','{}',$3)", [randomUUID(), id, at])
  const row = async (id: string) => (await pool.query('SELECT state,left_service_at,target_revision_id,revision FROM subscriptions WHERE id=$1', [id])).rows[0]

  it('takes the time an old subscription left service from its log, and leaves it unknown without one', async () => {
    await stateAt101()
    const logged = await endedUnrecorded(), silent = await endedUnrecorded()
    await ended(logged, '2026-03-01T10:00:00Z'); await ended(logged, '2026-04-01T10:00:00Z')
    expect((await row(logged)).left_service_at).toBeNull()
    await migrate(pool)
    expect((await row(logged)).left_service_at).toEqual(new Date('2026-03-01T10:00:00Z'))
    expect((await row(silent)).left_service_at).toBeNull()
  })

  it('lets go of an opening order an ended subscription still waited for, so it is no return', async () => {
    await stateAt101()
    const id = await endedUnrecorded(), revision = randomUUID(), order = randomUUID()
    const release = await seedRelease(pool), agreement = randomUUID()
    await pool.query(`INSERT INTO agreements(id,customer_id,version,origin,status,digest,issued_at,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,term_months,recurring_minor,setup_fee_minor,currency,exponent,starts)
      SELECT $1,customer_id,1,'conversion','withdrawn',$2,now(),$3,1,0,0,0,'month',1,12,100,0,'SAR',2,'now' FROM subscriptions WHERE id=$4`, [agreement, 'f'.repeat(64), release, id])
    await pool.query("INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,1,'{}',$3,$4)", [revision, id, await seedCharge(pool, id), agreement])
    await pool.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
      SELECT $1,customer_id,id,'new',$3,$2,'paid','failed',$5,'fixture',100,'SAR',2 FROM subscriptions WHERE id=$4`, [order, revision, await seedCharge(pool, id), id, randomUUID()])
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1', [id, revision])
    const before = await row(id)
    await migrate(pool)
    expect(await row(id)).toMatchObject({ state: 'cancelled', target_revision_id: null, revision: before.revision + 1 })
  })
})
