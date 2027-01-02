import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import type { DemoAction } from '@liwan/commercial-contracts'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { turnstileVerifier } from '../../public-site/human-check.js'
import { sendCode, spendAttempt, type CodeRequest } from '../codes.js'
import { CrmError } from '../crm-client.js'
import { addressKey, emailKey } from '../crypto.js'
import { demoHandler, type DemoHandlerOptions } from '../http.js'
import { createLeadDelivery } from '../lead-delivery.js'
import { DemoEffectFailure } from '../scheduler.js'
import {
  acceptedRequest, ageSession, engineOf, KEYS, lockWaiters, openDemoDatabase, pretendHost, resetDemo, retryNow, runUntilIdle, sessionRow, SETTINGS, storeCode, VISITOR, url, type PretendHost,
} from './support-engine.js'
import { fakeCrm, fakeMail, service, signed } from './support-surface.js'

// Acceptance properties that need the routes, the engine and the lead delivery together, or many requests at one moment.

const EMAIL = 'needle.visitor@needle-company.example.test'
const form = { name: 'Needle Person', company: 'Needle Holdings', email: EMAIL, mobile: '+966511223344', page_url: 'https://site.example.test/needle-page', turnstile_token: 'good' }
const running = new AbortController().signal

describe.skipIf(!url)('demo acceptance across routes, engine and delivery', { timeout: 120_000 }, () => {
  let smsCode = ''
  let pool: Pool, host: PretendHost, crm: ReturnType<typeof fakeCrm>, mail: ReturnType<typeof fakeMail>
  beforeAll(async () => { await (await openDemoDatabase()).end(); pool = new Pool({ connectionString: url, max: 40 }) })
  beforeEach(async () => { await resetDemo(pool); host = await pretendHost(); crm = fakeCrm([], SETTINGS); mail = fakeMail() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const handler = (extra: Partial<DemoHandlerOptions> = {}) => demoHandler(pool, {
    service, settings: SETTINGS, domainSuffix: () => 'demo.example.test', crm: crm.client, mail: mail.adapter, sms: async (_mobile, code) => { smsCode = code; return true }, humanCheck: async () => true,
    overLimit: () => false, bucket: address => address, ...extra })
  const call = (h: ReturnType<typeof handler>, action: DemoAction, body: unknown, options: Parameters<typeof signed>[2] = {}) => {
    const request = signed(action, body, options)
    return h(`/v1/customer/demo/${action}`, 'POST', request.raw, request.headers)
  }
  const delivery = () => createLeadDelivery({ pool, crm: crm.client, settings: SETTINGS })
  const due = () => pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE kind LIKE 'demo.%'")
  const count = async (sql: string) => (await pool.query<{ n: number }>(`SELECT count(*)::int AS n FROM ${sql}`)).rows[0]!.n

  describe('limits under parallel requests', () => {
    /** Starts every call while the lock they need is held, so all of them are in flight together. */
    async function together<T>(lock: string, waiting: number, calls: () => Promise<T>[]): Promise<T[]> {
      const holder = await pool.connect()
      await holder.query(`BEGIN; ${lock}`)
      const started = calls()
      try { await lockWaiters(pool, waiting) } finally { await holder.query('COMMIT'); holder.release() }
      return Promise.all(started)
    }
    // Readers pass and inserts wait, however the reservation serializes itself.
    const budgetLock = 'LOCK TABLE demo_deliveries IN SHARE ROW EXCLUSIVE MODE'
    const request = async (to: string, from: string, dailyLimit = 300): Promise<CodeRequest> =>
      ({ requestId: (await acceptedRequest(pool, to)).requestId, keys: KEYS, mail: mail.adapter, dailyLimit, emailKey: emailKey(KEYS, to), addressKey: addressKey(KEYS, from), email: to })
    const tally = (outcomes: string[]) => outcomes.reduce<Record<string, number>>((all, one) => ({ ...all, [one]: (all[one] ?? 0) + 1 }), {})

    it('compares at most five of the guesses that arrive at once', async () => {
      const challenge = await acceptedRequest(pool, EMAIL)
      await storeCode(pool, EMAIL)
      const outcomes = await together('SELECT 1 FROM demo_codes FOR UPDATE', 20,
        () => Array.from({ length: 20 }, () => spendAttempt(pool, KEYS, challenge.requestId, 'sms', VISITOR.mobile, '123456')))
      expect(outcomes.filter(Boolean)).toHaveLength(5)
      expect((await pool.query('SELECT attempts FROM demo_codes')).rows).toEqual([{ attempts: 5 }])
    })

    it('gives one network ten mails also when sixteen ask at once', async () => {
      const outcomes = await together(budgetLock, 16, () => Array.from({ length: 16 }, (_, n) => request(`v${n}@company.example.com`, '203.0.113.10').then(input => sendCode(pool, input))))
      expect(tally(outcomes)).toEqual({ sent: 10, rate_limited: 6 })
      expect(mail.sent).toHaveLength(10)
    })

    it('holds the daily limit and the limit of one address of mail when many ask at once', async () => {
      const daily = await together(budgetLock, 12, () => Array.from({ length: 12 }, (_, n) => request(`v${n}@company.example.com`, `203.0.113.${n}`, 3).then(input => sendCode(pool, input))))
      expect(tally(daily)).toEqual({ sent: 3, rate_limited: 9 })
      const one = await together(budgetLock, 12, () => Array.from({ length: 12 }, (_, n) => request(EMAIL, `198.51.100.${n}`).then(input => sendCode(pool, input))))
      expect(tally(one)).toEqual({ sent: 1, quiet: 11 })
      expect(mail.sent).toHaveLength(4)
    })
  })

  it('leaves a demo that is still being cloned to its clone when the effect names a missing database', async () => {
    const demo = await routedDemo(handler())
    host.before = () => { throw new DemoEffectFailure('demo_database_missing', true) }
    await engineOf(pool, host).tick()
    expect(await sessionRow(pool, demo.session_id)).toMatchObject({ state: 'provisioning', end_reason: null, failures: 1 })
    expect(await count('demo_claims WHERE revoked_at IS NULL')).toBe(1)
  })

  it('refuses another key, a stale or early time and a tenant changed after signing', async () => {
    const h = handler()
    const bodies = { start: form, resend: { challenge_id: '00000000-0000-4000-8000-000000000001', channel: 'email' }, verify: { challenge_id: '00000000-0000-4000-8000-000000000001', channel: 'email', code: '123456' },
      status: { session_id: '00000000-0000-4000-8000-000000000001', status_secret: 'A'.repeat(43) }, redeem: { token: 'A'.repeat(43) }, quote: { company: 'New Co', activity: 'Retail', contact: 'registered' } } as const
    for (const action of Object.keys(bodies) as (keyof typeof bodies)[]) {
      const tenant = action === 'redeem' || action === 'quote' ? 'demo_0123456789ab' : undefined
      const raw = JSON.stringify(bodies[action]), ip = '203.0.113.10'
      const sign = (key: string, timestamp?: number) => ({ ...signServiceRequest({ method: 'POST', path: `/v1/customer/demo/${action}`, actor: 'anonymous', anonymous: true,
        body: `liwan-demo:${action}:${ip}:${tenant ?? ''}\n${raw}`, key, issuer: service.issuer, ...(timestamp ? { timestamp } : {}) }),
        'x-liwan-client-ip': ip, ...(tenant ? { 'x-liwan-tenant': tenant } : {}) })
      const now = Math.floor(Date.now() / 1000)
      const bad = [sign('another-synthetic-key-'.repeat(2)), sign(service.key, now - 120), sign(service.key, now + 120)]
      if (tenant) bad.push({ ...sign(service.key), 'x-liwan-tenant': 'demo_ba9876543210' })
      for (const headers of bad) expect(await h(`/v1/customer/demo/${action}`, 'POST', raw, headers), action).toMatchObject({ status: 403, data: { code: 'forbidden' } })
    }
  })

  it('stops at the real verifier when Cloudflare cannot be reached or gives no verdict', async () => {
    for (const answer of [async () => { throw new TypeError('fetch failed') }, async () => new Response('', { status: 500 }), async () => new Response('{}')] as (typeof fetch)[]) {
      expect(await call(handler({ humanCheck: turnstileVerifier('synthetic-secret', answer) }), 'start', form)).toMatchObject({ status: 503, data: { code: 'unavailable' } })
    }
    expect([crm.leads.length, mail.sent.length, await count('demo_requests'), await count('demo_deliveries')]).toEqual([0, 0, 0, 0])
  })

  it('never mails or checks a code for a form the CRM has not taken or has refused', async () => {
    const h = handler()
    crm.failure = new CrmError('timeout')
    await call(h, 'start', form)
    const { id } = (await pool.query<{ id: string }>('SELECT id FROM demo_requests')).rows[0]!
    await storeCode(pool, EMAIL)
    const refuses = async () => {
      expect(await call(h, 'resend', { challenge_id: id, channel: 'email' })).toMatchObject({ status: 404, data: { code: 'not_found' } })
      expect(await call(h, 'verify', { challenge_id: id, channel: 'email', code: '123456' })).toMatchObject({ status: 422, data: { code: 'invalid_code' } })
    }
    await refuses()
    // The retry learns that the address is a free mailbox: the form is closed and cleared.
    crm.failure = new CrmError('http_422', 'email')
    await due()
    await delivery().deliverDue(running)
    expect((await pool.query('SELECT intake_state, email, name, company, mobile, page_url FROM demo_requests')).rows)
      .toEqual([{ intake_state: 'refused', email: null, name: null, company: null, mobile: null, page_url: null }])
    await refuses()
    expect([mail.sent.length, await count('demo_sessions'), await count('demo_deliveries')]).toEqual([0, 0, 0])
  })

  /** A running demo made through the routes, with the challenge and what the status route gave. */
  async function routedDemo(h: ReturnType<typeof handler>, body: typeof form = form) {
    const started = (await call(h, 'start', body)).data as { challenge_id: string }
    expect(await call(h, 'verify', { challenge_id: started.challenge_id, channel: 'email', code: mail.code() })).toMatchObject({ status: 200, data: { outcome: 'sms_required', sent: true } })
    const verified = (await call(h, 'verify', { challenge_id: started.challenge_id, channel: 'sms', code: smsCode })).data as { outcome: string; session_id: string; status_secret: string }
    return { ...verified, challengeId: started.challenge_id }
  }

  it('leaves nothing the visitor typed and no secret in any table or log once the demo is over', async () => {
    const logs: unknown[] = []
    const spies = (['log', 'error', 'warn', 'info'] as const).map(level => vi.spyOn(console, level).mockImplementation((...line) => { logs.push(line) }))
    const needles = [EMAIL, form.name, form.company, form.mobile, 'needle-page', 'needle quote text', 'synthetic-password', 'synthetic-device']
    const naming = async () => {
      const tables = (await pool.query<{ name: string }>("SELECT tablename AS name FROM pg_tables WHERE schemaname='public' ORDER BY 1")).rows
      const found: string[] = []
      for (const { name } of tables) if ((await pool.query(`SELECT 1 FROM "${name}" t WHERE EXISTS (SELECT 1 FROM unnest($1::text[]) n WHERE position(lower(n) IN lower(t::text)) > 0) LIMIT 1`, [needles])).rowCount) found.push(name)
      return found
    }
    try {
      const h = handler()
      const demo = await routedDemo(h)
      const engine = () => runUntilIdle(pool, host, { leadDelivery: delivery() })
      crm.failure = new CrmError('http_500')
      await engine()
      const ready = (await call(h, 'status', { session_id: demo.session_id, status_secret: demo.status_secret })).data as { enter_url: string }
      const token = ready.enter_url.split('#token=')[1]!
      const session = await sessionRow(pool, demo.session_id)
      needles.push(token, demo.status_secret, mail.code())
      expect((await call(h, 'redeem', { token }, { tenant: session.tenant_id })).status).toBe(200)
      expect(await call(h, 'quote', { company: 'New Co', activity: 'needle quote text', contact: 'registered' }, { tenant: session.tenant_id })).toMatchObject({ status: 202 })
      expect(await naming()).toEqual(['demo_quotes', 'demo_requests'])
      crm.failure = undefined
      await ageSession(pool, demo.session_id, '25 hours')
      await due()
      await engine()
      await due()
      await delivery().deliverDue(running)
      expect(await sessionRow(pool, demo.session_id)).toMatchObject({ state: 'dropped' })
      expect(await naming()).toEqual([])
      expect(crm.references).toEqual([])
      expect(crm.leads.at(-1)).toEqual({ key: SETTINGS.crmQuoteKey, form: { name: form.name, company: form.company, email: EMAIL.toLowerCase(), phone: form.mobile, sales_request: { id: expect.any(String), company: 'New Co', activity: 'needle quote text', contact: 'registered' } } })
      for (const needle of needles) expect(JSON.stringify(logs)).not.toContain(needle)
    } finally { for (const spy of spies) spy.mockRestore() }
  })

  it('keeps failed and busy lifecycle states local throughout a CRM outage', async () => {
    const h = handler({ settings: { ...SETTINGS, maxConcurrent: 1 } })
    const failed = await routedDemo(h)
    const busy = await routedDemo(h, { ...form, email: 'second@needle-company.example.test', mobile: '+966511223345' })
    expect(busy.outcome).toBe('busy')
    crm.failure = new CrmError('connect')
    host.before = moment => { if (moment === 'clone') throw new DemoEffectFailure('demo_command_failed', true) }
    for (let attempt = 0; attempt < 3; attempt++) { await engineOf(pool, host, { leadDelivery: delivery() }).tick(); await retryNow(pool); await due() }
    expect(await sessionRow(pool, failed.session_id)).toMatchObject({ state: 'failed' })
    expect(crm.references).toEqual([])
    crm.failure = undefined
    await due()
    await delivery().deliverDue(running)
    expect(crm.references).toEqual([])
    expect((await pool.query('SELECT id,reference_state FROM demo_requests ORDER BY id')).rows).toEqual([
      { id: failed.challengeId, reference_state: 'failed' }, { id: busy.challengeId, reference_state: 'refused' },
    ].sort((a, b) => a.id.localeCompare(b.id)))
    expect(await count("commercial_outbox WHERE kind='demo.reference'")).toBe(0)
  })

  it('writes a registry that the guard and the web server resolve, while demos run and after they end', async () => {
    const guard = await import(new URL('../../../../../deploy/shared/guard.mjs', import.meta.url).href) as { readRegistries(paths: { registryPath: string }, host: string): { registry: { targets: { host: string }[] } } }
    const resolver = await import(new URL('../../../../web/server/utils/tenantHostResolver.ts', import.meta.url).href) as { resolveTenantHost(host: string, targets: unknown[]): unknown }
    const h = handler()
    const demos = [await routedDemo(h), await routedDemo(h, { ...form, email: 'second@needle-company.example.test', mobile: '+966511223345' })]
    await runUntilIdle(pool, host)
    for (const demo of demos) {
      const session = await sessionRow(pool, demo.session_id)
      const { registry } = guard.readRegistries({ registryPath: host.registryPath }, session.host)
      expect(resolver.resolveTenantHost(session.host, registry.targets)).toEqual({ tenantId: session.tenant_id, database: session.database_name, filestore: session.database_name, registryRevision: 1 })
    }
    await pool.query("UPDATE demo_sessions SET created_at=created_at - interval '25 hours', expires_at=expires_at - interval '25 hours', applied_expires_at=applied_expires_at - interval '25 hours'")
    await runUntilIdle(pool, host)
    expect(guard.readRegistries({ registryPath: host.registryPath }, 'demo-000000000000.demo.example.test').registry.targets).toEqual([])
  })
})
