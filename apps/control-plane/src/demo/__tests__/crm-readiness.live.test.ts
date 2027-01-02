import { Pool } from 'pg'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { migrate } from '../../db.js'
import { codeDigest, proofKey } from '../crypto.js'
import { createDemoCrmReadiness, demoCrmReady } from '../crm-readiness.js'
import { demoHandler } from '../http.js'
import { createLeadDelivery } from '../lead-delivery.js'
import { allocate, requestQuote } from '../service.js'
import { activeSession, domainSuffix, fakeCrm, fakeMail, keys, receivedRequest, resetDemo, service, settings, signed, url } from './support-surface.js'

const running = new AbortController().signal
const form = { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', mobile: '+966500000001', lang: 'ar', turnstile_token: 'good' }

describe.skipIf(!url)('demo CRM pair admission on scratch PostgreSQL', { timeout: 60000 }, () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool) })
  afterAll(async () => { await resetDemo(pool); await pool.end() })
  const clear = () => createDemoCrmReadiness({ pool }).clear()
  const handler = (crm = fakeCrm(), mail = fakeMail()) => {
    // The serving API has no quote key, only the registration binding.
    const { crmQuoteKey: _workerOnly, ...apiSettings } = settings
    return demoHandler(pool, { service, settings: apiSettings, domainSuffix: () => domainSuffix, crm: crm.client,
      mail: mail.adapter, humanCheck: async () => true, overLimit: () => false, bucket: ip => ip })
  }
  const start = (h: ReturnType<typeof handler>) => { const request = signed('start', form); return h('/v1/customer/demo/start', 'POST', request.raw, request.headers) }

  it('migration grants runtime proof access and starts with no implicit readiness', async () => {
    await clear()
    const client = await pool.connect()
    try {
      await client.query('SET ROLE liwan_control_app')
      expect(await demoCrmReady(client, settings)).toBe(false)
      expect(await createDemoCrmReadiness({ pool: client, settings, crm: fakeCrm().client }).verify(running)).toBe(true)
      expect(await demoCrmReady(client, settings)).toBe(true)
    } finally { await client.query('RESET ROLE'); client.release() }
  })

  it('refuses start before any CRM, mail or visitor persistence when worker proof is absent, expired or has another binding', async () => {
    const crm = fakeCrm(), mail = fakeMail(), h = handler(crm, mail)
    for (const invalidate of [clear,
      () => pool.query("UPDATE demo_crm_readiness SET verified_at=now()-interval '2 minutes',expires_at=now()-interval '1 minute'"),
      () => pool.query('UPDATE demo_crm_readiness SET binding_hash=$1', [Buffer.alloc(32)]),
    ]) {
      expect(await createDemoCrmReadiness({ pool, settings, crm: crm.client }).verify(running)).toBe(true)
      expect(await demoCrmReady(pool, settings)).toBe(true)
      await invalidate()
      expect(await start(h)).toMatchObject({ status: 503, data: { code: 'unavailable' } })
    }
    expect(crm.leads).toEqual([])
    expect(mail.sent).toEqual([])
    expect((await pool.query('SELECT id FROM demo_requests')).rows).toEqual([])
  })

  it('rejects copied-table evidence and invalid lifetime states, including the worker cache', async () => {
    const worker = createDemoCrmReadiness({ pool, settings, crm: fakeCrm().client })
    expect(await worker.verify(running)).toBe(true)
    await expect(pool.query('UPDATE demo_crm_readiness SET expires_at=NULL')).rejects.toMatchObject({ code: '23514' })
    await expect(pool.query("UPDATE demo_crm_readiness SET expires_at=verified_at+interval '61 seconds'")).rejects.toMatchObject({ code: '23514' })
    await pool.query("UPDATE demo_crm_readiness SET verified_relation='demo_requests'::regclass::oid")
    expect(await demoCrmReady(pool, settings)).toBe(false)
    expect(await worker.verify(running)).toBe(false)
    expect(await start(handler())).toMatchObject({ status: 503, data: { code: 'unavailable' } })
  })

  it('rejects a previous live worker cache after a replacement verifies the same registration binding', async () => {
    const first = createDemoCrmReadiness({ pool, settings, crm: fakeCrm().client })
    expect(await first.verify(running)).toBe(true)
    const replacement = createDemoCrmReadiness({ pool, settings, crm: fakeCrm().client })
    expect(await replacement.verify(running)).toBe(true)
    expect(await demoCrmReady(pool, settings)).toBe(true)
    expect(await first.verify(running)).toBe(false)
    expect(await replacement.verify(running)).toBe(true)
  })

  it('admits the actual start route with a verified pair while API lacks the quote key', async () => {
    const crm = fakeCrm(), mail = fakeMail()
    expect(await start(handler(crm, mail))).toMatchObject({ status: 200 })
    expect(crm.leads).toHaveLength(1)
    expect(mail.sent).toHaveLength(1)
  })

  it('refuses new session allocation without consuming the correct SMS proof, then allocates after valid pair verification', async () => {
    const request = await receivedRequest(pool, form.email)
    await pool.query('UPDATE demo_requests SET email_verified_at=now() WHERE id=$1', [request.id])
    const recipient = proofKey(keys, request.id, 'sms', form.mobile), digest = codeDigest(keys, recipient, '123456')
    await pool.query("INSERT INTO demo_codes(request_id,channel,recipient_key,code_digest,expires_at) VALUES($1,'sms',$2,$3,now()+interval '10 minutes')", [request.id, recipient, digest])
    const input = { requestId: request.id, email: form.email, mobile: form.mobile, emailKey: request.emailKey, codeDigest: digest }
    await clear()
    expect(await allocate(pool, { keys, settings, domainSuffix }, input)).toEqual({ outcome: 'unavailable' })
    expect((await pool.query('SELECT id FROM demo_sessions')).rows).toEqual([])
    expect((await pool.query('SELECT request_id FROM demo_codes')).rowCount).toBe(1)
    expect(await createDemoCrmReadiness({ pool, settings, crm: fakeCrm().client }).verify(running)).toBe(true)
    expect(await allocate(pool, { keys, settings, domainSuffix }, input)).toMatchObject({ outcome: 'preparing' })
  })

  it('invalid pair preserves queued callbacks and active visitor access; verified delivery retries the unchanged job', async () => {
    const request = await receivedRequest(pool, form.email), session = await activeSession(pool, request)
    await clear()
    const quote = { company: 'New Co', activity: 'Retail', contact: 'registered' as const }
    expect(await requestQuote(pool, { tenantId: session.tenantId, quote })).toBe('received')
    const crm = fakeCrm()
    const invalid = createLeadDelivery({ pool, crm: crm.client, settings: { ...settings, crmQuoteKey: settings.crmKey } })
    await invalid.deliverDue(running)
    await invalid.lastQuotes(request.id, running)
    expect(crm.leads).toEqual([])
    expect((await pool.query("SELECT status,attempts FROM commercial_outbox WHERE kind='demo.quote'")).rows).toEqual([{ status: 'pending', attempts: 0 }])
    expect((await pool.query('SELECT state FROM demo_sessions')).rows).toEqual([{ state: 'active' }])
    expect(await requestQuote(pool, { tenantId: session.tenantId, quote })).toBe('already_received')
    await createLeadDelivery({ pool, crm: crm.client, settings }).deliverDue(running)
    expect(crm.leads).toHaveLength(1)
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE kind='demo.quote'")).rows).toEqual([{ status: 'done' }])
  })
})
