import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { CrmError } from '../crm-client.js'
import { demoHandler, DEMO_RESEND_LIMIT, DEMO_START_LIMIT, type DemoHandlerOptions } from '../http.js'
import { createLeadDelivery } from '../lead-delivery.js'
import { domainSuffix, fakeCrm, fakeMail, receivedRequest, resetDemo, service, settings, signed, url } from './support-surface.js'

const form = { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', mobile: '+966500000001', lang: 'ar', turnstile_token: 'good' }
const running = new AbortController().signal

describe.skipIf(!url)('demo start and resend on scratch PostgreSQL', { timeout: 60_000 }, () => {
  const pool = new Pool({ connectionString: url })
  let calls: string[], crm: ReturnType<typeof fakeCrm>, mail: ReturnType<typeof fakeMail>
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool); calls = []; crm = fakeCrm(calls); mail = fakeMail(calls) })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const budgets = () => { const counts = new Map<string, number>(); return (key: string, limit: { max: number }) => { const n = (counts.get(key) ?? 0) + 1; counts.set(key, n); return n > limit.max } }
  const handler = (extra: Partial<DemoHandlerOptions> = {}) => demoHandler(pool, {
    service, settings, domainSuffix: () => domainSuffix, crm: crm.client, mail: mail.adapter, overLimit: budgets(), bucket: address => address,
    humanCheck: async token => { calls.push('turnstile'); return token === 'good' }, ...extra })
  const start = (h: ReturnType<typeof handler>, body: Record<string, unknown> = form, ip?: string) => {
    const request = signed('start', body, { ip })
    return h('/v1/customer/demo/start', 'POST', request.raw, request.headers)
  }
  const resend = (h: ReturnType<typeof handler>, challenge_id: string, ip?: string) => {
    const request = signed('resend', { challenge_id, channel: 'email' }, { ip })
    return h('/v1/customer/demo/resend', 'POST', request.raw, request.headers)
  }
  const requests = async () => (await pool.query('SELECT * FROM demo_requests ORDER BY created_at')).rows
  const deliveries = async () => (await pool.query('SELECT count(*)::int AS n FROM demo_deliveries')).rows[0].n
  const intake = async () => (await pool.query("SELECT status, payload, next_attempt_at > now() AS held FROM commercial_outbox WHERE kind='demo.intake'")).rows

  it('stops at a failed or unreachable human check, before any effect', async () => {
    for (const [humanCheck, code, status] of [
      [async () => false, 'turnstile_failed', 422],
      [async () => { throw new Error('human_check_unavailable') }, 'unavailable', 503],
      [undefined, 'unavailable', 503],
    ] as const) {
      expect(await start(handler({ humanCheck }))).toMatchObject({ status, data: { code } })
    }
    expect(calls).toEqual([])
    expect(await requests()).toEqual([])
    expect(await deliveries()).toBe(0)
  })

  it('stores the request, asks the intake, then mails the code, and reports pending on the lead', async () => {
    const began = performance.now()
    const answer = await start(handler(), { ...form, email: ' Sara+site@Company.example.com ', page_url: 'https://www.example.com/demo?utm_source=x' })
    expect(performance.now() - began).toBeGreaterThanOrEqual(2000)
    const [row] = await requests()
    expect(answer).toEqual({ status: 200, data: { challenge_id: row.id, resend_after_seconds: 60 } })
    expect(calls).toEqual(['turnstile', 'crm.lead', 'mail'])
    expect(crm.leads).toEqual([{ key: settings.crmKey, form: { name: 'Sara', company: 'Example Co', email: 'sara+site@company.example.com', phone: '+966500000001' } }])
    expect(row).toMatchObject({ intake_state: 'received', lead_id: 1, reference_state: 'pending', purged_at: null })
    expect((await intake())[0]).toMatchObject({ status: 'done', payload: { request_id: row.id } })
    expect((await pool.query('SELECT octet_length(code_digest) AS bytes, attempts FROM demo_codes')).rows).toEqual([{ bytes: 32, attempts: 0 }])
  })

  it('mails no code to an address the intake refuses, and clears the form at once', async () => {
    for (const [field, code] of [['email', 'business_email_required'], ['phone', 'invalid_mobile'], ['name', 'validation_failed']] as const) {
      await resetDemo(pool)
      crm.failure = new CrmError('http_422', field)
      expect(await start(handler())).toMatchObject({ status: 422, data: { code } })
      expect((await requests())[0]).toMatchObject({ intake_state: 'refused', name: null, email: null, mobile: null, company: null, lead_id: null })
      expect((await requests())[0].purged_at).not.toBeNull()
      expect((await intake())[0].status).toBe('done')
    }
    expect(mail.sent).toEqual([])
    expect(await deliveries()).toBe(0)
  })

  it('does not issue codes or allocate a demo when registration identity is held for manual review', async () => {
    const reviewed = { ...crm.client, submitLead: async () => 'review' as const }
    expect(await start(handler({ crm: reviewed }))).toMatchObject({ status: 422, data: { code: 'validation_failed' } })
    expect((await requests())[0]).toMatchObject({ intake_state: 'refused', name: null, email: null, mobile: null, company: null, lead_id: null })
    expect(mail.sent).toEqual([])
    expect(await deliveries()).toBe(0)
    expect((await pool.query('SELECT id FROM demo_sessions')).rows).toEqual([])
  })

  it('keeps the request while the CRM cannot answer, and the worker stores the lead later', async () => {
    const submitLead = vi.fn(crm.client.submitLead)
    const contactCrm = { ...crm.client, submitLead }
    for (const code of ['http_500', 'http_429', 'http_404', 'timeout']) {
      await resetDemo(pool)
      crm.failure = new CrmError(code)
      expect(await start(handler({ crm: contactCrm }), { ...form, page_url: 'https://site.example.com/demo?private=query' })).toMatchObject({ status: 503, data: { code: 'unavailable' } })
      expect((await requests())[0]).toMatchObject({ intake_state: 'pending', email: form.email, lead_id: null })
      expect(await intake()).toEqual([{ status: 'pending', payload: { request_id: expect.any(String) }, held: true }])
      const alerts = (await pool.query("SELECT dedupe_key FROM commercial_outbox WHERE kind='vendor.alert' AND aggregate_id='demo'")).rows
      expect(alerts.map(row => row.dedupe_key.split(':')[1]), code).toEqual(code === 'http_404' ? ['crm_refused'] : [])
    }
    expect(mail.sent).toEqual([])

    crm.failure = undefined
    await pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE kind='demo.intake'")
    await createLeadDelivery({ pool, crm: contactCrm, settings }).deliverDue(running)
    expect((await requests())[0]).toMatchObject({ intake_state: 'received', lead_id: 1, reference_state: 'pending' })
    expect((await intake())[0].status).toBe('done')
    expect(submitLead.mock.calls.map(([key, form]) => ({ key, form }))).toEqual(Array(5).fill({ key: settings.crmKey, form: { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', phone: '+966500000001' } }))
    expect(mail.sent).toEqual([])
  })

  it('keeps the lead when the address or the daily mail budget is spent', async () => {
    for (const extra of [{ spent: 10, settings }, { spent: 0, settings: { ...settings, mailDailyLimit: 1 } }]) {
      await resetDemo(pool)
      const h = handler({ settings: extra.settings, bucket: () => 'one-network' })
      await start(h, { ...form, email: 'first@company.example.com' })
      if (extra.spent) await pool.query(`INSERT INTO demo_deliveries(id,recipient_key,address_key) SELECT gen_random_uuid(), decode(repeat('00', 32), 'hex'), address_key
        FROM demo_deliveries CROSS JOIN generate_series(2, $1)`, [extra.spent])
      const sent = mail.sent.length
      expect(await start(h)).toMatchObject({ status: 429, data: { code: 'rate_limited' } })
      expect(mail.sent.length).toBe(sent)
      expect((await requests()).at(-1)).toMatchObject({ intake_state: 'received', lead_id: expect.any(Number) })
    }
  })

  it('answers an address that asked a moment ago as if it mailed, and keeps the lead', async () => {
    const h = handler()
    const first = await start(h)
    const began = performance.now()
    const second = await start(h)
    expect(performance.now() - began).toBeGreaterThanOrEqual(2000)
    const rows = await requests()
    expect(second).toEqual({ status: 200, data: { challenge_id: rows[1].id, resend_after_seconds: 60 } })
    expect(Object.keys(second.data as object)).toEqual(Object.keys(first.data as object))
    expect(mail.sent).toHaveLength(1)
    expect(rows[1]).toMatchObject({ intake_state: 'received', lead_id: 1 })
  })

  it('keeps the lead and answers unavailable when the mail cannot be sent or is not configured', async () => {
    mail.failing = true
    expect(await start(handler())).toMatchObject({ status: 503, data: { code: 'unavailable' } })
    expect(await start(handler({ mail: undefined }))).toMatchObject({ status: 503, data: { code: 'unavailable' } })
    expect((await requests()).map(row => row.lead_id)).toEqual([1, 1])
    expect(await deliveries()).toBe(0)
    expect((await pool.query('SELECT 1 FROM demo_codes')).rowCount).toBe(0)
  })

  it('bounds the forms of one visitor address before the shape and the human check', async () => {
    const h = handler()
    for (let n = 0; n < DEMO_START_LIMIT.max; n++) await start(h, {})
    expect(await start(h)).toMatchObject({ status: 429, data: { code: 'rate_limited' } })
    expect(calls).toEqual([])
    expect((await start(h, {}, '203.0.113.11')).status).toBe(422)
  })

  it('bounds the resends of one visitor address, apart from its forms', async () => {
    const h = handler()
    const unknown = '00000000-0000-4000-8000-000000000009'
    for (let n = 0; n < DEMO_RESEND_LIMIT.max; n++) expect((await resend(h, unknown)).status).toBe(404)
    expect(await resend(h, unknown)).toMatchObject({ status: 429, data: { code: 'rate_limited' } })
    expect((await resend(h, unknown, '203.0.113.11')).status).toBe(404)
    expect((await start(h, {})).status).toBe(422)
  })

  it('keeps no other visitor out while resends only wait for their answer', async () => {
    const h = handler()
    const waiting = await Promise.all(Array.from({ length: 8 }, (_, n) => receivedRequest(pool, `v${n}@company.example.com`, n + 100)))
    const began = performance.now()
    const resends = waiting.map(({ id }, n) => resend(h, id, `198.51.100.${n}`))
    await vi.waitFor(async () => expect((await pool.query('SELECT 1 FROM demo_codes')).rowCount).toBe(8), { timeout: 10_000, interval: 10 })
    expect(await start(h)).toMatchObject({ status: 200 })
    expect((await Promise.all(resends)).map(answer => answer.status)).toEqual(Array(8).fill(200))
    expect(performance.now() - began).toBeGreaterThanOrEqual(2000)
  })

  it('resends to an accepted request only, within a day of it', async () => {
    const h = handler()
    await start(h)
    const [row] = await requests()
    await pool.query("UPDATE demo_deliveries SET created_at = now() - interval '2 minutes'")
    expect(await resend(h, row.id)).toEqual({ status: 200, data: { challenge_id: row.id, resend_after_seconds: 60 } })
    expect(mail.sent).toHaveLength(2)
    expect(await resend(h, '00000000-0000-4000-8000-000000000009')).toMatchObject({ status: 404, data: { code: 'not_found' } })
    await pool.query("UPDATE demo_requests SET created_at = now() - interval '25 hours'")
    expect(await resend(h, row.id)).toMatchObject({ status: 404 })
    expect(mail.sent).toHaveLength(2)
  })
})
