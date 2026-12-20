import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { url } from '../__tests__/commercial-helpers.js'
import { migrate } from '../db.js'
import type { MailAdapter } from '../commercial/mail-adapter.js'
import { CONTACT_NOTICE_KIND, purgeContactRequests, sendContactNotices } from './contact-requests.js'
import { PUBLIC_CONTACT_PATH, PUBLIC_HUMAN_CHECK_PATH, publicSiteHandler, CONTACT_VISITOR_LIMIT } from './http.js'

const service = { issuer: 'public-site-test', key: 'public-site-key'.repeat(3) }
const ip = '192.0.2.10'
const valid = { name: 'Sara', email: 'sara@acme.com.sa', company: 'Acme', mobile: '+966555000111', message: 'We want a demo', lang: 'ar', consent: true, turnstile_token: 'good' }

describe.skipIf(!url)('public site routes on scratch PostgreSQL', () => {
  const pool = new Pool({ connectionString: url })
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await pool.query('TRUNCATE public_contact_requests'); await pool.query("DELETE FROM commercial_outbox WHERE kind=$1", [CONTACT_NOTICE_KIND]) })
  afterAll(async () => { await pool.end() })

  const budgets = () => { const counts = new Map<string, number>(); return (key: string, limit: { max: number }) => { const n = (counts.get(key) ?? 0) + 1; counts.set(key, n); return n > limit.max } }
  const handler = (extra: Partial<Parameters<typeof publicSiteHandler>[1]> = {}) => publicSiteHandler(pool, {
    service, widget: { siteKey: 'site-key-12345678', scriptUrl: 'https://challenges.example/api.js' }, notifyEmail: 'owner@liwanos.com', humanCheck: async token => token === 'good', overLimit: budgets(), bucket: address => address, ...extra })
  const widgetRequest = (raw = '{}') => ({ raw, headers: signServiceRequest({ method: 'POST', path: PUBLIC_HUMAN_CHECK_PATH, body: `liwan-public-human-check:\n${raw}`, actor: 'anonymous', anonymous: true, ...service }) })
  const contactRequest = (body: Record<string, unknown> = valid, address = ip) => {
    const raw = JSON.stringify(body)
    return { raw, headers: { ...signServiceRequest({ method: 'POST', path: PUBLIC_CONTACT_PATH, body: `liwan-public-contact:${address}\n${raw}`, actor: 'anonymous', anonymous: true, ...service }), 'x-liwan-client-ip': address } }
  }
  const post = (h: ReturnType<typeof handler>, path: string, r: { raw: string; headers: Record<string, string> }) => h(path, 'POST', r.raw, r.headers)
  const rows = async () => (await pool.query('SELECT * FROM public_contact_requests')).rows

  describe('human-check widget settings', () => {
    it('answers the site key and script address, and nothing secret', async () => {
      const answer = await post(handler(), PUBLIC_HUMAN_CHECK_PATH, widgetRequest())
      expect(answer).toEqual({ status: 200, data: { site_key: 'site-key-12345678', script_url: 'https://challenges.example/api.js' } })
    })
    it('is unavailable when the widget is not configured', async () => {
      expect((await post(handler({ widget: undefined }), PUBLIC_HUMAN_CHECK_PATH, widgetRequest())).status).toBe(503)
    })
    it('refuses an unsigned or replayed request, a body and a method other than POST', async () => {
      const h = handler()
      expect((await h(PUBLIC_HUMAN_CHECK_PATH, 'POST', '{}', {})).status).toBe(403)
      const signed = widgetRequest()
      expect((await post(h, PUBLIC_HUMAN_CHECK_PATH, signed)).status).toBe(200)
      expect((await post(h, PUBLIC_HUMAN_CHECK_PATH, signed)).status).toBe(403)
      expect((await post(h, PUBLIC_HUMAN_CHECK_PATH, widgetRequest('{"x":1}'))).status).toBe(422)
      expect((await h(PUBLIC_HUMAN_CHECK_PATH, 'GET', '', {})).status).toBe(404)
    })
    it('refuses a request signed with the key by another issuer', async () => {
      const raw = '{}'
      const foreign = { raw, headers: signServiceRequest({ method: 'POST', path: PUBLIC_HUMAN_CHECK_PATH, body: `liwan-public-human-check:\n${raw}`, actor: 'anonymous', anonymous: true, ...service, issuer: 'another-service' }) }
      expect((await post(handler(), PUBLIC_HUMAN_CHECK_PATH, foreign)).status).toBe(403)
    })
    it('answers 404 for the retired pricing path', async () => {
      expect((await handler()('/v1/customer/public/pricing', 'POST', '{}', {})).status).toBe(404)
    })
  })

  describe('contact', () => {
    it('stores the request with its owner notice and answers 201', async () => {
      const answer = await post(handler(), PUBLIC_CONTACT_PATH, contactRequest({ ...valid, utm_source: 'ad', users: 12, lang: 'en', extra: 'dropped' }))
      expect(answer).toEqual({ status: 201, data: { ok: true } })
      const [row] = await rows()
      expect(row).toMatchObject({ name: 'Sara', email: 'sara@acme.com.sa', company: 'Acme', mobile: '+966555000111', users: 12, lang: 'en', utm: { utm_source: 'ad' } })
      expect(JSON.stringify(row)).not.toContain('192.0.2.10')
      const outbox = (await pool.query('SELECT payload FROM commercial_outbox WHERE kind=$1', [CONTACT_NOTICE_KIND])).rows
      expect(outbox).toEqual([{ payload: { request_id: row.id } }])
    })
    it.each([
      ['a free-mail address', { email: 'sara@gmail.com' }, 'business_email_required'],
      ['a bad address', { email: 'nope' }, 'invalid_email'],
      ['a bad mobile', { mobile: '0555' }, 'invalid_mobile'],
      ['no consent', { consent: false }, 'consent_required'],
      ['no token', { turnstile_token: undefined }, 'turnstile_required'],
      ['a failed human check', { turnstile_token: 'bad' }, 'turnstile_failed'],
      ['an empty message', { message: '' }, 'validation_failed'],
      ['a message over the cap', { message: 'x'.repeat(2001) }, 'validation_failed'],
    ])('stores nothing for %s', async (_name, patch, code) => {
      const answer = await post(handler(), PUBLIC_CONTACT_PATH, contactRequest({ ...valid, ...patch }))
      expect(answer).toMatchObject({ status: 422, data: { code } })
      expect(await rows()).toHaveLength(0)
    })
    it('stores nothing when the human check cannot answer, and when the owner address is not configured', async () => {
      const broken = handler({ humanCheck: async () => { throw new Error('down') } })
      expect((await post(broken, PUBLIC_CONTACT_PATH, contactRequest())).status).toBe(503)
      expect((await post(handler({ notifyEmail: undefined }), PUBLIC_CONTACT_PATH, contactRequest())).status).toBe(503)
      expect(await rows()).toHaveLength(0)
    })
    it('needs the address signed with the body, refuses a replay, and budgets each address', async () => {
      const h = handler()
      expect((await h(PUBLIC_CONTACT_PATH, 'POST', JSON.stringify(valid), {})).status).toBe(403)
      const signed = contactRequest()
      expect((await post(h, PUBLIC_CONTACT_PATH, { ...signed, headers: { ...signed.headers, 'x-liwan-client-ip': '192.0.2.99' } })).status).toBe(403)
      expect((await post(h, PUBLIC_CONTACT_PATH, signed)).status).toBe(201)
      expect((await post(h, PUBLIC_CONTACT_PATH, signed)).status).toBe(403)
      // The signed request and its replay already spent two of the budget (every signed attempt counts).
      for (let n = 2; n < CONTACT_VISITOR_LIMIT.max; n++) expect((await post(h, PUBLIC_CONTACT_PATH, contactRequest(valid, ip))).status).toBe(201)
      expect((await post(h, PUBLIC_CONTACT_PATH, contactRequest(valid, ip))).status).toBe(429)
      expect((await post(h, PUBLIC_CONTACT_PATH, contactRequest(valid, '192.0.2.11'))).status).toBe(201)
    })
  })

  describe('owner notice and retention', () => {
    const mail = () => { const send = vi.fn(async () => ({ accepted: true, provider_message_id: 'm' })); return { adapter: { send } as MailAdapter, send } }
    it('mails the owner once per request and closes the notice', async () => {
      await post(handler(), PUBLIC_CONTACT_PATH, contactRequest())
      const { adapter, send } = mail()
      expect(await sendContactNotices(pool, { mail: adapter, to: 'owner@liwanos.com' })).toBe(1)
      expect(send).toHaveBeenCalledWith(expect.objectContaining({ to: 'owner@liwanos.com', text: expect.stringContaining('We want a demo') }))
      expect(await sendContactNotices(pool, { mail: adapter, to: 'owner@liwanos.com' })).toBe(0)
      expect((await pool.query("SELECT status FROM commercial_outbox WHERE kind=$1", [CONTACT_NOTICE_KIND])).rows).toEqual([{ status: 'done' }])
    })
    it('keeps the request and retries the notice when the mail is refused', async () => {
      await post(handler(), PUBLIC_CONTACT_PATH, contactRequest())
      const log = vi.fn()
      const refusing = { send: async () => ({ accepted: false, provider_message_id: '' }) } as MailAdapter
      expect(await sendContactNotices(pool, { mail: refusing, to: 'owner@liwanos.com', log })).toBe(0)
      expect(await rows()).toHaveLength(1)
      const [outbox] = (await pool.query("SELECT status,attempts FROM commercial_outbox WHERE kind=$1", [CONTACT_NOTICE_KIND])).rows
      expect(outbox).toEqual({ status: 'pending', attempts: 1 })
      expect(JSON.stringify(log.mock.calls)).not.toContain('sara@acme.com.sa')
    })
    it('deletes requests older than twelve months and keeps recent ones', async () => {
      const insert = (months: number) => pool.query(
        `INSERT INTO public_contact_requests(id,created_at,name,email,message,lang) VALUES($1, now() - make_interval(months => $2), 'N', 'n@acme.sa', 'm', 'ar')`, [randomUUID(), months])
      await insert(13); await insert(25); await insert(11)
      expect(await purgeContactRequests(pool)).toBe(2)
      expect(await rows()).toHaveLength(1)
    })
  })
})
