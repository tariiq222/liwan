import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate, transaction } from '../../db.js'
import { confirmEmail, sendCode, sendSmsCode, spendAttempt } from '../codes.js'
import { addressKey, codeDigest, emailKey, mobileKey, proofKey } from '../crypto.js'
import { clearVisitor } from '../transitions.js'
import { lockWaiters } from './support-engine.js'
import { fakeMail, keys, receivedRequest, resetDemo, url } from './support-surface.js'

const email = 'sara@company.example.com'
describe.skipIf(!url)('demo codes and paired delivery budgets on scratch PostgreSQL', { timeout: 60_000 }, () => {
  const pool = new Pool({ connectionString: url })
  let mail: ReturnType<typeof fakeMail>, requests: Map<string, string>, smsCodes: string[]
  beforeAll(() => migrate(pool))
  beforeEach(async () => { await resetDemo(pool); mail = fakeMail(); requests = new Map(); smsCodes = [] })
  afterAll(async () => { await resetDemo(pool); await pool.end() })
  async function request(to = email): Promise<string> {
    if (!requests.has(to)) requests.set(to, (await receivedRequest(pool, to)).id)
    return requests.get(to)!
  }
  const send = async (extra: { from?: string; to?: string; dailyLimit?: number } = {}) => sendCode(pool, {
    requestId: await request(extra.to), keys, mail: mail.adapter, dailyLimit: extra.dailyLimit ?? 300,
    emailKey: emailKey(keys, extra.to ?? email), addressKey: addressKey(keys, extra.from ?? '203.0.113.10'), email: extra.to ?? email })
  const sms = async (mobile = '+966500000001', from = '203.0.113.10', dailyLimit = 300, failing = false) => {
    const id = await request(`${mobile}@company.example.com`)
    await pool.query('UPDATE demo_requests SET email_verified_at=now(),mobile=$2 WHERE id=$1', [id, mobile])
    return sendSmsCode(pool, { requestId: id, keys, sms: async (_to, code) => { smsCodes.push(code); return !failing },
      dailyLimit, recipientKey: mobileKey(keys, mobile), addressKey: addressKey(keys, from), recipient: mobile })
  }
  const attempt = async (code: string, to = email) => spendAttempt(pool, keys, await request(to), 'email', to, code)
  const age = (interval: string) => pool.query('UPDATE demo_deliveries SET created_at=created_at - $1::interval', [interval])
  const budget = async () => (await pool.query('SELECT count(*)::int AS n FROM demo_deliveries')).rows[0].n

  it.each(['email', 'sms'])('gives one %s recipient one code a minute, three an hour and five a day', async channel => {
    const issue = () => channel === 'email' ? send() : sms()
    expect(await issue()).toBe('sent'); expect(await issue()).toBe('quiet')
    for (let n = 2; n <= 3; n++) { await age('2 minutes'); expect(await issue()).toBe('sent') }
    await age('2 minutes'); expect(await issue()).toBe('quiet')
    for (let n = 4; n <= 5; n++) { await age('61 minutes'); expect(await issue()).toBe('sent') }
    await age('61 minutes'); expect(await issue()).toBe('quiet')
    expect(await budget()).toBe(5)
  })
  it('shares the ten-per-hour and twenty-per-day network budget across email and SMS', async () => {
    for (let n = 0; n < 5; n++) {
      expect(await send({ to: `v${n}@company.example.com` })).toBe('sent')
      expect(await sms(`+96650000000${n}`)).toBe('sent')
    }
    expect(await sms('+966500000099')).toBe('rate_limited')
    expect(await send({ to: 'late@company.example.com' })).toBe('rate_limited')
    await age('61 minutes')
    for (let n = 5; n < 10; n++) {
      expect(await send({ to: `v${n}@company.example.com` })).toBe('sent')
      expect(await sms(`+96650000000${n}`)).toBe('sent')
    }
    await age('61 minutes'); expect(await sms('+966500000099')).toBe('rate_limited')
    expect(await sms('+966500000099', '203.0.113.11')).toBe('sent')
  })
  it('shares the installation daily budget across email and SMS, including resends', async () => {
    expect(await send({ dailyLimit: 2 })).toBe('sent')
    expect(await sms('+966500000001', '203.0.113.10', 2)).toBe('sent')
    expect(await sms('+966500000002', '203.0.113.99', 2)).toBe('rate_limited')
    await age('25 hours'); expect(await sms('+966500000002', '203.0.113.99', 2)).toBe('sent')
  })
  it('keeps SMS failure reservations and preserves the earlier valid code after a failed send', async () => {
    await send(); const first = mail.code(); await age('2 minutes'); mail.failing = true
    expect(await send()).toBe('unavailable'); expect(await budget()).toBe(1)
    expect(await attempt(first)).not.toBeNull()
    expect(await sms('+966500000001', '203.0.113.10', 300, true)).toBe('unavailable')
    expect(await sms()).toBe('quiet'); expect(await budget()).toBe(2)
  })
  it('counts +tags as one email budget while giving different challenges separate proofs', async () => {
    const tagged = 'sara+other@company.example.com'
    await send(); const first = mail.code()
    expect(await send({ to: tagged })).toBe('quiet'); await age('2 minutes')
    expect(await send({ to: tagged })).toBe('sent'); const second = mail.code()
    expect(await attempt(first)).not.toBeNull(); expect(await attempt(second, tagged)).not.toBeNull()
    expect(await attempt(first, tagged)).toBeNull()
  })
  it('serializes concurrent sends into one reservation', async () => {
    await request()
    expect((await Promise.all([send(), send()])).sort()).toEqual(['quiet', 'sent'])
    expect(mail.sent).toHaveLength(1)
    expect((await Promise.all([sms(), sms()])).sort()).toEqual(['quiet', 'sent'])
  })
  it('keeps the newer SMS proof when an older provider call finishes late', async () => {
    const requestId = await request()
    await pool.query('UPDATE demo_requests SET email_verified_at=now() WHERE id=$1', [requestId])
    let release!: () => void, started!: () => void, oldCode = '', latestCode = ''
    const waiting = new Promise<void>(resolve => { release = resolve }), called = new Promise<void>(resolve => { started = resolve })
    const input = { keys, requestId, recipient: '+966500000001', recipientKey: mobileKey(keys, '+966500000001'), addressKey: addressKey(keys, '203.0.113.10'), dailyLimit: 300 }
    const first = sendSmsCode(pool, { ...input, sms: async (_mobile, code) => { oldCode = code; started(); await waiting; return true } })
    await called
    await age('2 minutes')
    expect(await sendSmsCode(pool, { ...input, sms: async (_mobile, code) => { latestCode = code; return true } })).toBe('sent')
    release()
    expect(await first).toBe('quiet')
    if (oldCode !== latestCode) expect(await spendAttempt(pool, keys, requestId, 'sms', input.recipient, oldCode)).toBeNull()
    expect(await spendAttempt(pool, keys, requestId, 'sms', input.recipient, latestCode)).not.toBeNull()
  })
  it('serializes email proof consumption with purge without taking the request lock first', async () => {
    await send()
    const requestId = await request(), key = proofKey(keys, requestId, 'email', email), digest = codeDigest(keys, key, mail.code())
    const cleaner = await pool.connect()
    await cleaner.query('BEGIN; SELECT 1 FROM demo_codes FOR UPDATE')
    const confirming = confirmEmail(pool, keys, requestId, email, digest).catch(error => error.code)
    try {
      await lockWaiters(pool, 1)
      await clearVisitor(cleaner, [requestId])
      await cleaner.query('COMMIT')
      expect(await confirming).toBe(false)
    } finally { await cleaner.query('ROLLBACK'); cleaner.release(); await confirming }
  })
  it('commits five guesses independently of later transaction rollback and refuses expiry', async () => {
    await send(); const code = mail.code(), wrong = code === '000000' ? '000001' : '000000'
    for (let n = 0; n < 4; n++) expect(await attempt(wrong)).toBeNull()
    const key = proofKey(keys, await request(), 'email', email)
    expect(await attempt(code)).toEqual(codeDigest(keys, key, code))
    await expect(transaction(pool, async client => { await client.query('DELETE FROM demo_codes'); throw new Error('allocation failed') })).rejects.toThrow('allocation failed')
    expect(await attempt(code)).toBeNull()
    await pool.query("UPDATE demo_codes SET attempts=0,expires_at=now() - interval '1 second'")
    expect(await attempt(code)).toBeNull()
  })
})
