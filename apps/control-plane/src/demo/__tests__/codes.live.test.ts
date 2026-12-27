import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { migrate, transaction } from '../../db.js'
import { sendCode, spendAttempt, type CodeRequest } from '../codes.js'
import { addressKey, codeDigest, emailKey, exactEmailKey } from '../crypto.js'
import { demoHandler } from '../http.js'
import { domainSuffix, fakeCrm, fakeMail, keys, resetDemo, service, settings, signed, url } from './support-surface.js'

const email = 'sara@company.example.com'

describe.skipIf(!url)('demo codes and the mail budget on scratch PostgreSQL', { timeout: 60_000 }, () => {
  const pool = new Pool({ connectionString: url })
  let mail: ReturnType<typeof fakeMail>
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await resetDemo(pool); mail = fakeMail() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const request = (extra: Partial<CodeRequest> & { from?: string; to?: string } = {}): CodeRequest => ({
    keys, mail: mail.adapter, dailyLimit: 300, emailKey: emailKey(keys, extra.to ?? email), addressKey: addressKey(keys, extra.from ?? '203.0.113.10'),
    email: extra.to ?? email, ...extra })
  const send = (extra?: Parameters<typeof request>[0]) => sendCode(pool, request(extra))
  const age = (interval: string) => pool.query('UPDATE demo_deliveries SET created_at = created_at - $1::interval', [interval])
  const budget = async () => (await pool.query('SELECT count(*)::int AS n FROM demo_deliveries')).rows[0].n

  it('gives one address one mail a minute, three an hour and five a day', async () => {
    expect(await send()).toBe('sent')
    expect(await send()).toBe('quiet')
    for (let n = 2; n <= 3; n++) { await age('2 minutes'); expect(await send(), `mail ${n}`).toBe('sent') }
    await age('2 minutes')
    expect(await send()).toBe('quiet')
    for (let n = 4; n <= 5; n++) { await age('61 minutes'); expect(await send(), `mail ${n}`).toBe('sent') }
    await age('61 minutes')
    expect(await send()).toBe('quiet')
    expect(mail.sent).toHaveLength(5)
    expect(await budget()).toBe(5)
  })

  it('gives one network ten mails an hour and twenty a day, whatever the email', async () => {
    for (let n = 0; n < 10; n++) expect(await send({ to: `v${n}@company.example.com` })).toBe('sent')
    expect(await send({ to: 'late@company.example.com' })).toBe('rate_limited')
    expect(await send({ to: 'late@company.example.com', from: '203.0.113.11' })).toBe('sent')
    await age('61 minutes')
    for (let n = 10; n < 20; n++) expect(await send({ to: `v${n}@company.example.com` })).toBe('sent')
    await age('61 minutes')
    expect(await send({ to: 'late2@company.example.com' })).toBe('rate_limited')
    // The limit on the network answers before the one on the email, so the answer never depends on the email.
    expect(await send({ to: 'v19@company.example.com' })).toBe('rate_limited')
  })

  it('stops every mail at the daily limit of the whole installation', async () => {
    for (let n = 0; n < 3; n++) await send({ to: `v${n}@company.example.com`, from: `203.0.113.${n}`, dailyLimit: 3 })
    expect(await send({ to: 'late@company.example.com', from: '203.0.113.99', dailyLimit: 3 })).toBe('rate_limited')
    await age('25 hours')
    expect(await send({ to: 'late@company.example.com', from: '203.0.113.99', dailyLimit: 3 })).toBe('sent')
  })

  it('gives the budget back after a failed send and keeps the earlier code', async () => {
    await send()
    const first = mail.code()
    await age('2 minutes')
    mail.failing = true
    expect(await send()).toBe('unavailable')
    expect(await budget()).toBe(1)
    expect(await spendAttempt(pool, keys, exactEmailKey(keys, email), first)).not.toBeNull()
  })

  it('counts every +tag of an address as one person, and gives each address its own code', async () => {
    const tagged = 'sara+other@company.example.com'
    await send()
    const first = mail.code()
    expect(await send({ to: tagged })).toBe('quiet')
    await age('2 minutes')
    expect(await send({ to: tagged })).toBe('sent')
    const second = mail.code()
    expect(await spendAttempt(pool, keys, exactEmailKey(keys, email), first)).not.toBeNull()
    expect(await spendAttempt(pool, keys, exactEmailKey(keys, tagged), second)).not.toBeNull()
    expect((await pool.query('SELECT attempts FROM demo_codes')).rows).toEqual([{ attempts: 1 }, { attempts: 1 }])
  })

  it('lets two sends at once take one place of the budget', async () => {
    const outcomes = await Promise.all([send(), send()])
    expect(outcomes.sort()).toEqual(['quiet', 'sent'])
    expect(mail.sent).toHaveLength(1)
  })

  it('accepts five attempts and no sixth, also with the right code, and keeps them when a later step rolls back', async () => {
    await send()
    const code = mail.code(), key = exactEmailKey(keys, email)
    const wrong = code === '000000' ? '000001' : '000000'
    for (let n = 0; n < 4; n++) expect(await spendAttempt(pool, keys, key, wrong)).toBeNull()
    expect(await spendAttempt(pool, keys, key, code)).toEqual(codeDigest(keys, key, code))
    await expect(transaction(pool, async client => { await client.query('DELETE FROM demo_codes'); throw new Error('allocation failed') })).rejects.toThrow('allocation failed')
    expect(await spendAttempt(pool, keys, key, code)).toBeNull()
    expect((await pool.query('SELECT attempts FROM demo_codes')).rows).toEqual([{ attempts: 5 }])
    await pool.query("UPDATE demo_codes SET attempts=0, expires_at=now() - interval '1 second'")
    expect(await spendAttempt(pool, keys, key, code)).toBeNull()
  })

  it('adds no attempts with a second form, and takes the earlier code on the new challenge', async () => {
    const crm = fakeCrm()
    const handle = demoHandler(pool, { service, settings, domainSuffix: () => domainSuffix, crm: crm.client, mail: mail.adapter,
      humanCheck: async () => true, overLimit: () => false, bucket: address => address })
    const call = async (action: 'start' | 'verify', body: Record<string, unknown>) => {
      const sent = signed(action, body)
      return handle(`/v1/customer/demo/${action}`, 'POST', sent.raw, sent.headers)
    }
    const form = { name: 'Sara', company: 'Example Co', email, mobile: '+966500000001', turnstile_token: 't' }
    const first = (await call('start', form)).data as { challenge_id: string }
    const code = mail.code()
    const wrong = code === '000000' ? '000001' : '000000'
    for (let n = 0; n < 3; n++) expect(await call('verify', { challenge_id: first.challenge_id, code: wrong })).toMatchObject({ status: 422, data: { code: 'invalid_code' } })
    const second = (await call('start', form)).data as { challenge_id: string }
    expect(second.challenge_id).not.toBe(first.challenge_id)
    expect(mail.sent).toHaveLength(1)
    expect((await pool.query('SELECT attempts FROM demo_codes')).rows).toEqual([{ attempts: 3 }])
    const verified = await call('verify', { challenge_id: second.challenge_id, code })
    expect(verified).toMatchObject({ status: 200, data: { outcome: 'preparing', session_id: expect.any(String), status_secret: expect.stringMatching(/^[A-Za-z0-9_-]{43}$/) } })
    expect(await call('verify', { challenge_id: second.challenge_id, code })).toMatchObject({ status: 422, data: { code: 'invalid_code' } })
    expect(await call('verify', { challenge_id: '00000000-0000-4000-8000-000000000009', code })).toMatchObject({ status: 422, data: { code: 'invalid_code' } })
  })
})
