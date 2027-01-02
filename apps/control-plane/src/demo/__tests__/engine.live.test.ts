import { writeFile } from 'node:fs/promises'
import * as fs from 'node:fs/promises'
import { join } from 'node:path'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { transaction } from '../../db.js'
import { enqueueOutbox } from '../../commercial/outbox.js'
import { emailKey } from '../crypto.js'
import { createRequest, submitIntake } from '../intake.js'
import { DemoEffectFailure } from '../scheduler.js'
import { demoStatus } from '../service.js'
import { setReference, type ReferenceState } from '../transitions.js'
import {
  acceptedRequest, ageSession, claimOf, demoFrom, endDemo, engineOf, handoffRows, holdAllocation, KEYS, lockWaiters, openDemoDatabase, pretendHost, localReference, resetDemo, retryNow, runUntilIdle, sessionRow,
  SETTINGS, startDemo, storeCode, url, verifyCode, VISITOR, type PretendHost,
} from './support-engine.js'

// The real file system with a rename that can be made to fail.
vi.mock('node:fs/promises', async importOriginal => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  return { ...actual, rename: vi.fn(actual.rename) }
})

describe.skipIf(!url)('demo engine', { timeout: 60_000 }, () => {
  let pool: Pool, host: PretendHost
  beforeAll(async () => { pool = await openDemoDatabase() })
  beforeEach(async () => { await resetDemo(pool); host = await pretendHost() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })
  afterEach(async () => {
    expect((await pool.query("SELECT 1 FROM commercial_outbox WHERE kind='demo.reference' AND status='pending'")).rows).toEqual([])
  })

  async function runningDemo() {
    const demo = await startDemo(pool)
    await runUntilIdle(pool, host)
    return { ...demo, session: await sessionRow(pool, demo.sessionId) }
  }
  const lease = async () => (await pool.query('SELECT lease_holder, lease_until FROM demo_registry_state')).rows[0]
  const LEAD = 4_001
  const ONE_VISITOR = 'visitor@mail.example.test'
  const form = (email?: string) => acceptedRequest(pool, email, LEAD)
  const report = (requestId: string, state: ReferenceState) => transaction(pool, client => setReference(client, requestId, state))
  const end = async (sessionId: string) => { await endDemo(pool, sessionId, 'operator', true); await runUntilIdle(pool, host) }
  /** The latest local lifecycle state of this lead, without exporting it to the CRM. */
  const lastReported = async () => (await pool.query<{ id: string; state: string }>(
    'SELECT id, reference_state AS state FROM demo_requests WHERE lead_id=$1 AND reference_state IS NOT NULL ORDER BY reference_at DESC LIMIT 1', [LEAD])).rows[0]

  it('clones, publishes, and only then opens the link and records the local active state', async () => {
    const demo = await startDemo(pool)
    const engine = engineOf(pool, host)
    host.after = async () => {
      expect(await host.publishedHosts()).toEqual([])
      expect(await demoStatus(pool, KEYS, demo)).toEqual({ status: 'preparing' })
      expect(await localReference(pool, demo.requestId)).toEqual(null)
    }
    await engine.tick()
    const session = await sessionRow(pool, demo.sessionId)
    expect(session).toMatchObject({ state: 'active', registry_published: true, failures: 0 })
    expect(session.applied_expires_at).toEqual(session.expires_at)
    expect(host.cloned).toEqual([{ database: session.database_name, host: session.host, expiresAt: session.expires_at.toISOString().replace('.000Z', '.000000Z'), login: demo.email, adminName: VISITOR.name, companyName: VISITOR.company }])
    expect(await host.publishedHosts()).toEqual([session.host])
    expect(await demoStatus(pool, KEYS, demo)).toMatchObject({ status: 'ready' })
    expect(await localReference(pool, demo.requestId)).toEqual('active')
    expect(await lease()).toEqual({ lease_holder: null, lease_until: null })
    await engine.tick()
    expect(host.calls).toEqual(['clone'])
  })

  it('settles obsolete CRM references locally even while new demos and lead delivery are switched off', async () => {
    const request = await acceptedRequest(pool)
    await report(request.requestId, 'pending')
    await enqueueOutbox(pool, { kind: 'demo.reference', aggregate_id: request.requestId, dedupe_key: 'old-pending', payload: { request_id: request.requestId } })
    await engineOf(pool, host, { settings: null }).tick()
    expect((await pool.query("SELECT status,payload FROM commercial_outbox WHERE kind='demo.reference'")).rows).toEqual([
      { status: 'failed', payload: { request_id: request.requestId, error: 'delivery_disabled' } },
    ])
    expect((await pool.query('SELECT lead_id,email,reference_state FROM demo_requests')).rows).toEqual([
      { lead_id: expect.any(Number), email: request.email, reference_state: 'pending' },
    ])
    // This historical receipt is deliberate; the per-test guard below checks that no pending lifecycle job remains.
  })

  it('runs one effect in a pass', async () => {
    await startDemo(pool); await startDemo(pool)
    const engine = engineOf(pool, host)
    await engine.tick()
    expect(host.calls).toEqual(['clone'])
    await engine.tick()
    expect(host.calls).toEqual(['clone', 'clone'])
    expect(await host.publishedHosts()).toHaveLength(2)
  })

  it('takes the host off the file and records it before the drop, tries the quotes last, then frees the slot', async () => {
    const demo = await runningDemo()
    const sibling = await runningDemo()
    await ageSession(pool, demo.sessionId, '25 hours')
    const seen: unknown[] = []
    host.before = async moment => { seen.push([moment, await host.publishedHosts(), (await sessionRow(pool, demo.sessionId)).registry_published]) }
    const leadDelivery = { deliverDue: async () => {}, lastQuotes: async (requestId: string) => { seen.push(['quotes', requestId]) } }
    await engineOf(pool, host, { leadDelivery }).tick()
    expect(seen).toEqual([['quotes', demo.requestId], ['drop', [sibling.session.host], false]])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped', end_reason: 'expired', dropped_at: expect.any(Date) })
    expect(await claimOf(pool, demo.sessionId)).toBe('open')
    expect(await localReference(pool, demo.requestId)).toEqual('ended')
    expect(await sessionRow(pool, sibling.sessionId)).toMatchObject({ state: 'active', registry_published: true })
  })

  describe('the end of a demo on a lead with more than one form', () => {
    it('is not told over a newer demo when the older one is dropped late', async () => {
      const older = await demoFrom(pool, await form(ONE_VISITOR))
      await runUntilIdle(pool, host)
      await endDemo(pool, older.sessionId, 'operator', true)
      const newer = await demoFrom(pool, await form(ONE_VISITOR))
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual(['clone', 'clone', 'drop'])
      expect(await sessionRow(pool, older.sessionId)).toMatchObject({ state: 'dropped' })
      expect(await localReference(pool, older.requestId)).toEqual('active')
      expect(await lastReported()).toEqual({ id: newer.requestId, state: 'active' })
      await end(newer.sessionId)
      expect(await lastReported()).toEqual({ id: newer.requestId, state: 'ended' })
    })

    it('follows the age of the demos, not of the forms, when the older form gets the newer demo', async () => {
      const firstForm = await form(ONE_VISITOR), secondForm = await form(ONE_VISITOR)
      await report(firstForm.requestId, 'pending')
      await report(secondForm.requestId, 'pending')
      const older = await demoFrom(pool, secondForm)
      await runUntilIdle(pool, host)
      await endDemo(pool, older.sessionId, 'operator', true)
      const newer = await demoFrom(pool, firstForm)
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual(['clone', 'clone', 'drop'])
      expect(await sessionRow(pool, older.sessionId)).toMatchObject({ state: 'dropped' })
      expect(await lastReported()).toEqual({ id: firstForm.requestId, state: 'active' })
      await end(newer.sessionId)
      expect(await sessionRow(pool, newer.sessionId)).toMatchObject({ state: 'dropped' })
      expect(await lastReported()).toEqual({ id: firstForm.requestId, state: 'ended' })
    })

    it.each([
      ['pending', 'after it ran', true], ['pending', 'before it reported anything', false],
      ['refused', 'after it ran', true], ['refused', 'before it reported anything', false],
    ] as const)('is told when a newer form was %s before the older form got the demo, and the demo ends %s', async (state, _when, ran) => {
      const olderForm = await form(ONE_VISITOR), newerForm = await form(ONE_VISITOR)
      await report(olderForm.requestId, 'pending')
      await report(newerForm.requestId, state)
      const demo = await demoFrom(pool, olderForm)
      if (ran) await runUntilIdle(pool, host)
      expect(await lastReported()).toEqual(ran ? { id: olderForm.requestId, state: 'active' } : { id: newerForm.requestId, state })
      await end(demo.sessionId)
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped' })
      expect(await lastReported()).toEqual({ id: olderForm.requestId, state: 'ended' })
    })

    it('is told when another form was refused while the demo was still being made', async () => {
      const demo = await demoFrom(pool, await form())
      await report((await form()).requestId, 'refused')
      await runUntilIdle(pool, host)
      expect(await lastReported()).toEqual({ id: demo.requestId, state: 'active' })
      await end(demo.sessionId)
      expect(await lastReported()).toEqual({ id: demo.requestId, state: 'ended' })
    })

    it('is not told over what another form reported after the demo did', async () => {
      const demo = await demoFrom(pool, await form())
      await runUntilIdle(pool, host)
      const later = await form()
      await report(later.requestId, 'refused')
      await end(demo.sessionId)
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped' })
      expect(await lastReported()).toEqual({ id: later.requestId, state: 'refused' })
    })

    it('is told for a demo that was extended after a newer one had ended', async () => {
      const older = await demoFrom(pool, await form()), newer = await demoFrom(pool, await form())
      await runUntilIdle(pool, host)
      await end(newer.sessionId)
      await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '1 hour' WHERE id=$1", [older.sessionId])
      await runUntilIdle(pool, host)
      expect(await lastReported()).toEqual({ id: older.requestId, state: 'active' })
      await end(older.sessionId)
      expect(await lastReported()).toEqual({ id: older.requestId, state: 'ended' })
    })
  })

  describe('a form whose code was never confirmed', () => {
    const pendingForm = async (email?: string) => {
      const made = await form(email)
      await report(made.requestId, 'pending')
      return made
    }
    /** Moves a form and what it reported back in time. */
    const age = (requestId: string, interval: string) => pool.query(
      `UPDATE demo_requests SET created_at = created_at - $2::interval, verified_at = verified_at - $2::interval, reference_at = reference_at - $2::interval WHERE id=$1`, [requestId, interval])
    /** A new worker process, whose first tick always sweeps. */
    const sweep = () => engineOf(pool, host).tick()
    const confirmInCooldown = async (request: { requestId: string; email: string }) => {
      await storeCode(pool, request.email)
      expect(await verifyCode(pool, request)).toEqual({ outcome: 'cooldown' })
    }
    /** The visitor had a demo on another lead, and its cooldown still runs. */
    const spendDemo = async () => {
      const spent = await startDemo(pool, ONE_VISITOR)
      await runUntilIdle(pool, host)
      await endDemo(pool, spent.sessionId, 'operator')
      await runUntilIdle(pool, host)
    }

    it('ends on the lead after 24 hours, not before, and once', async () => {
      const { requestId } = await pendingForm()
      await age(requestId, '23 hours 59 minutes')
      await sweep()
      expect(await localReference(pool, requestId)).toEqual('pending')
      await age(requestId, '2 minutes')
      await sweep()
      expect(await lastReported()).toEqual({ id: requestId, state: 'ended' })
      await sweep()
      expect(await localReference(pool, requestId)).toEqual('ended')
    })

    it('says nothing about a form that was confirmed without getting a demo', async () => {
      await spendDemo()
      const confirmed = await pendingForm(ONE_VISITOR)
      await confirmInCooldown(confirmed)
      await age(confirmed.requestId, '25 hours')
      await sweep()
      expect(await localReference(pool, confirmed.requestId)).toEqual('pending')
    })

    it('leaves a refused form refused', async () => {
      const refused = await pendingForm()
      await storeCode(pool, refused.email)
      expect(await verifyCode(pool, refused, { settings: { maxConcurrent: 0 } })).toEqual({ outcome: 'busy' })
      await age(refused.requestId, '25 hours')
      await sweep()
      expect(await localReference(pool, refused.requestId)).toEqual('refused')
    })

    it('leaves the lead to a newer form, whose own end is then told', async () => {
      const older = await pendingForm(), newer = await pendingForm()
      await age(older.requestId, '25 hours')
      await sweep()
      expect(await lastReported()).toEqual({ id: newer.requestId, state: 'pending' })
      await age(newer.requestId, '25 hours')
      await sweep()
      expect(await lastReported()).toEqual({ id: newer.requestId, state: 'ended' })
      expect(await localReference(pool, older.requestId)).toEqual('pending')
    })

    it('waits for a newer form that the CRM received before the older one', async () => {
      const crm = { submitLead: async () => LEAD, readiness: async () => ({ company_id: 1, intake_id: 1, submission_purpose: 'registration' as const }) }
      const submitted = (email: string) => createRequest(pool, emailKey(KEYS, email), { name: VISITOR.name, company: VISITOR.company, email, mobile: VISITOR.mobile, lang: 'ar', turnstile_token: 't' })
      const older = await submitted('older@visitor.example.test'), newer = await submitted('newer@visitor.example.test')
      await age(older.requestId, '23 hours')
      await age(newer.requestId, '22 hours')
      for (const job of [newer, older]) await submitIntake(pool, crm, SETTINGS.crmKey, job)
      expect(await lastReported()).toEqual({ id: older.requestId, state: 'pending' })
      const pass = async (interval: string) => {
        for (const { requestId } of [older, newer]) await age(requestId, interval)
        await sweep()
      }
      await pass('90 minutes')
      expect(await localReference(pool, older.requestId)).toEqual('pending')
      await pass('1 hour')
      expect(await lastReported()).toEqual({ id: older.requestId, state: 'ended' })
      expect(await localReference(pool, newer.requestId)).toEqual('pending')
    })

    it('ends also when another form of the lead was confirmed after it was made but reported nothing', async () => {
      await spendDemo()
      const unconfirmed = await pendingForm()
      await confirmInCooldown(await form(ONE_VISITOR))
      await age(unconfirmed.requestId, '25 hours')
      await sweep()
      expect(await lastReported()).toEqual({ id: unconfirmed.requestId, state: 'ended' })
      expect(await localReference(pool, unconfirmed.requestId)).toEqual('ended')
    })

    it.each(['provisioning', 'active', 'dropping'] as const)('says nothing over an older demo of the lead that is %s', async state => {
      const demo = await demoFrom(pool, await form())
      if (state !== 'provisioning') await runUntilIdle(pool, host)
      if (state === 'dropping') await endDemo(pool, demo.sessionId, 'operator')
      const unconfirmed = await pendingForm()
      await age(demo.requestId, '26 hours')
      await age(unconfirmed.requestId, '25 hours')
      host.before = () => { throw new DemoEffectFailure('runtime_busy', true) }
      await sweep()
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state })
      expect(await localReference(pool, unconfirmed.requestId)).toEqual('pending')
    })

    it('leaves a day-old form to the code that is confirming it', async () => {
      const request = await pendingForm()
      await storeCode(pool, request.email)
      const releaseAllocation = await holdAllocation(pool)
      const verifying = verifyCode(pool, request)
      await lockWaiters(pool, 1)
      // A day old for the sweep that starts now, and not yet for the verify that started before.
      await pool.query("UPDATE demo_requests SET created_at=now() - interval '24 hours'")
      host.before = () => { throw new DemoEffectFailure('runtime_busy', true) }
      const sweeping = sweep()
      await lockWaiters(pool, 2)
      await releaseAllocation()
      const [answer] = await Promise.all([verifying, sweeping])
      expect(answer.outcome).toBe('preparing')
      expect(await localReference(pool, request.requestId)).toEqual('pending')
    })

    it('lets a later demo of the lead report its own end', async () => {
      const unconfirmed = await pendingForm()
      await age(unconfirmed.requestId, '25 hours')
      await sweep()
      const demo = await demoFrom(pool, await form())
      await runUntilIdle(pool, host)
      expect(await lastReported()).toEqual({ id: demo.requestId, state: 'active' })
      await end(demo.sessionId)
      expect(await lastReported()).toEqual({ id: demo.requestId, state: 'ended' })
    })

    it('stays silent once the older form that outweighed it is deleted', async () => {
      const refused = await form(), unconfirmed = await pendingForm()
      await report(refused.requestId, 'refused')
      for (const { requestId } of [refused, unconfirmed]) await age(requestId, '29 days 12 hours')
      await pool.query("UPDATE demo_requests SET created_at=created_at - interval '13 hours' WHERE id=$1", [refused.requestId])
      await pool.query("UPDATE commercial_outbox SET status='done', processed_at=now() WHERE kind='demo.reference'")
      await sweep()
      expect((await pool.query('SELECT id FROM demo_requests')).rows).toEqual([{ id: unconfirmed.requestId }])
      await sweep()
      expect(await localReference(pool, unconfirmed.requestId)).toEqual('pending')
    })
  })

  it('drops nothing while the file cannot be published', async () => {
    const demo = await runningDemo()
    await endDemo(pool, demo.sessionId, 'operator')
    vi.mocked(fs.rename).mockRejectedValueOnce(Object.assign(new Error(`no space for ${demo.email}`), { code: 'ENOSPC' }))
    const engine = engineOf(pool, host)
    await expect(engine.tick()).rejects.toThrow(/^demo step pass failed: ENOSPC$/)
    expect(host.calls).toEqual(['clone'])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropping', registry_published: true })
    await engine.tick()
    expect(host.calls).toEqual(['clone', 'drop'])
    expect(await host.publishedHosts()).toEqual([])
  })

  describe('a failed clone', () => {
    beforeEach(() => { host.before = moment => { if (moment === 'clone') throw new DemoEffectFailure('demo_template_failed', true) } })

    it('is tried twice, then lets the visitor start again while the slot waits for the cleanup drop', async () => {
      const demo = await startDemo(pool)
      const engine = engineOf(pool, host)
      await engine.tick()
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'provisioning', failures: 1, last_error: 'demo_template_failed' })
      await engine.tick()
      expect(host.calls).toEqual(['clone'])
      await retryNow(pool)
      await engine.tick()
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'failed', end_reason: 'clone_failed', last_error: 'demo_template_failed', dropped_at: null })
      expect(await claimOf(pool, demo.sessionId)).toBe('revoked')
      expect(await localReference(pool, demo.requestId)).toEqual('failed')
      expect(await demoStatus(pool, KEYS, demo)).toEqual({ status: 'failed' })

      const request = await acceptedRequest(pool, demo.email)
      await storeCode(pool, demo.email)
      expect(await verifyCode(pool, request, { settings: { maxConcurrent: 1 } })).toEqual({ outcome: 'busy' })
      await engine.tick()
      expect(host.calls).toEqual(['clone', 'clone', 'drop'])
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'failed', dropped_at: expect.any(Date) })
      expect(await localReference(pool, demo.requestId)).toEqual('failed')
      await storeCode(pool, demo.email)
      expect(await verifyCode(pool, request, { settings: { maxConcurrent: 1 } })).toMatchObject({ outcome: 'preparing' })
    })

    it('is given up after thirty minutes', async () => {
      const demo = await startDemo(pool)
      await pool.query("UPDATE demo_sessions SET created_at=created_at - interval '31 minutes', next_attempt_at=now() + interval '1 hour'")
      await engineOf(pool, host).tick()
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'failed', end_reason: 'clone_timeout', dropped_at: expect.any(Date) })
      expect(await claimOf(pool, demo.sessionId)).toBe('revoked')
    })
  })

  it.each(['runtime_busy', 'authority_lost'])('does not count %s as a failure', async code => {
    const demo = await startDemo(pool)
    host.before = () => { throw new DemoEffectFailure(code, true) }
    for (let attempt = 0; attempt < 3; attempt++) { await engineOf(pool, host).tick(); await retryNow(pool) }
    expect(host.calls).toHaveLength(3)
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'provisioning', failures: 0, last_error: code })
  })

  it('keeps a demo whose drop fails unpublished and in its slot, backs off, and tells the operator from the fifth failure', async () => {
    const demo = await runningDemo()
    await endDemo(pool, demo.sessionId, 'operator')
    host.before = () => { throw new DemoEffectFailure('demo_command_failed', true) }
    const alerts: unknown[] = []
    const raiseAlert = async (...alert: unknown[]) => { alerts.push(alert) }
    const waits: number[] = []
    for (let attempt = 1; attempt <= 7; attempt++) {
      await retryNow(pool)
      await engineOf(pool, host, { raiseAlert }).tick()
      waits.push((await pool.query<{ wait: number }>('SELECT round(extract(epoch FROM next_attempt_at - now()))::int AS wait FROM demo_sessions')).rows[0]!.wait)
      expect(alerts).toHaveLength(Math.max(0, attempt - 4))
    }
    expect(waits).toEqual([30, 60, 120, 240, 480, 900, 900])
    expect(alerts[0]).toEqual(['drop_failing', demo.session.slug])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropping', registry_published: false, dropped_at: null, failures: 7 })
  })

  it('applies an extension once and reports the new end', async () => {
    const demo = await runningDemo()
    await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '5 hours', extended_count=1")
    await runUntilIdle(pool, host)
    const session = await sessionRow(pool, demo.sessionId)
    expect(host.calls).toEqual(['clone', 'extend'])
    expect(session.applied_expires_at).toEqual(session.expires_at)
    expect(new Date(host.databases.get(session.database_name)!.expiresAt)).toEqual(session.expires_at)
    expect(await localReference(pool, demo.requestId)).toEqual('active')
  })

  it('sees an extension that came before the sweep, and does not end that demo', async () => {
    const demo = await runningDemo()
    await ageSession(pool, demo.sessionId, '25 hours')
    const operator = await pool.connect()
    await operator.query('BEGIN')
    await operator.query("UPDATE demo_sessions SET expires_at=now() + interval '2 hours' WHERE id=$1", [demo.sessionId])
    const tick = engineOf(pool, host).tick()
    await lockWaiters(pool, 1)
    await operator.query('COMMIT')
    operator.release()
    await tick
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'active' })
  })

  describe('switched off', () => {
    const off = { settings: null } as const

    it('ends, unpublishes, extends and drops what exists, and starts nothing', async () => {
      const running = await runningDemo()
      const extended = await runningDemo()
      const waiting = await startDemo(pool)
      await storeCode(pool, extended.email)
      await verifyCode(pool, extended)
      await ageSession(pool, running.sessionId, '25 hours')
      await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '1 hour' WHERE id=$1", [extended.sessionId])
      host.calls.length = 0
      await runUntilIdle(pool, host, off)
      expect(host.calls).toEqual(['extend', 'drop', 'drop'])
      expect(await sessionRow(pool, running.sessionId)).toMatchObject({ state: 'dropped' })
      expect(await sessionRow(pool, waiting.sessionId)).toMatchObject({ state: 'failed', dropped_at: expect.any(Date) })
      expect((await handoffRows(pool, extended.sessionId)).map(row => row.state)).toEqual(['ready', 'failed'])
      expect(await host.publishedHosts()).toEqual([extended.session.host])
    })

    it('takes an ended demo out of the registry file the operator named', async () => {
      const registryPath = join(host.stateDir, 'demo-registry', 'named.json')
      const hosts = async () => (JSON.parse(await fs.readFile(registryPath, 'utf8')) as { targets: { host: string }[] }).targets.map(target => target.host)
      const demo = await startDemo(pool)
      await runUntilIdle(pool, host, { registryPath })
      expect(await hosts()).toEqual([(await sessionRow(pool, demo.sessionId)).host])
      await ageSession(pool, demo.sessionId, '25 hours')
      await runUntilIdle(pool, host, { ...off, registryPath })
      expect(await hosts()).toEqual([])
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped' })
      await expect(fs.readFile(host.registryPath)).rejects.toMatchObject({ code: 'ENOENT' })
    })

    it('leaves an installation that never ran a demo alone', async () => {
      await runUntilIdle(pool, { ...host, runtime: { ...host.runtime, stateDir: '/nonexistent/liwan-demo' } } as PretendHost, off)
      expect((await pool.query('SELECT revision::int AS revision FROM demo_registry_state')).rows).toEqual([{ revision: 0 }])
    })
  })

  it('keeps cleanup running without the quote key and starts no clone', async () => {
    await startDemo(pool)
    await engineOf(pool, host, { settings: { ...SETTINGS, crmQuoteKey: undefined } }).tick()
    expect(host.calls).toEqual([])
  })

  it('does nothing once the worker is stopping, and starts no second effect after the one that was stopped', async () => {
    await startDemo(pool); await startDemo(pool)
    const stopping = new AbortController()
    host.before = () => { stopping.abort(); throw new DemoEffectFailure('authority_lost', false) }
    const delivered: string[] = []
    const leadDelivery = { deliverDue: async () => { delivered.push('leads') }, lastQuotes: async () => {} }
    const engine = engineOf(pool, host, { signal: stopping.signal, leadDelivery })
    await engine.tick(); await engine.tick()
    expect(host.calls).toEqual(['clone'])
    expect(delivered).toEqual([])
    expect((await lease()).lease_holder).not.toBeNull()
  })

  it('still delivers to the CRM when a step of the engine fails', async () => {
    await writeFile(`${host.registryPath}.pending`, '{}')
    await fs.rm(host.registryPath, { force: true })
    vi.mocked(fs.rename).mockRejectedValueOnce(Object.assign(new Error('disk'), { code: 'EIO' }))
    const delivered: string[] = []
    const leadDelivery = { deliverDue: async () => { delivered.push('leads') }, lastQuotes: async () => {} }
    await expect(engineOf(pool, host, { leadDelivery }).tick()).rejects.toThrow('demo step pass failed: EIO')
    expect(delivered).toEqual(['leads'])
  })
})
