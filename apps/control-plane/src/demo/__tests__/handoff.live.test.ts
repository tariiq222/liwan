import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { DemoEffectFailure } from '../scheduler.js'
import { demoStatus, redeem, requestQuote } from '../service.js'
import {
  acceptedRequest, ageSession, endDemo, engineOf, handoffRows, KEYS, lockWaiters, openDemoDatabase, pretendHost, resetDemo, retryNow, runUntilIdle, sessionRow, startDemo, storeCode, url,
  verifyCode, type PretendHost, type StartedDemo,
} from './support-engine.js'

describe.skipIf(!url)('demo entry links', { timeout: 60_000 }, () => {
  let pool: Pool, host: PretendHost
  beforeAll(async () => { pool = await openDemoDatabase() })
  beforeEach(async () => { await resetDemo(pool); host = await pretendHost() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const status = (demo: StartedDemo) => demoStatus(pool, KEYS, demo)
  async function readyLink(demo: StartedDemo): Promise<{ token: string; tenantId: string }> {
    const answer = await status(demo)
    if (answer.status !== 'ready') throw new Error(`expected a ready link, got ${answer.status}`)
    const session = await sessionRow(pool, demo.sessionId)
    const [page, token] = answer.enterUrl.split('#token=')
    expect(page).toBe(`https://${session.host}/demo/enter`)
    expect(token).toMatch(/^[A-Za-z0-9_-]{43}$/)
    return { token: token!, tenantId: session.tenant_id }
  }
  async function readyDemo(): Promise<StartedDemo> {
    const demo = await startDemo(pool)
    await runUntilIdle(pool, host)
    return demo
  }
  const boxesOf = async (demo: StartedDemo) => (await handoffRows(pool, demo.sessionId)).map(row => [row.state, row.boxes])

  it('goes from preparing to ready, stays readable, and gives the credentials once', async () => {
    const demo = await startDemo(pool)
    expect(await status(demo)).toEqual({ status: 'preparing' })
    await runUntilIdle(pool, host)
    const link = await readyLink(demo)
    expect(await readyLink(demo)).toEqual(link)
    expect(await boxesOf(demo)).toEqual([['ready', 2]])

    const session = await sessionRow(pool, demo.sessionId)
    expect(await redeem(pool, KEYS, link)).toEqual({
      login: demo.email, password: host.databases.get(session.database_name)!.password, deviceToken: 'synthetic-device-1', expiresAt: session.expires_at.toISOString(),
    })
    expect(await boxesOf(demo)).toEqual([['redeemed', 0]])
    expect(await redeem(pool, KEYS, link)).toBeNull()
    expect(await status(demo)).toEqual({ status: 'expired' })
  })

  it('says expired for an unknown demo and for a wrong secret', async () => {
    const demo = await readyDemo()
    expect(await demoStatus(pool, KEYS, { sessionId: demo.sessionId, statusSecret: 'x'.repeat(43) })).toEqual({ status: 'expired' })
    expect(await demoStatus(pool, KEYS, { sessionId: demo.requestId, statusSecret: demo.statusSecret })).toEqual({ status: 'expired' })
  })

  it('refuses the link on the host of another demo and leaves it usable on its own', async () => {
    const demo = await readyDemo()
    const other = await readyDemo()
    const link = await readyLink(demo)
    expect(await redeem(pool, KEYS, { ...link, tenantId: (await readyLink(other)).tenantId })).toBeNull()
    expect(await redeem(pool, KEYS, link)).toMatchObject({ login: demo.email })
  })

  it.each([
    ['its five minutes are over', "UPDATE demo_handoffs SET expires_at=now() - interval '1 second'"],
    ['the host is not published', 'UPDATE demo_sessions SET registry_published=false'],
    ['the demo ran out', "UPDATE demo_sessions SET created_at=created_at - interval '25 hours', expires_at=expires_at - interval '25 hours'"],
  ])('refuses the link when %s', async (_name, change) => {
    const demo = await readyDemo()
    const link = await readyLink(demo)
    await pool.query(change)
    expect(await redeem(pool, KEYS, link)).toBeNull()
  })

  it('wipes the boxes when the demo is ended', async () => {
    const demo = await readyDemo()
    const link = await readyLink(demo)
    await endDemo(pool, demo.sessionId, 'operator')
    expect(await boxesOf(demo)).toEqual([['expired', 0]])
    expect(await redeem(pool, KEYS, link)).toBeNull()
  })

  it('wipes an unused link at the sweep, and gives up a link that waited longer than its status secret lives', async () => {
    const demo = await readyDemo()
    await pool.query("UPDATE demo_handoffs SET expires_at=now() - interval '1 second'")
    expect(await status(demo)).toEqual({ status: 'expired' })
    await engineOf(pool, host).tick()
    expect(await boxesOf(demo)).toEqual([['expired', 0]])

    const waiting = await startDemo(pool)
    await pool.query("UPDATE demo_handoffs SET status_expires_at=now() - interval '1 second' WHERE session_id=$1", [waiting.sessionId])
    expect(await status(waiting)).toEqual({ status: 'expired' })
    await engineOf(pool, host).tick()
    expect(await boxesOf(waiting)).toEqual([['expired', 0]])
  })

  it('gives the link to one of two redeems that both found it', async () => {
    const link = await readyLink(await readyDemo())
    const holder = await pool.connect()
    await holder.query('BEGIN; SELECT 1 FROM demo_handoffs FOR UPDATE')
    const redeems = [redeem(pool, KEYS, link), redeem(pool, KEYS, link)]
    await lockWaiters(pool, 2)
    await holder.query('COMMIT')
    holder.release()
    expect((await Promise.all(redeems)).filter(Boolean)).toHaveLength(1)
  })

  it('gives the link to at most one side of a redeem against the sweep or the end of the demo', async () => {
    const expireSoon = () => pool.query("UPDATE demo_handoffs SET expires_at=clock_timestamp() + interval '4 milliseconds' WHERE state='ready'")
    const rivals = [async () => { await engineOf(pool, host).tick() }, async (demo: StartedDemo) => { await endDemo(pool, demo.sessionId, 'operator') }]
    for (let round = 0; round < 12; round++) {
      await resetDemo(pool)
      const demo = await readyDemo()
      const link = await readyLink(demo)
      const rival = round % rivals.length
      if (rival === 0) await expireSoon()
      const [given] = await Promise.all([redeem(pool, KEYS, link), rivals[rival]!(demo)])
      await new Promise(resolve => setTimeout(resolve, 5))
      await engineOf(pool, host).tick()
      expect(await boxesOf(demo)).toEqual([[given ? 'redeemed' : 'expired', 0]])
      expect(await redeem(pool, KEYS, link)).toBeNull()
    }
  })

  describe('re-entry', () => {
    async function reenter(demo: StartedDemo): Promise<StartedDemo> {
      const request = await acceptedRequest(pool, demo.email)
      await storeCode(pool, demo.email)
      const answer = await verifyCode(pool, request)
      if (answer.outcome !== 'preparing') throw new Error('expected a re-entry')
      return { ...request, sessionId: answer.sessionId, statusSecret: answer.statusSecret }
    }

    it('uses the credentials of the clone when it was asked for before the clone ended', async () => {
      const demo = await startDemo(pool)
      const again = await reenter(demo)
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual(['clone'])
      const [one, two] = [await readyLink(demo), await readyLink(again)]
      expect(one.token).not.toBe(two.token)
      expect((await redeem(pool, KEYS, one))!.password).toBe((await redeem(pool, KEYS, two))!.password)
    })

    it('rotates the credentials of a running demo and kills the older unused link', async () => {
      const demo = await readyDemo()
      const older = await readyLink(demo)
      const again = await reenter(demo)
      expect(await status(again)).toEqual({ status: 'preparing' })
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual(['clone', 'rotate'])
      expect(await redeem(pool, KEYS, older)).toBeNull()
      const current = await redeem(pool, KEYS, await readyLink(again))
      expect(current!.password).toBe(host.databases.get((await sessionRow(pool, demo.sessionId)).database_name)!.password)
    })

    it('retries a rotation that fails and gives it up after five minutes', async () => {
      const demo = await readyDemo()
      const again = await reenter(demo)
      host.before = moment => { if (moment === 'rotate') throw new DemoEffectFailure('demo_command_failed', true) }
      await engineOf(pool, host).tick()
      expect(await status(again)).toEqual({ status: 'preparing' })
      await pool.query("UPDATE demo_handoffs SET created_at=created_at - interval '6 minutes' WHERE state='pending'")
      await retryNow(pool)
      await engineOf(pool, host).tick()
      expect(await status(again)).toEqual({ status: 'failed' })
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'active', registry_published: true })
    })
  })

  describe('quote', () => {
    const quotes = async () => (await pool.query("SELECT kind, payload FROM commercial_outbox WHERE kind='demo.quote' OR dedupe_key LIKE 'quote:%' ORDER BY kind")).rows

    it('queues one contact-only callback per demo even when clicks overlap, without a lifecycle job', async () => {
      const demo = await readyDemo()
      const { tenant_id: tenantId } = await sessionRow(pool, demo.sessionId)
      const answers = await Promise.all(Array.from({ length: 6 }, () => requestQuote(pool, { tenantId })))
      expect(answers).toEqual(Array(6).fill('received'))
      expect(await quotes()).toEqual([{ kind: 'demo.quote', payload: { request_id: demo.requestId } }])
      expect((await pool.query('SELECT message FROM demo_quotes')).rows).toEqual([{ message: null }])
      await pool.query('UPDATE demo_quotes SET sent_at=now()')
      expect(await requestQuote(pool, { tenantId })).toBe('received')
      expect((await pool.query('SELECT count(*)::int AS count FROM demo_quotes')).rows).toEqual([{ count: 1 }])
    })

    it('retains the attempt cap when all historical callbacks failed', async () => {
      const demo = await readyDemo()
      const { tenant_id: tenantId } = await sessionRow(pool, demo.sessionId)
      for (let attempt = 0; attempt < 5; attempt++) {
        expect(await requestQuote(pool, { tenantId })).toBe('received')
        await pool.query("UPDATE commercial_outbox SET status='failed', processed_at=now() WHERE kind='demo.quote'")
      }
      expect(await requestQuote(pool, { tenantId })).toBe('rate_limited')
    })

    it.each([
      "registry_published=false", "database_verified_at=NULL", "state='provisioning', registry_published=false, database_verified_at=NULL",
      "state='dropping', end_reason='operator', ended_at=now()",
    ])('does not accept a callback for a demo without live publication: %s', async change => {
      const demo = await readyDemo()
      const { tenant_id: tenantId } = await sessionRow(pool, demo.sessionId)
      await pool.query(`UPDATE demo_sessions SET ${change}`)
      expect(await requestQuote(pool, { tenantId })).toBe('not_found')
      expect(await quotes()).toEqual([])
    })

    it('knows only a running demo', async () => {
      const demo = await readyDemo()
      const { tenant_id: tenantId } = await sessionRow(pool, demo.sessionId)
      expect(await requestQuote(pool, { tenantId: 'demo_000000000000' })).toBe('not_found')
      await ageSession(pool, demo.sessionId, '25 hours')
      expect(await requestQuote(pool, { tenantId })).toBe('not_found')
    })
  })
})
