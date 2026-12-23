import { writeFile } from 'node:fs/promises'
import * as fs from 'node:fs/promises'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { DemoEffectFailure } from '../scheduler.js'
import { demoStatus } from '../service.js'
import {
  acceptedRequest, ageSession, claimOf, endDemo, engineOf, handoffRows, KEYS, lockWaiters, openDemoDatabase, pretendHost, queuedReferences, resetDemo, retryNow, runUntilIdle, sessionRow,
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

  async function runningDemo() {
    const demo = await startDemo(pool)
    await runUntilIdle(pool, host)
    return { ...demo, session: await sessionRow(pool, demo.sessionId) }
  }
  const lease = async () => (await pool.query('SELECT lease_holder, lease_until FROM demo_registry_state')).rows[0]

  it('clones, publishes, and only then opens the link and tells the lead', async () => {
    const demo = await startDemo(pool)
    const engine = engineOf(pool, host)
    host.after = async () => {
      expect(await host.publishedHosts()).toEqual([])
      expect(await demoStatus(pool, KEYS, demo)).toEqual({ status: 'preparing' })
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
    }
    await engine.tick()
    const session = await sessionRow(pool, demo.sessionId)
    expect(session).toMatchObject({ state: 'active', registry_published: true, failures: 0 })
    expect(session.applied_expires_at).toEqual(session.expires_at)
    expect(host.cloned).toEqual([{ database: session.database_name, host: session.host, expiresAt: session.expires_at.toISOString().replace('.000Z', '.000000Z'), login: demo.email, adminName: VISITOR.name, companyName: VISITOR.company }])
    expect(await host.publishedHosts()).toEqual([session.host])
    expect(await demoStatus(pool, KEYS, demo)).toMatchObject({ status: 'ready' })
    expect(await queuedReferences(pool, demo.requestId)).toEqual(['active'])
    expect(await lease()).toEqual({ lease_holder: null, lease_until: null })
    await engine.tick()
    expect(host.calls).toEqual(['clone'])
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
    expect(await queuedReferences(pool, demo.requestId)).toEqual(['active', 'ended'])
    expect(await sessionRow(pool, sibling.sessionId)).toMatchObject({ state: 'active', registry_published: true })
  })

  it('leaves the lead to a newer demo of it when the older one is dropped late', async () => {
    const older = await runningDemo()
    await endDemo(pool, older.sessionId, 'operator', true)
    const { lead_id } = (await pool.query<{ lead_id: number }>('SELECT lead_id FROM demo_requests WHERE id=$1', [older.requestId])).rows[0]!
    const newer = await acceptedRequest(pool, older.email, lead_id)
    await storeCode(pool, newer.email)
    expect(await verifyCode(pool, newer)).toMatchObject({ outcome: 'preparing' })
    await runUntilIdle(pool, host)
    expect(host.calls).toEqual(['clone', 'clone', 'drop'])
    expect(await sessionRow(pool, older.sessionId)).toMatchObject({ state: 'dropped' })
    expect(await queuedReferences(pool, older.requestId)).toEqual(['active'])
    expect((await pool.query('SELECT id, reference_state FROM demo_requests ORDER BY reference_at DESC LIMIT 1')).rows).toEqual([{ id: newer.requestId, reference_state: 'active' }])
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
      expect(await queuedReferences(pool, demo.requestId)).toEqual(['failed'])
      expect(await demoStatus(pool, KEYS, demo)).toEqual({ status: 'failed' })

      const request = await acceptedRequest(pool, demo.email)
      await storeCode(pool, demo.email)
      expect(await verifyCode(pool, request, { settings: { maxConcurrent: 1 } })).toEqual({ outcome: 'busy' })
      await engine.tick()
      expect(host.calls).toEqual(['clone', 'clone', 'drop'])
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'failed', dropped_at: expect.any(Date) })
      expect(await queuedReferences(pool, demo.requestId)).toEqual(['failed'])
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
    expect(await queuedReferences(pool, demo.requestId)).toEqual(['active', 'active'])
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

  it('refuses to start without the quote key', () => {
    expect(() => engineOf(pool, host, { settings: { ...SETTINGS, crmQuoteKey: undefined } })).toThrow('LIWAN_DEMO_CRM_QUOTE_KEY')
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
