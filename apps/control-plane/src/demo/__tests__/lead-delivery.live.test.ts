import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate, transaction } from '../../db.js'
import { enqueueOutbox } from '../../commercial/outbox.js'
import { CrmError } from '../crm-client.js'
import { createRequest, submitIntake } from '../intake.js'
import { createLeadDelivery } from '../lead-delivery.js'
import { requestQuote } from '../service.js'
import { setReference, type ReferenceState } from '../transitions.js'
import { activeSession, fakeCrm, receivedRequest, resetDemo, settings, url } from './support-surface.js'

const running = new AbortController().signal
const email = 'sara@company.example.com'

// These tests catch exports of visitor content/lifecycle, duplicate callbacks, false delivery receipts and lost retries.
describe.skipIf(!url)('demo contact-only lead delivery on scratch PostgreSQL', { timeout: 60_000 }, () => {
  const pool = new Pool({ connectionString: url })
  let crm: ReturnType<typeof fakeCrm>
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool); crm = fakeCrm() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const delivery = () => createLeadDelivery({ pool, crm: crm.client, settings })
  const deliver = () => delivery().deliverDue(running)
  const report = (requestId: string, state: ReferenceState) => transaction(pool, client => setReference(client, requestId, state))
  const rows = async (kind = 'demo.reference') => (await pool.query('SELECT status,attempts,payload FROM commercial_outbox WHERE kind=$1 ORDER BY created_at,id', [kind])).rows
  const due = () => pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE kind LIKE 'demo.%'")
  const alerts = async () => (await pool.query("SELECT dedupe_key FROM commercial_outbox WHERE kind='vendor.alert' AND aggregate_id='demo' ORDER BY dedupe_key")).rows.map(row => row.dedupe_key.split(':')[1])
  const callback = { key: settings.crmQuoteKey, form: { name: 'طلب اتصال من تجربة ليوان', email, phone: '+966500000001' } }

  it('retains local lifecycle state without queuing any state, link or detail for the CRM', async () => {
    const request = await receivedRequest(pool, email, 7)
    for (const state of ['pending', 'active', 'failed', 'ended', 'refused'] as const) {
      await report(request.id, state)
      await deliver()
      expect((await pool.query('SELECT reference_state FROM demo_requests WHERE id=$1', [request.id])).rows).toEqual([{ reference_state: state }])
    }
    expect(crm.references).toEqual([])
    expect(crm.leads).toEqual([])
    expect(await rows()).toEqual([])
  })

  it('settles obsolete pending reference jobs as disabled without contacting CRM or faking delivery', async () => {
    const request = await receivedRequest(pool, email)
    await report(request.id, 'active')
    await enqueueOutbox(pool, { kind: 'demo.reference', aggregate_id: request.id, dedupe_key: 'old-active', payload: { request_id: request.id } })
    crm.failure = new CrmError('timeout')
    await deliver()
    expect(crm.references).toEqual([])
    expect(crm.leads).toEqual([])
    expect(await rows()).toEqual([{ status: 'failed', attempts: 0, payload: { request_id: request.id, error: 'delivery_disabled' } }])
    expect((await pool.query('SELECT lead_id,reference_state,email FROM demo_requests')).rows).toEqual([{ lead_id: 1, reference_state: 'active', email }])
    expect(await alerts()).toEqual([])
  })

  it('keeps a second registration local lifecycle from replacing a running demo', async () => {
    const request = await receivedRequest(pool, email)
    await activeSession(pool, request)
    const again = await createRequest(pool, request.emailKey, { name: 'Sara', company: 'Example Co', email, mobile: '+966500000001', lang: 'ar', turnstile_token: 't' })
    await submitIntake(pool, crm.client, settings.crmKey, again)
    expect((await pool.query('SELECT intake_state,reference_state FROM demo_requests WHERE id=$1', [again.requestId])).rows[0]).toEqual({ intake_state: 'received', reference_state: null })
    expect(await rows()).toEqual([])
    expect(crm.leads).toEqual([{ key: settings.crmKey, form: { name: 'طلب تجربة ليوان', email, phone: '+966500000001' } }])
  })

  it('sends one callback with its dedicated key, a constant title and registration contact only', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await report(request.id, 'active')
    expect(await requestQuote(pool, { tenantId: session.tenantId })).toBe('received')
    await deliver()
    expect(crm.leads).toEqual([callback])
    expect(crm.references).toEqual([])
    expect((await pool.query('SELECT message, sent_at IS NOT NULL AS sent FROM demo_quotes')).rows).toEqual([{ message: null, sent: true }])
    expect((await rows('demo.quote')).map(row => [row.status, row.payload])).toEqual([['done', { request_id: request.id }]])
    expect(await requestQuote(pool, { tenantId: session.tenantId })).toBe('received')
    await deliver()
    expect(crm.leads).toEqual([callback])
  })

  it('never exports old pending quote text and collapses duplicate historical callbacks', async () => {
    const request = await receivedRequest(pool, email)
    await activeSession(pool, request)
    for (const message of ['old private quote', 'more private sample data']) {
      const id = randomUUID()
      await pool.query('INSERT INTO demo_quotes(id,request_id,message) VALUES($1,$2,$3)', [id, request.id, message])
      await enqueueOutbox(pool, { kind: 'demo.quote', aggregate_id: request.id, dedupe_key: id, payload: { request_id: request.id } })
    }
    await deliver()
    expect(crm.leads).toEqual([callback])
    expect(crm.references).toEqual([])
    expect((await pool.query('SELECT message, sent_at IS NOT NULL AS sent FROM demo_quotes ORDER BY created_at,id')).rows).toEqual([{ message: null, sent: true }, { message: null, sent: false }])
    expect((await rows('demo.quote')).map(row => [row.status, row.payload.error])).toEqual([['done', undefined], ['failed', 'superseded']])
  })

  it('serializes worker delivery and the closing retry to avoid duplicate sends', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId })
    await Promise.all([deliver(), delivery().lastQuotes(request.id, running)])
    expect(crm.leads).toEqual([callback])
    expect((await rows('demo.quote'))[0].status).toBe('done')
  })

  it('keeps a failed callback pending with no receipt and retries only contact data', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId })
    crm.failure = new CrmError('connect')
    await deliver()
    expect((await rows('demo.quote'))[0]).toMatchObject({ status: 'pending', attempts: 1, payload: { error: 'connect' } })
    expect((await pool.query('SELECT sent_at FROM demo_quotes')).rows).toEqual([{ sent_at: null }])
    expect(await requestQuote(pool, { tenantId: session.tenantId })).toBe('received')
    crm.failure = undefined
    await due()
    await deliver()
    expect((await rows('demo.quote'))[0].status).toBe('done')
    expect(crm.leads).toEqual([callback])
  })

  it('tries a callback once more before dropping, without throwing for an unreachable CRM', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId })
    await pool.query("UPDATE demo_sessions SET state='dropping', end_reason='operator', ended_at=now(), registry_published=false")
    crm.failure = new CrmError('connect')
    await expect(delivery().lastQuotes(request.id, running)).resolves.toBeUndefined()
    expect((await rows('demo.quote'))[0].status).toBe('pending')
    crm.failure = undefined
    await delivery().lastQuotes(request.id, running)
    expect((await rows('demo.quote'))[0].status).toBe('done')
    expect(crm.leads).toEqual([callback])
  })

  it('fails a permanently refused callback and a callback whose contact fields were purged without a success receipt', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId })
    crm.failure = new CrmError('http_422', 'phone')
    await deliver()
    expect((await rows('demo.quote'))[0]).toMatchObject({ status: 'failed', payload: { error: 'http_422' } })
    crm.failure = undefined
    await requestQuote(pool, { tenantId: session.tenantId })
    await pool.query('UPDATE demo_requests SET name=NULL, company=NULL, email=NULL, mobile=NULL, lang=NULL, purged_at=now()')
    await due()
    await deliver()
    expect((await rows('demo.quote'))[1]).toMatchObject({ status: 'failed', payload: { error: 'window_closed' } })
    expect((await pool.query('SELECT sent_at FROM demo_quotes')).rows).toEqual([{ sent_at: null }, { sent_at: null }])
    expect(await alerts()).toEqual(['lead_window_closed'])
    expect(crm.leads).toEqual([])
  })

  it('tells the owner at the last try an intake has, and of a refused key', async () => {
    crm.failure = new CrmError('http_404')
    await createRequest(pool, Buffer.alloc(32, 1), { name: 'Sara', company: 'Example Co', email, mobile: '+966500000001', lang: 'ar', turnstile_token: 't' })
    await due()
    await deliver()
    expect(await alerts()).toEqual(['crm_refused'])
    await pool.query("UPDATE commercial_outbox SET created_at = now() - interval '23 hours 59 minutes' WHERE kind='demo.intake'")
    await due()
    await deliver()
    expect(await alerts()).toEqual(['crm_refused', 'lead_window_closed'])
    expect((await rows('demo.intake'))[0].status).toBe('pending')
  })

  it('gives leases back when the worker is stopping', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId })
    const stopped = new AbortController()
    stopped.abort()
    await delivery().deliverDue(stopped.signal)
    expect(crm.leads).toEqual([])
    expect((await pool.query("SELECT next_attempt_at <= now() AS due, attempts FROM commercial_outbox WHERE kind='demo.quote'")).rows).toEqual([{ due: true, attempts: 0 }])
  })
})
