import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { transaction } from '../../db.js'
import { clearVisitorOf } from '../transitions.js'
import { requestQuote } from '../service.js'
import { DemoEffectFailure } from '../scheduler.js'
import {
  acceptedRequest, ageSession, endDemo, engineOf, holdAllocation, lockWaiters, openDemoDatabase, pretendHost, resetDemo, retryNow, runUntilIdle, sessionRow, startDemo, storeCode, url, verifyCode, VISITOR,
  type PretendHost,
} from './support-engine.js'

describe.skipIf(!url)('what the demo keeps of a visitor', { timeout: 60_000 }, () => {
  let pool: Pool, host: PretendHost
  beforeAll(async () => { pool = await openDemoDatabase() })
  beforeEach(async () => { await resetDemo(pool); host = await pretendHost() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  const QUOTE = 'Retail for fifty users'
  /** Every table that could hold a visitor's text, as one string per table that still does. */
  async function tablesNaming(...texts: string[]): Promise<string[]> {
    const tables = (await pool.query<{ name: string }>("SELECT tablename AS name FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'demo\\_%' OR tablename IN ('commercial_outbox', 'audit_events')) ORDER BY 1")).rows
    const naming: string[] = []
    for (const { name } of tables) {
      if ((await pool.query(`SELECT 1 FROM ${name} t WHERE EXISTS (SELECT 1 FROM unnest($1::text[]) needle WHERE position(lower(needle) IN lower(t::text)) > 0) LIMIT 1`, [texts])).rowCount) naming.push(name)
    }
    return naming
  }
  const visitorTexts = (email: string) => [email, VISITOR.name, VISITOR.company, VISITOR.mobile, VISITOR.pageUrl, QUOTE, 'Alternate Person', '+966500000099']
  const left = async (table: string) => (await pool.query<{ rows: number }>(`SELECT count(*)::int AS rows FROM ${table}`)).rows[0]!.rows

  it('keeps nothing the visitor typed once the demo is dropped, whichever form led to it', async () => {
    const demo = await startDemo(pool, 'typed-by-visitor@mail.example.test')
    await runUntilIdle(pool, host)
    const again = await acceptedRequest(pool, demo.email)
    await storeCode(pool, demo.email)
    await verifyCode(pool, again)
    await requestQuote(pool, { tenantId: (await sessionRow(pool, demo.sessionId)).tenant_id, quote: { company: 'New Co', activity: QUOTE, contact: 'alternate', contact_name: 'Alternate Person', contact_mobile: '+966500000099' } })
    expect(await tablesNaming(...visitorTexts(demo.email))).toEqual(['demo_quotes', 'demo_requests'])
    await ageSession(pool, demo.sessionId, '25 hours')
    await runUntilIdle(pool, host)
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped' })
    expect(await tablesNaming(...visitorTexts(demo.email))).toEqual([])
    expect((await pool.query('SELECT 1 FROM demo_requests WHERE purged_at IS NOT NULL AND lead_id IS NOT NULL')).rowCount).toBe(2)
  })

  it('clears a failed demo at once, before its cleanup drop', async () => {
    const demo = await startDemo(pool)
    host.before = () => { throw new DemoEffectFailure('demo_command_failed', true) }
    for (let attempt = 0; attempt < 2; attempt++) { await engineOf(pool, host).tick(); await retryNow(pool) }
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'failed', dropped_at: null })
    expect(await tablesNaming(...visitorTexts(demo.email))).toEqual([])
  })

  it('clears a form without a demo after a day and not before, and never the form of a demo that still runs', async () => {
    const idle = await acceptedRequest(pool)
    const demo = await startDemo(pool)
    await runUntilIdle(pool, host)
    await pool.query("UPDATE demo_requests SET created_at=created_at - interval '23 hours 59 minutes'")
    await engineOf(pool, host).tick()
    expect(await tablesNaming(idle.email)).toEqual(['demo_requests'])
    await pool.query("UPDATE demo_requests SET created_at=created_at - interval '2 minutes'")
    await engineOf(pool, host).tick()
    expect(await tablesNaming(idle.email)).toEqual([])
    expect(await tablesNaming(demo.email)).toEqual(['demo_requests'])
  })

  it('keeps a form that a second, unfinished demo was made from when the first demo ends', async () => {
    const first = await startDemo(pool)
    const again = await acceptedRequest(pool, first.email)
    await storeCode(pool, first.email)
    await verifyCode(pool, again)
    await endDemo(pool, first.sessionId, 'drained', true)
    await storeCode(pool, first.email)
    expect(await verifyCode(pool, again)).toMatchObject({ outcome: 'preparing' })
    await pool.query("UPDATE demo_sessions SET state='dropped', dropped_at=now() WHERE id=$1", [first.sessionId])
    await transaction(pool, client => clearVisitorOf(client, first.sessionId))
    expect((await pool.query('SELECT id FROM demo_requests WHERE purged_at IS NULL')).rows).toEqual([{ id: again.requestId }])
  })

  it('waits with a day-old form while a demo is being made from it', async () => {
    const request = await acceptedRequest(pool)
    await storeCode(pool, request.email)
    const releaseAllocation = await holdAllocation(pool)
    const verifying = verifyCode(pool, request)
    await lockWaiters(pool, 1)
    // A day old for the sweep that starts now, and not yet for the verify that started before.
    await pool.query("UPDATE demo_requests SET created_at=now() - interval '24 hours'")
    host.before = () => { throw new DemoEffectFailure('runtime_busy', true) }
    const sweeping = engineOf(pool, host).tick()
    await lockWaiters(pool, 2)
    await releaseAllocation()
    const [answer] = await Promise.all([verifying, sweeping])
    const kept = (await tablesNaming(request.email)).length === 1
    expect([answer.outcome, kept]).toEqual(['preparing', true])
  })

  it('closes a form the CRM never took after its day, with its outbox row', async () => {
    const request = await acceptedRequest(pool)
    await pool.query("UPDATE demo_requests SET intake_state='pending', lead_id=NULL, created_at=now() - interval '25 hours'")
    await pool.query("INSERT INTO commercial_outbox(id, kind, aggregate_id, dedupe_key, payload) VALUES($1, 'demo.intake', $2, 'intake', $3)", [randomUUID(), request.requestId, { request_id: request.requestId }])
    await engineOf(pool, host).tick()
    expect((await pool.query('SELECT intake_state, email FROM demo_requests')).rows).toEqual([{ intake_state: 'expired', email: null }])
    expect((await pool.query("SELECT status, payload->>'error' AS error FROM commercial_outbox WHERE aggregate_id=$1", [request.requestId])).rows).toEqual([{ status: 'failed', error: 'window_closed' }])
  })

  it('expires request-bound SMS codes and clears remaining proofs when visitor data is purged', async () => {
    const one = await acceptedRequest(pool, 'one@visitor.example.test')
    await storeCode(pool, one.email)
    await pool.query("UPDATE demo_codes SET expires_at=now() - interval '1 second'")
    const two = await acceptedRequest(pool, 'two@visitor.example.test')
    await storeCode(pool, two.email)
    await engineOf(pool, host).tick()
    expect(await left('demo_codes')).toBe(1)
    await pool.query("UPDATE demo_requests SET created_at=now() - interval '25 hours'")
    await engineOf(pool, host).tick()
    expect(await left('demo_codes')).toBe(0)
  })

  it('deletes used-up codes and deliveries, and a demo a month after it was dropped unless its cooldown still runs', async () => {
    const digest = Buffer.alloc(32)
    await pool.query("INSERT INTO demo_deliveries(id, recipient_key, address_key, created_at) VALUES($1, $3, $3, now() - interval '49 hours'), ($2, $3, $3, now() - interval '47 hours')", [randomUUID(), randomUUID(), digest])
    const demo = await startDemo(pool)
    await runUntilIdle(pool, host)
    // A pending contact callback, rather than a forbidden lifecycle job, protects its receipt until settlement.
    await requestQuote(pool, { tenantId: (await sessionRow(pool, demo.sessionId)).tenant_id, quote: { company: 'New Co', activity: QUOTE, contact: 'alternate', contact_name: 'Alternate Person', contact_mobile: '+966500000099' } })
    await endDemo(pool, demo.sessionId, 'operator')
    await runUntilIdle(pool, host)
    await ageSession(pool, demo.sessionId, '31 days')
    await pool.query("UPDATE demo_requests SET created_at=created_at - interval '32 days'")
    await engineOf(pool, host).tick()
    expect([await left('demo_codes'), await left('demo_deliveries'), await left('demo_sessions'), await left('demo_requests')]).toEqual([0, 1, 1, 1])

    await pool.query('UPDATE demo_claims SET revoked_at=now()')
    await engineOf(pool, host).tick()
    expect([await left('demo_sessions'), await left('demo_handoffs'), await left('demo_claims'), await left('demo_requests')]).toEqual([0, 0, 0, 1])
    await pool.query(`UPDATE commercial_outbox SET status='failed', processed_at=now(), payload=payload || '{"error":"window_closed"}'::jsonb WHERE kind='demo.quote' AND status='pending'`)
    await engineOf(pool, host).tick()
    expect(await left('demo_requests')).toBe(0)
  })
})
