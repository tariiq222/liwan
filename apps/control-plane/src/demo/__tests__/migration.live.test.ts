import { randomBytes, randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { migrateBelow } from '../../__tests__/helpers/migrations.js'
import { emailKey, enterTokenHash, sealCredentials, sealEnterToken, statusDigest } from '../crypto.js'
import { demoHandler } from '../http.js'
import { demoStatus, redeem } from '../service.js'
import { runPass, withLease } from '../worker.js'
import { KEYS, SETTINGS, pretendHost, type PretendHost } from './support-engine.js'
import { fakeCrm, fakeMail, service, signed, url, seedDemoCrmReady } from './support-surface.js'

describe.skipIf(!url)('paired demo schema upgrade', () => {
  const dbName = `liwan_control_scratch_demoproofs${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool, created = false
  let host: PretendHost
  const sessionId = randomUUID(), sessionSlug = 'demo-0123456789ab'
  const legacy = (['pending', 'sealed', 'ready'] as const).map(state => ({ state, id: randomUUID(), statusSecret: randomBytes(32).toString('base64url'), token: randomBytes(32).toString('base64url') }))
  const requestId = randomUUID(), deliveryId = randomUUID(), digest = Buffer.alloc(32, 1)
  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName) })
    await migrateBelow(pool, 109)
    await pool.query(`INSERT INTO demo_requests(id,email_key,name,company,email,mobile,lang,intake_state,lead_id)
      VALUES($1,$2,'Sara','Co','sara@company.example.com','+966500000001','ar','received',1)`, [requestId, emailKey(KEYS, 'sara@company.example.com')])
    await pool.query("INSERT INTO demo_codes(exact_email_key,code_digest,expires_at) VALUES($1,$1,now() + interval '10 minutes')", [digest])
    await pool.query('INSERT INTO demo_deliveries(id,email_key,address_key) VALUES($1,$2,$2)', [deliveryId, digest])
    await pool.query(`INSERT INTO demo_sessions(id,request_id,email_key,slug,host,state,registry_published,database_verified_at,expires_at,applied_expires_at)
      VALUES($1,$2,$3,$4,$5,'active',true,now(),date_trunc('second',now()) + interval '24 hours',date_trunc('second',now()) + interval '24 hours')`,
      [sessionId, requestId, emailKey(KEYS, 'sara@company.example.com'), sessionSlug, `${sessionSlug}.demo.example.test`])
    for (const handoff of legacy) {
      const sealed = handoff.state !== 'pending'
      await pool.query(`INSERT INTO demo_handoffs(id,session_id,request_id,purpose,state,status_digest,status_expires_at,token_hash,credentials_box,enter_token_box,expires_at)
        VALUES($1,$2,$3,'reenter',$4,$5,now() + interval '10 minutes',$6,$7,$8,now() + interval '5 minutes')`,
        [handoff.id, sessionId, requestId, handoff.state, statusDigest(KEYS, handoff.statusSecret), sealed ? enterTokenHash(handoff.token) : null,
          sealed ? sealCredentials(KEYS, handoff.id, { login: 'sara@company.example.com', password: 'old-password', deviceToken: 'old-device' }) : null,
          sealed ? sealEnterToken(KEYS, handoff.id, handoff.token) : null])
    }
    host = await pretendHost()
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
  it('refuses the previously ready email-only token at credential redemption', async () => {
    expect(await redeem(pool, KEYS, { token: legacy.find(item => item.state === 'ready')!.token, tenantId: 'demo_0123456789ab' })).toBeNull()
  })
  it('expires every outstanding legacy email-only handoff and scrubs its access material', async () => {
    expect((await pool.query('SELECT state,token_hash,credentials_box,enter_token_box FROM demo_handoffs ORDER BY id')).rows)
      .toEqual(legacy.map(() => ({ state: 'expired', token_hash: null, credentials_box: null, enter_token_box: null })))
    for (const handoff of legacy) {
      expect(await demoStatus(pool, KEYS, { sessionId, statusSecret: handoff.statusSecret })).toEqual({ status: 'expired' })
      expect(await redeem(pool, KEYS, { token: handoff.token, tenantId: 'demo_0123456789ab' })).toBeNull()
    }
    expect((await pool.query('SELECT state FROM demo_sessions WHERE id=$1', [sessionId])).rows).toEqual([{ state: 'active' }])
  })
  it('does not let a worker republish or rotate the legacy pending handoff', async () => {
    await pool.query('UPDATE demo_sessions SET registry_published=false WHERE id=$1', [sessionId])
    await withLease(pool, () => {}, lease => runPass({ pool, registryPath: host.registryPath, effects: host.effects, keys: KEYS, signal: new AbortController().signal }, lease))
    expect(host.calls).toEqual([])
    expect((await pool.query('SELECT state,credentials_box,enter_token_box FROM demo_handoffs ORDER BY id')).rows)
      .toEqual(legacy.map(() => ({ state: 'expired', credentials_box: null, enter_token_box: null })))
    for (const handoff of legacy) expect(await demoStatus(pool, KEYS, { sessionId, statusSecret: handoff.statusSecret })).toEqual({ status: 'expired' })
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
  it('allows a new email-and-SMS challenge to re-enter the preserved session', async () => {
    await seedDemoCrmReady(pool, SETTINGS)
    const mail = fakeMail()
    let mobileCode = ''
    const handler = demoHandler(pool, { service, settings: SETTINGS, domainSuffix: () => 'demo.example.test', crm: fakeCrm().client,
      mail: mail.adapter, sms: async (_mobile, code) => { mobileCode = code; return true }, humanCheck: async () => true, overLimit: () => false, bucket: ip => ip })
    const call = async (action: 'start' | 'verify', body: unknown) => {
      const request = signed(action, body)
      return handler(`/v1/customer/demo/${action}`, 'POST', request.raw, request.headers)
    }
    const start = await call('start', { name: 'Sara', company: 'Co', email: 'sara@company.example.com', mobile: '+966500000001', turnstile_token: 'synthetic' })
    expect(start.status).toBe(200)
    const { challenge_id } = start.data as { challenge_id: string }
    expect(await call('verify', { challenge_id, channel: 'email', code: mail.code() })).toMatchObject({ status: 200, data: { outcome: 'sms_required', sent: true } })
    expect((await pool.query("SELECT count(*)::int AS n FROM demo_handoffs WHERE state='pending'")).rows[0].n).toBe(0)
    expect(await call('verify', { challenge_id, channel: 'sms', code: mobileCode })).toMatchObject({ status: 200, data: { outcome: 'preparing', session_id: sessionId } })
    expect((await pool.query('SELECT count(*)::int AS n FROM demo_sessions')).rows[0].n).toBe(1)
    for (const handoff of legacy) expect(await demoStatus(pool, KEYS, { sessionId, statusSecret: handoff.statusSecret })).toEqual({ status: 'expired' })
  })

})
