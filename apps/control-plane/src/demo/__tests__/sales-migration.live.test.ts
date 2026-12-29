import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { migrateBelow } from '../../__tests__/helpers/migrations.js'
import { enqueueOutbox } from '../../commercial/outbox.js'
import { activeSession, receivedRequest, url } from './support-surface.js'

describe.skipIf(!url)('sales consent boundary upgrade', () => {
  const name = `liwan_control_scratch_demosales_${randomUUID().slice(0, 8)}`
  const withDb = (db: string) => { const u = new URL(url!); u.pathname = `/${db}`; return u.toString() }
  let pool: Pool, created = false
  let live: Awaited<ReturnType<typeof activeSession>>
  const oldPending = randomUUID()
  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${name}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(name) })
    await migrateBelow(pool, 113)
    const request = await receivedRequest(pool, 'original@company.example.test')
    live = await activeSession(pool, request)
    for (let n = 0; n < 2; n++) {
      const id = randomUUID()
      await pool.query('INSERT INTO demo_quotes(id,request_id,message) VALUES($1,$2,$3)', [id, request.id, 'old private text'])
      await enqueueOutbox(pool, { kind: 'demo.quote', aggregate_id: request.id, dedupe_key: id, payload: { request_id: request.id } })
    }
    await pool.query("INSERT INTO demo_requests(id,email_key,name,company,email,mobile,lang) VALUES($1,$2,'Old Name','Old Co','old@company.example.test','+966500000001','ar')", [oldPending, Buffer.alloc(32, 2)])
    await enqueueOutbox(pool, { kind: 'demo.intake', aggregate_id: oldPending, dedupe_key: 'intake', payload: { request_id: oldPending } })
  })
  afterAll(async () => {
    await pool?.end()
    if (created) { const admin = new Pool({ connectionString: withDb('postgres') }); try { await admin.query(`DROP DATABASE ${name}`) } finally { await admin.end() } }
  })

  it('refuses pending legacy jobs atomically instead of cancelling valid work or deleting contact data', async () => {
    await expect(migrate(pool)).rejects.toThrow('demo sales upgrade requires all pending registration and quote deliveries to settle')
    expect((await pool.query("SELECT kind,status FROM commercial_outbox WHERE kind IN ('demo.intake','demo.quote') ORDER BY kind")).rows).toEqual([
      { kind: 'demo.intake', status: 'pending' }, { kind: 'demo.quote', status: 'pending' }, { kind: 'demo.quote', status: 'pending' },
    ])
    expect((await pool.query('SELECT intake_state,name,company,email,mobile,purged_at FROM demo_requests WHERE id=$1', [oldPending])).rows).toEqual([{ intake_state: 'pending', name: 'Old Name', company: 'Old Co', email: 'old@company.example.test', mobile: '+966500000001', purged_at: null }])
    expect((await pool.query('SELECT message FROM demo_quotes')).rows).toEqual([{ message: 'old private text' }, { message: 'old private text' }])
  })
  it('upgrades only after legacy settlement, preserving all receipts, original contacts and running demos', async () => {
    // Represents settlement by the prior service. No delivery under the new consent is synthesized by the migration.
    await pool.query("UPDATE commercial_outbox SET status='done',processed_at=now() WHERE kind IN ('demo.intake','demo.quote')")
    await pool.query("UPDATE demo_requests SET intake_state='received',lead_id=7 WHERE id=$1", [oldPending])
    await migrate(pool)
    expect((await pool.query('SELECT state,registry_published FROM demo_sessions WHERE id=$1', [live.id])).rows).toEqual([{ state: 'active', registry_published: true }])
    expect((await pool.query('SELECT company,activity,contact,contact_name,contact_mobile FROM demo_quotes')).rows).toEqual([
      { company: null, activity: null, contact: null, contact_name: null, contact_mobile: null },
      { company: null, activity: null, contact: null, contact_name: null, contact_mobile: null },
    ])
    expect((await pool.query('SELECT name,company,email,mobile FROM demo_requests WHERE id=$1', [oldPending])).rows).toEqual([{ name: 'Old Name', company: 'Old Co', email: 'old@company.example.test', mobile: '+966500000001' }])
    expect((await pool.query("SELECT column_name FROM information_schema.columns WHERE table_name='demo_quotes' AND column_name='message'")).rows).toEqual([])
  })
  it('permits structured fields for the runtime role and guards one request after details are purged', async () => {
    const client = await pool.connect()
    try {
      await client.query('SET ROLE liwan_control_app')
      const insert = () => client.query("INSERT INTO demo_quotes(id,request_id,company,activity,contact,structured) VALUES($1,$2,'New Co','Retail','registered',true)", [randomUUID(), oldPending])
      await insert()
      await client.query('UPDATE demo_quotes SET company=NULL,activity=NULL,contact=NULL WHERE structured')
      await expect(insert()).rejects.toMatchObject({ code: '23505' })
    } finally { await client.query('RESET ROLE'); client.release() }
  })
})
