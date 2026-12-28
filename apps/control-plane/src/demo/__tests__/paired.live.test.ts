import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { demoHandler, type DemoHandlerOptions } from '../http.js'
import { domainSuffix, fakeCrm, fakeMail, resetDemo, service, settings, signed, url } from './support-surface.js'

const form = { name: 'Sara', company: 'Example Co', email: 'sara@company.example.com', mobile: '+966500000001', turnstile_token: 'good' }
describe.skipIf(!url)('paired demo verification', { timeout: 60_000 }, () => {
  const pool = new Pool({ connectionString: url })
  let mail: ReturnType<typeof fakeMail>, sent: { mobile: string; code: string }[], failing: boolean
  beforeAll(() => migrate(pool))
  beforeEach(async () => { await resetDemo(pool); mail = fakeMail(); sent = []; failing = false })
  afterAll(async () => { await resetDemo(pool); await pool.end() })
  const handler = (extra: Partial<DemoHandlerOptions> = {}) => demoHandler(pool, { service, settings, domainSuffix: () => domainSuffix,
    crm: fakeCrm().client, mail: mail.adapter, sms: async (mobile, code) => { if (failing) return false; sent.push({ mobile, code }); return true },
    humanCheck: async () => true, overLimit: () => false, bucket: ip => ip, ...extra })
  const call = (h: ReturnType<typeof handler>, action: 'start' | 'verify' | 'resend', body: unknown, ip?: string) => {
    const request = signed(action, body, { ip }); return h(`/v1/customer/demo/${action}`, 'POST', request.raw, request.headers)
  }
  const begin = async (h: ReturnType<typeof handler>, extra = {}) => (await call(h, 'start', { ...form, ...extra })).data as { challenge_id: string }
  const verify = (h: ReturnType<typeof handler>, challenge_id: string, channel: 'email' | 'sms', code: string) => call(h, 'verify', { challenge_id, channel, code })
  const count = async (table: string) => (await pool.query(`SELECT count(*)::int AS n FROM ${table}`)).rows[0].n
  const age = () => pool.query("UPDATE demo_deliveries SET created_at=created_at - interval '2 minutes'")
  it('requires both proofs on the same challenge and never grants on email alone or replay', async () => {
    const h = handler(), challenge = await begin(h), code = mail.code()
    expect(await verify(h, challenge.challenge_id, 'sms', code)).toMatchObject({ status: 422 })
    expect(await verify(h, challenge.challenge_id, 'email', code)).toEqual({ status: 200, data: { outcome: 'sms_required', ...challenge, resend_after_seconds: 60, sent: true } })
    expect(sent[0]?.mobile).toBe(form.mobile)
    expect(await count('demo_sessions')).toBe(0)
    expect(await verify(h, challenge.challenge_id, 'email', code)).toMatchObject({ status: 422 })
    const sms = sent[0]!.code
    const results = await Promise.all([verify(h, challenge.challenge_id, 'sms', sms), verify(h, challenge.challenge_id, 'sms', sms)])
    expect(results.map(x => x.status).sort()).toEqual([200, 422])
    expect(await count('demo_sessions')).toBe(1)
    expect(await count('demo_handoffs')).toBe(1)
  })
  it('cannot transfer either proof to another form sharing an email or another mobile', async () => {
    const h = handler(), one = await begin(h), code = mail.code()
    await age()
    const two = await begin(h, { mobile: '+966500000002' }), other = mail.code()
    expect(await verify(h, two.challenge_id, 'email', code)).toMatchObject({ status: 422 })
    expect(await verify(h, one.challenge_id, 'email', code)).toMatchObject({ status: 200, data: { outcome: 'sms_required' } })
    expect(await verify(h, two.challenge_id, 'sms', sent[0]!.code)).toMatchObject({ status: 422 })
    await age()
    expect(await verify(h, two.challenge_id, 'email', other)).toMatchObject({ status: 200, data: { outcome: 'sms_required' } })
    expect(await verify(h, two.challenge_id, 'sms', sent[0]!.code)).toMatchObject({ status: 422 })
    expect(await count('demo_sessions')).toBe(0)
  })
  it('recovers a failed SMS with bounded resend and consumes the email proof only once', async () => {
    const h = handler(), one = await begin(h), code = mail.code(); failing = true
    expect(await verify(h, one.challenge_id, 'email', code)).toMatchObject({ status: 200, data: { outcome: 'sms_required', sent: false } })
    expect(await verify(h, one.challenge_id, 'email', code)).toMatchObject({ status: 422 })
    expect(await call(h, 'resend', { challenge_id: one.challenge_id, channel: 'email' })).toMatchObject({ status: 422 })
    failing = false
    expect(await call(h, 'resend', { challenge_id: one.challenge_id, channel: 'sms' })).toMatchObject({ status: 429, data: { code: 'rate_limited' } })
    expect(sent).toHaveLength(0)
    await age()
    expect(await call(h, 'resend', { challenge_id: one.challenge_id, channel: 'sms' })).toMatchObject({ status: 200 })
    expect(sent).toHaveLength(1)
    expect(await verify(h, one.challenge_id, 'sms', sent[0]!.code)).toMatchObject({ status: 200, data: { outcome: 'preparing' } })
  })
  it('requires the configured provider and does not allocate after email when it is disabled', async () => {
    const h = handler({ sms: undefined }), one = await begin(h)
    expect(await verify(h, one.challenge_id, 'email', mail.code())).toMatchObject({ status: 200, data: { outcome: 'sms_required', sent: false } })
    expect(await call(h, 'resend', { challenge_id: one.challenge_id, channel: 'sms' })).toMatchObject({ status: 503 })
    expect(await count('demo_sessions')).toBe(0)
  })
  it('requires the original normalized mobile as well as the exact email for reentry', async () => {
    const h = handler(), one = await begin(h)
    await verify(h, one.challenge_id, 'email', mail.code())
    const first = await verify(h, one.challenge_id, 'sms', sent.at(-1)!.code)
    await age()
    const two = await begin(h, { mobile: '+966500000002' })
    await verify(h, two.challenge_id, 'email', mail.code())
    expect(await verify(h, two.challenge_id, 'sms', sent.at(-1)!.code)).toMatchObject({ status: 200, data: { outcome: 'cooldown' } })
    await age()
    const three = await begin(h, { mobile: '00966 50 000 0001' })
    await verify(h, three.challenge_id, 'email', mail.code())
    const third = await verify(h, three.challenge_id, 'sms', sent.at(-1)!.code)
    expect(third).toMatchObject({ status: 200, data: { outcome: 'preparing', session_id: (first.data as { session_id: string }).session_id } })
  })
  it('sends SMS only once for concurrent email confirmations and applies the mobile budget across forms', async () => {
    const h = handler(), one = await begin(h), code = mail.code()
    const proofs = await Promise.all([verify(h, one.challenge_id, 'email', code), verify(h, one.challenge_id, 'email', code)])
    expect(proofs.map(x => x.status).sort()).toEqual([200, 422])
    expect(sent).toHaveLength(1)
    const two = await begin(h, { email: 'other@company.example.com' })
    expect(await verify(h, two.challenge_id, 'email', mail.code())).toMatchObject({ status: 200, data: { outcome: 'sms_required', sent: false } })
    expect(sent).toHaveLength(1)
    expect(await verify(h, two.challenge_id, 'sms', sent[0]!.code)).toMatchObject({ status: 422 })
    expect(await count('demo_sessions')).toBe(0)
  })
  it('refuses a resend before email proof and contains an uncertain SMS transport failure', async () => {
    const h = handler({ sms: async () => { throw new Error('provider contains sensitive recipient') } }), one = await begin(h)
    expect(await call(h, 'resend', { challenge_id: one.challenge_id, channel: 'sms' })).toMatchObject({ status: 422 })
    expect(await verify(h, one.challenge_id, 'email', mail.code())).toMatchObject({ status: 200, data: { outcome: 'sms_required', sent: false } })
    expect(await count('demo_sessions')).toBe(0)
    expect((await pool.query("SELECT count(*)::int AS n FROM demo_deliveries WHERE channel='sms'")).rows[0].n).toBe(1)
  })
  it('locks SMS after five wrong attempts and refuses expired SMS', async () => {
    const h = handler(), one = await begin(h)
    await verify(h, one.challenge_id, 'email', mail.code())
    const code = sent[0]!.code, wrong = code === '000000' ? '000001' : '000000'
    for (let i = 0; i < 5; i++) expect(await verify(h, one.challenge_id, 'sms', wrong)).toMatchObject({ status: 422 })
    expect(await verify(h, one.challenge_id, 'sms', code)).toMatchObject({ status: 422 })
    await age(); await call(h, 'resend', { challenge_id: one.challenge_id, channel: 'sms' })
    await pool.query("UPDATE demo_codes SET expires_at=now() - interval '1 second' WHERE channel='sms'")
    expect(await verify(h, one.challenge_id, 'sms', sent.at(-1)!.code)).toMatchObject({ status: 422 })
    expect(await count('demo_sessions')).toBe(0)
  })
})
