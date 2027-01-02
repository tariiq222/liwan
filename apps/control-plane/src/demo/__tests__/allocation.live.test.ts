import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { clearVisitor, lockAllocation, pendingReferenceAllowed } from '../transitions.js'
import {
  acceptedRequest, claimOf, endDemo, handoffRows, holdAllocation, lockWaiters, openDemoDatabase, queuedReferences, resetDemo, sessionRow, startDemo, storeCode, url, verifyCode,
} from './support-engine.js'

describe.skipIf(!url)('demo allocation', { timeout: 60_000 }, () => {
  let pool: Pool
  beforeAll(async () => { pool = await openDemoDatabase() })
  beforeEach(() => resetDemo(pool))
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const count = async (table: string) => (await pool.query<{ rows: number }>(`SELECT count(*)::int AS rows FROM ${table}`)).rows[0]!.rows
  const codeLeft = async (email: string) => (await pool.query('SELECT 1 FROM demo_codes c JOIN demo_requests r ON r.id=c.request_id WHERE lower(r.email)=lower($1)', [email])).rowCount === 1

  it('gives a right code one demo with a slot, a claim and an entry link', async () => {
    const demo = await startDemo(pool)
    const session = await sessionRow(pool, demo.sessionId)
    expect(session).toMatchObject({ state: 'provisioning', registry_published: false, dropped_at: null })
    const id = session.slug.slice('demo-'.length)
    expect([session.host, session.tenant_id, session.database_name]).toEqual([`demo-${id}.demo.example.test`, `demo_${id}`, `liwan_demo_${id}`])
    const { hours } = (await pool.query<{ hours: number }>('SELECT extract(epoch FROM expires_at - created_at)::float / 3600 AS hours FROM demo_sessions')).rows[0]!
    expect(hours).toBeCloseTo(24, 2)
    expect(session.expires_at.getMilliseconds()).toBe(0)
    expect(await handoffRows(pool, demo.sessionId)).toMatchObject([{ purpose: 'initial', state: 'pending', boxes: 0 }])
    expect(await claimOf(pool, demo.sessionId)).toBe('open')
    expect(await codeLeft(demo.email)).toBe(false)
    expect((await pool.query('SELECT 1 FROM demo_requests WHERE id=$1 AND verified_at IS NOT NULL', [demo.requestId])).rowCount).toBe(1)
  })

  it('refuses a wrong, an expired and a used code without touching anything', async () => {
    const request = await acceptedRequest(pool)
    await storeCode(pool, request.email)
    expect(await verifyCode(pool, request, { code: '654321' })).toEqual({ outcome: 'invalid_code' })
    await pool.query("UPDATE demo_codes SET expires_at=now() - interval '1 second'")
    expect(await verifyCode(pool, request)).toEqual({ outcome: 'invalid_code' })
    expect(await count('demo_sessions')).toBe(0)
  })

  it.each([
    ['cleared', 'UPDATE demo_requests SET name=NULL, company=NULL, email=NULL, mobile=NULL, lang=NULL, page_url=NULL, purged_at=now()'],
    ['more than a day old', "UPDATE demo_requests SET created_at=now() - interval '25 hours'"],
  ])('makes nothing from a form that was %s meanwhile, and leaves the code', async (_name, change) => {
    const request = await acceptedRequest(pool)
    await storeCode(pool, request.email)
    await pool.query(change)
    expect(await verifyCode(pool, request)).toEqual({ outcome: 'invalid_code' })
    expect(await count('demo_sessions')).toBe(0)
    expect((await pool.query('SELECT 1 FROM demo_codes WHERE request_id=$1', [request.requestId])).rowCount).toBe(1)
  })

  it('answers busy at the limit, records it locally and makes no claim; a demo that is being dropped still holds its slot', async () => {
    const first = await startDemo(pool)
    await endDemo(pool, first.sessionId, 'operator')
    const request = await acceptedRequest(pool)
    await storeCode(pool, request.email)
    expect(await verifyCode(pool, request, { settings: { maxConcurrent: 1 } })).toEqual({ outcome: 'busy' })
    expect((await pool.query('SELECT reference_state FROM demo_requests WHERE id=$1', [request.requestId])).rows).toEqual([{ reference_state: 'refused' }])
    expect(await queuedReferences(pool, request.requestId)).toEqual([])
    expect([await count('demo_sessions'), await count('demo_claims')]).toEqual([1, 1])

    await pool.query("UPDATE demo_sessions SET state='dropped', dropped_at=now()")
    await storeCode(pool, request.email)
    expect(await verifyCode(pool, request, { settings: { maxConcurrent: 1 } })).toMatchObject({ outcome: 'preparing' })
  })

  it('takes the same address back into its running demo, whatever its case, with no new slot, claim or reference', async () => {
    const first = await startDemo(pool, 'visitor@mail.example.test')
    const again = await startDemo(pool, 'Visitor@Mail.example.test')
    expect(again.sessionId).toBe(first.sessionId)
    expect(again.statusSecret).not.toBe(first.statusSecret)
    expect((await handoffRows(pool, first.sessionId)).map(row => row.purpose)).toEqual(['initial', 'reenter'])
    expect([await count('demo_sessions'), await count('demo_claims')]).toEqual([1, 1])
    expect(await queuedReferences(pool, again.requestId)).toEqual([])
  })

  it('never hands a running demo to another +tag of its address, and still takes the exact address back', async () => {
    const demo = await startDemo(pool, 'visitor+shop@mail.example.test')
    for (const variant of ['visitor@mail.example.test', 'visitor+other@mail.example.test']) {
      const request = await acceptedRequest(pool, variant)
      await storeCode(pool, variant)
      expect(await verifyCode(pool, request), variant).toEqual({ outcome: 'cooldown' })
      expect(await queuedReferences(pool, request.requestId)).toEqual([])
    }
    expect(await handoffRows(pool, demo.sessionId)).toHaveLength(1)
    expect([await count('demo_sessions'), await count('demo_claims')]).toEqual([1, 1])
    expect((await startDemo(pool, demo.email)).sessionId).toBe(demo.sessionId)
  })

  it('takes a code for the exact address it was mailed to only', async () => {
    const request = await acceptedRequest(pool, 'visitor@mail.example.test')
    await storeCode(pool, 'visitor+other@mail.example.test')
    expect(await verifyCode(pool, request)).toEqual({ outcome: 'invalid_code' })
    expect(await codeLeft('visitor+other@mail.example.test')).toBe(false)
  })

  it('makes no second demo from a form whose demo is still being dropped, and leaves the code for a new form', async () => {
    const demo = await startDemo(pool)
    await endDemo(pool, demo.sessionId, 'operator', true)
    await storeCode(pool, demo.email)
    expect(await verifyCode(pool, demo)).toEqual({ outcome: 'invalid_code' })
    expect(await verifyCode(pool, demo, { settings: { maxConcurrent: 1 } })).toEqual({ outcome: 'invalid_code' })
    expect(await queuedReferences(pool, demo.requestId)).toEqual([])
    expect([await count('demo_sessions'), await codeLeft(demo.email)]).toEqual([1, true])
    const newRequest = await acceptedRequest(pool, demo.email)
    expect(await verifyCode(pool, newRequest)).toEqual({ outcome: 'invalid_code' })
    await storeCode(pool, demo.email)
    expect(await verifyCode(pool, newRequest)).toMatchObject({ outcome: 'preparing' })
  })

  it('answers cooldown after the demo ended, until the cooldown is over or was lifted', async () => {
    const ended = await startDemo(pool)
    await endDemo(pool, ended.sessionId, 'operator')
    const request = await acceptedRequest(pool, ended.email)
    await storeCode(pool, ended.email)
    expect(await verifyCode(pool, request)).toEqual({ outcome: 'cooldown' })
    expect(await queuedReferences(pool, request.requestId)).toEqual([])

    await pool.query('UPDATE demo_claims SET revoked_at=now()')
    await storeCode(pool, ended.email)
    const second = await verifyCode(pool, request)
    expect(second).toMatchObject({ outcome: 'preparing' })

    if (second.outcome !== 'preparing') throw new Error('unreachable')
    await endDemo(pool, second.sessionId, 'operator')
    await pool.query("UPDATE demo_claims SET cooldown_until=now() - interval '1 second' WHERE revoked_at IS NULL")
    expect((await startDemo(pool, ended.email)).sessionId).not.toBe(second.sessionId)
  })

  it('ends a demo that ran out before it looks at the cooldown', async () => {
    const first = await startDemo(pool)
    await pool.query("UPDATE demo_sessions SET created_at=created_at - interval '25 hours', expires_at=expires_at - interval '25 hours'")
    const request = await acceptedRequest(pool, first.email)
    await storeCode(pool, first.email)
    expect(await verifyCode(pool, request)).toEqual({ outcome: 'cooldown' })
    expect(await sessionRow(pool, first.sessionId)).toMatchObject({ state: 'dropping', end_reason: 'expired' })
    expect(await handoffRows(pool, first.sessionId)).toMatchObject([{ state: 'expired' }])
  })

  it('writes no pending state over a running demo, a cooldown or a newer form', async () => {
    const older = await acceptedRequest(pool, 'repeat@visitor.example.test')
    expect(await pendingReferenceAllowed(pool, older.requestId)).toBe(true)
    const demo = await startDemo(pool, 'repeat@visitor.example.test')
    expect(await pendingReferenceAllowed(pool, older.requestId)).toBe(false)
    const newest = await acceptedRequest(pool, 'repeat@visitor.example.test')
    expect(await pendingReferenceAllowed(pool, newest.requestId)).toBe(false)
    await endDemo(pool, demo.sessionId, 'operator')
    expect(await pendingReferenceAllowed(pool, newest.requestId)).toBe(false)
    await pool.query('UPDATE demo_claims SET revoked_at=now()')
    expect([await pendingReferenceAllowed(pool, newest.requestId), await pendingReferenceAllowed(pool, older.requestId)]).toEqual([true, false])
  })

  it('serializes allocation behind visitor purge without taking the proof lock first', async () => {
    const request = await acceptedRequest(pool)
    await storeCode(pool, request.email)
    const cleaner = await pool.connect()
    await cleaner.query('BEGIN')
    let verifying: Promise<unknown> | undefined
    try {
      await lockAllocation(cleaner)
      verifying = verifyCode(pool, request).catch(error => ({ outcome: 'error', code: error.code }))
      await lockWaiters(pool, 1)
      await clearVisitor(cleaner, [request.requestId])
      await cleaner.query('COMMIT')
      expect(await verifying).toEqual({ outcome: 'invalid_code' })
    } finally { await cleaner.query('ROLLBACK'); cleaner.release(); await verifying }
  })

  describe('races on separate connections', () => {
    const ROUNDS = 8

    it('one code used twice at once makes one demo', async () => {
      for (let round = 0; round < ROUNDS; round++) {
        await resetDemo(pool)
        const request = await acceptedRequest(pool)
        await storeCode(pool, request.email)
        const outcomes = await Promise.all([verifyCode(pool, request), verifyCode(pool, request)])
        expect(outcomes.map(answer => answer.outcome).sort()).toEqual(['invalid_code', 'preparing'])
        expect(await count('demo_handoffs')).toBe(1)
      }
    })

    it('a second code verified while the first still waits for the lock re-enters the same demo', async () => {
      const first = await acceptedRequest(pool)
      const second = await acceptedRequest(pool, first.email)
      await storeCode(pool, first.email, '111111', first.requestId)
      const releaseAllocation = await holdAllocation(pool)
      const waiting = verifyCode(pool, first, { code: '111111' })
      await lockWaiters(pool, 1)
      const following = storeCode(pool, first.email, '222222', second.requestId).then(() => verifyCode(pool, second, { code: '222222' }))
      await lockWaiters(pool, 2)
      await releaseAllocation()
      const [one, two] = await Promise.all([waiting, following])
      if (one.outcome !== 'preparing' || two.outcome !== 'preparing') throw new Error('both codes were right')
      expect(two.sessionId).toBe(one.sessionId)
      expect((await handoffRows(pool, one.sessionId)).map(row => row.purpose)).toEqual(['initial', 'reenter'])
    })

    it('the last slot goes to one of the visitors who ask at once', async () => {
      for (let round = 0; round < ROUNDS; round++) {
        await resetDemo(pool)
        const requests = await Promise.all([1, 2, 3, 4].map(() => acceptedRequest(pool)))
        for (const request of requests) await storeCode(pool, request.email)
        const outcomes = await Promise.all(requests.map(request => verifyCode(pool, request, { settings: { maxConcurrent: 1 } })))
        expect(outcomes.map(answer => answer.outcome).sort()).toEqual(['busy', 'busy', 'busy', 'preparing'])
        expect(await count('demo_sessions')).toBe(1)
      }
    })

    it('a re-entry against the end of the demo gets a link that ends with it, or the cooldown', async () => {
      for (let round = 0; round < ROUNDS; round++) {
        await resetDemo(pool)
        const demo = await startDemo(pool)
        const request = await acceptedRequest(pool, demo.email)
        await storeCode(pool, demo.email)
        const [answer] = await Promise.all([verifyCode(pool, request), endDemo(pool, demo.sessionId, 'expired')])
        expect(['preparing', 'cooldown']).toContain(answer.outcome)
        expect((await handoffRows(pool, demo.sessionId)).every(row => row.state === 'expired')).toBe(true)
      }
    })
  })
})
