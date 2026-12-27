import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate, transaction } from '../../db.js'
import { CrmError } from '../crm-client.js'
import { createRequest, submitIntake } from '../intake.js'
import { createLeadDelivery } from '../lead-delivery.js'
import { requestQuote } from '../service.js'
import { setReference, type ReferenceState } from '../transitions.js'
import { activeSession, fakeCrm, receivedRequest, resetDemo, settings, url } from './support-surface.js'

const running = new AbortController().signal
const email = 'sara@company.example.com'

describe.skipIf(!url)('demo lead delivery on scratch PostgreSQL', { timeout: 60_000 }, () => {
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
  const reference = () => crm.references.at(-1)!.reference
  const confirm = (requestId: string) => pool.query('UPDATE demo_requests SET verified_at=now() WHERE id=$1', [requestId])

  it('writes every outcome to the lead, with a newer time each, from a row that holds the request id alone', async () => {
    const request = await receivedRequest(pool, email, 7)
    await confirm(request.id)
    let previous = ''
    for (const [state, detail] of [['pending', undefined], ['failed', undefined], ['ended', undefined], ['refused', 'المقاعد ممتلئة']] as const) {
      await report(request.id, state)
      await deliver()
      expect(reference()).toEqual({ kind: 'demo', id: request.id, title: 'تجربة النظام', state, ...(detail ? { detail } : {}), reported_at: expect.stringMatching(/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/) })
      expect(reference().reported_at > previous).toBe(true)
      previous = reference().reported_at
    }
    expect(crm.references.map(sent => [sent.key, sent.leadId])).toEqual(Array(4).fill([settings.crmKey, 7]))
    expect((await rows()).map(row => [row.status, row.payload])).toEqual(Array(4).fill(['done', { request_id: request.id }]))
  })

  it('says that the address was never confirmed only when a form ended without it', async () => {
    const request = await receivedRequest(pool, email)
    await report(request.id, 'pending')
    await deliver()
    expect(reference()).not.toHaveProperty('detail')
    await report(request.id, 'ended')
    await deliver()
    expect(reference()).toMatchObject({ id: request.id, state: 'ended', detail: 'لم يُؤكَّد البريد' })
    await confirm(request.id)
    await report(request.id, 'ended')
    await deliver()
    expect(reference()).toMatchObject({ id: request.id, state: 'ended' })
    expect(reference()).not.toHaveProperty('detail')
  })

  it('reports an active demo with its end, and answers every queued row of the request with one write', async () => {
    const request = await receivedRequest(pool, email)
    await activeSession(pool, request)
    await report(request.id, 'pending')
    await report(request.id, 'active')
    await deliver()
    const expires = (await pool.query('SELECT expires_at FROM demo_sessions')).rows[0].expires_at.toISOString()
    expect(crm.references).toHaveLength(1)
    expect(reference()).toMatchObject({ state: 'active', expires_at: expires })
    expect((await rows()).map(row => row.status)).toEqual(['done', 'done'])
  })

  it('keeps the rows while the CRM is down, stops after the first failure and writes them once it is back', async () => {
    const first = await receivedRequest(pool, email, 1), second = await receivedRequest(pool, 'other@company.example.com', 2)
    await report(first.id, 'ended')
    await report(second.id, 'ended')
    crm.failure = new CrmError('timeout')
    await deliver()
    expect((await rows()).map(row => [row.status, row.attempts, row.payload.error])).toEqual([['pending', 1, 'timeout'], ['pending', 0, undefined]])
    crm.failure = undefined
    await due()
    await deliver()
    expect(crm.references.map(sent => sent.leadId).sort()).toEqual([1, 2])
    expect((await rows()).map(row => row.status)).toEqual(['done', 'done'])
  })

  it('retries a write the workspace did not apply', async () => {
    const request = await receivedRequest(pool, email)
    await report(request.id, 'ended')
    crm.applied = false
    await deliver()
    expect((await rows())[0]).toMatchObject({ status: 'pending', attempts: 1, payload: { error: 'not_applied' } })
  })

  it('tells the lead the newest request only, and closes the older one as superseded', async () => {
    const older = await receivedRequest(pool, email, 5), newer = await receivedRequest(pool, 'partner@company.example.com', 5)
    await report(older.id, 'active')
    await report(newer.id, 'ended')
    await deliver()
    expect(crm.references.map(sent => sent.reference.id)).toEqual([newer.id])
    expect((await rows()).map(row => [row.status, row.payload.error])).toEqual([['failed', 'superseded'], ['done', undefined]])
  })

  it('never writes pending over a running demo when the visitor sends the form again', async () => {
    const request = await receivedRequest(pool, email)
    await activeSession(pool, request)
    const again = await createRequest(pool, request.emailKey, { name: 'Sara', company: 'Example Co', email, mobile: '+966500000001', lang: 'ar', turnstile_token: 't' })
    await submitIntake(pool, crm.client, settings.crmKey, again)
    expect((await pool.query('SELECT intake_state,reference_state FROM demo_requests WHERE id=$1', [again.requestId])).rows[0]).toEqual({ intake_state: 'received', reference_state: null })
    expect(await rows()).toEqual([])
  })

  it('sends a quote with its own key, drops its text and tags the lead', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await report(request.id, 'active')
    expect(await requestQuote(pool, { tenantId: session.tenantId, message: 'for twenty users' })).toBe('received')
    await deliver()
    expect(crm.leads).toEqual([{ key: settings.crmQuoteKey, form: { name: 'Sara', email, phone: '+966500000001', company: 'Example Co', message: 'for twenty users' } }])
    expect((await pool.query('SELECT message, sent_at IS NOT NULL AS sent FROM demo_quotes')).rows).toEqual([{ message: null, sent: true }])
    expect(reference()).toMatchObject({ state: 'active', detail: 'طلب عرض سعر' })
    expect((await rows('demo.quote')).map(row => [row.status, row.payload])).toEqual([['done', { request_id: request.id }]])
  })

  it('tries an unsent quote once more before a drop, and never throws for a CRM that is down', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId, message: null })
    crm.failure = new CrmError('connect')
    await expect(delivery().lastQuotes(request.id, running)).resolves.toBeUndefined()
    expect((await rows('demo.quote'))[0].status).toBe('pending')
    crm.failure = undefined
    await delivery().lastQuotes(request.id, running)
    expect((await rows('demo.quote'))[0].status).toBe('done')
    expect(crm.leads).toHaveLength(1)
  })

  it('ends a quote the intake refuses, and tells the owner about one whose visitor fields are gone', async () => {
    const request = await receivedRequest(pool, email)
    const session = await activeSession(pool, request)
    await requestQuote(pool, { tenantId: session.tenantId, message: 'one' })
    crm.failure = new CrmError('http_422', 'message')
    await delivery().deliverDue(running)
    expect((await rows('demo.quote'))[0]).toMatchObject({ status: 'failed', payload: { error: 'http_422' } })

    crm.failure = undefined
    await requestQuote(pool, { tenantId: session.tenantId, message: 'two' })
    await pool.query('UPDATE demo_requests SET name=NULL, company=NULL, email=NULL, mobile=NULL, lang=NULL, purged_at=now()')
    await due()
    await deliver()
    expect((await rows('demo.quote'))[1]).toMatchObject({ status: 'failed', payload: { error: 'window_closed' } })
    expect(await alerts()).toEqual(['lead_window_closed'])
    expect(crm.leads).toEqual([])
  })

  it('gives a reference up after seven days and tells the owner', async () => {
    const request = await receivedRequest(pool, email)
    await report(request.id, 'ended')
    await pool.query("UPDATE commercial_outbox SET created_at = now() - interval '8 days' WHERE kind='demo.reference'")
    crm.failure = new CrmError('http_503')
    await deliver()
    expect((await rows())[0]).toMatchObject({ status: 'failed', payload: { error: 'window_closed' } })
    expect(await alerts()).toEqual(['lead_window_closed'])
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

  it('gives the leases back when the worker is stopping', async () => {
    const request = await receivedRequest(pool, email)
    await report(request.id, 'ended')
    const stopped = new AbortController()
    stopped.abort()
    await delivery().deliverDue(stopped.signal)
    expect(crm.references).toEqual([])
    expect((await pool.query("SELECT next_attempt_at <= now() AS due, attempts FROM commercial_outbox WHERE kind='demo.reference'")).rows).toEqual([{ due: true, attempts: 0 }])
  })
})
