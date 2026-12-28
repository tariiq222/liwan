import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { migrateBelow } from '../../__tests__/helpers/migrations.js'
import { url } from './support-surface.js'

describe.skipIf(!url)('paired demo schema upgrade', () => {
  const dbName = `liwan_control_scratch_demoproofs${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool, created = false
  const requestId = randomUUID(), deliveryId = randomUUID(), digest = Buffer.alloc(32, 1)
  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
    await migrateBelow(pool, 109)
    await pool.query(`INSERT INTO demo_requests(id,email_key,name,company,email,mobile,lang,intake_state,lead_id)
      VALUES($1,$2,'Sara','Co','sara@company.example.com','+966500000001','ar','received',1)`, [requestId, digest])
    await pool.query("INSERT INTO demo_codes(exact_email_key,code_digest,expires_at) VALUES($1,$1,now() + interval '10 minutes')", [digest])
    await pool.query('INSERT INTO demo_deliveries(id,email_key,address_key) VALUES($1,$2,$2)', [deliveryId, digest])
    await migrate(pool)
  })
  afterAll(async () => {
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })
  it('invalidates legacy email-only codes while preserving the lead and all delivery budget history', async () => {
    expect((await pool.query('SELECT * FROM demo_codes')).rows).toEqual([])
    expect((await pool.query('SELECT id,lead_id,email_verified_at FROM demo_requests')).rows).toEqual([{ id: requestId, lead_id: 1, email_verified_at: null }])
    expect((await pool.query('SELECT id,recipient_key,channel FROM demo_deliveries')).rows).toEqual([{ id: deliveryId, recipient_key: digest, channel: 'email' }])
    expect((await pool.query("SELECT column_name FROM information_schema.columns WHERE table_name='demo_codes' ORDER BY column_name")).rows.map(x => x.column_name))
      .toEqual(['attempts', 'channel', 'code_digest', 'expires_at', 'issued_at', 'recipient_key', 'request_id'])
  })
  it('rejects an unknown channel, duplicate proof and missing request', async () => {
    const insert = (id: string | null, channel: string) => pool.query(`INSERT INTO demo_codes(request_id,channel,recipient_key,code_digest,expires_at)
      VALUES($1,$2,$3,$3,now() + interval '10 minutes')`, [id, channel, digest])
    await expect(insert(requestId, 'voice')).rejects.toMatchObject({ code: '23514' })
    await expect(insert(null, 'email')).rejects.toMatchObject({ code: '23502' })
    await expect(insert(randomUUID(), 'email')).rejects.toMatchObject({ code: '23503' })
    await insert(requestId, 'email')
    await expect(insert(requestId, 'email')).rejects.toMatchObject({ code: '23505' })
    await pool.query('DELETE FROM demo_codes')
  })
  it('permits separate email and SMS proofs on the request through the existing runtime grants', async () => {
    await pool.query('SET ROLE liwan_control_app')
    try {
      for (const channel of ['email', 'sms']) await pool.query(`INSERT INTO demo_codes(request_id,channel,recipient_key,code_digest,expires_at)
        VALUES($1,$2,$3,$3,now() + interval '10 minutes')`, [requestId, channel, digest])
      await pool.query('UPDATE demo_requests SET email_verified_at=now() WHERE id=$1', [requestId])
      expect((await pool.query('SELECT channel FROM demo_codes ORDER BY channel')).rows).toEqual([{ channel: 'email' }, { channel: 'sms' }])
    } finally { await pool.query('RESET ROLE') }
  })
})
