import * as fs from 'node:fs/promises'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { DemoEffectFailure } from '../scheduler.js'
import { demoStatus, redeem } from '../service.js'
import {
  acceptedRequest, claimOf, endDemo, engineOf, handoffRows, KEYS, lapseLease, MortalPool, openDemoDatabase, pretendHost, localReference, queuedReferences, resetDemo, retryNow, runUntilIdle,
  sessionRow, startDemo, storeCode, url, verifyCode, type Moment, type PretendHost, type StartedDemo,
} from './support-engine.js'

// The real file system with a hook before each of the two steps that make a publication visible.
type FileStep = 'rename' | 'unlink'
const files = vi.hoisted(() => ({ before: async (_step: string, _path: string): Promise<void> => {}, after: async (_step: string): Promise<void> => {} }))
vi.mock('node:fs/promises', async importOriginal => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  return {
    ...actual,
    rename: async (from: string, to: string) => { await files.before('rename', to); await actual.rename(from, to); await files.after('rename') },
    unlink: async (path: string) => { await files.before('unlink', path); await actual.unlink(path); await files.after('unlink') },
  }
})

const TIMEOUT_MS = 240_000

describe.skipIf(!url)('demo engine recovery', { timeout: 60_000 }, () => {
  let pool: Pool, host: PretendHost
  beforeAll(async () => { pool = await openDemoDatabase() })
  beforeEach(async () => { await fresh() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  async function fresh(): Promise<void> {
    files.before = async () => {}
    files.after = async () => {}
    await resetDemo(pool)
    host = await pretendHost()
  }
  async function reenter(demo: StartedDemo): Promise<StartedDemo> {
    const request = await acceptedRequest(pool, demo.email)
    await storeCode(pool, demo.email)
    const answer = await verifyCode(pool, request)
    if (answer.outcome !== 'preparing') throw new Error('expected a re-entry')
    return { ...request, sessionId: answer.sessionId, statusSecret: answer.statusSecret }
  }
  /** The link opens, and what it gives is the password the database has now. */
  async function expectWorkingLink(demo: StartedDemo): Promise<void> {
    const session = await sessionRow(pool, demo.sessionId)
    expect(session).toMatchObject({ state: 'active', registry_published: true, failures: 0 })
    expect(await host.publishedHosts()).toEqual([session.host])
    const status = await demoStatus(pool, KEYS, demo)
    if (status.status !== 'ready') throw new Error(`expected a ready link, got ${status.status}`)
    const credentials = await redeem(pool, KEYS, { token: status.enterUrl.split('#token=')[1]!, tenantId: session.tenant_id })
    expect(credentials!.password).toBe(host.databases.get(session.database_name)!.password)
  }

  type Scenario = { name: string; prepare(): Promise<StartedDemo>; expectDone(demo: StartedDemo): Promise<void> }
  const running = async () => { const demo = await startDemo(pool); await runUntilIdle(pool, host); return demo }
  const scenarios: Scenario[] = [
    { name: 'the start of a demo', prepare: () => startDemo(pool), expectDone: async demo => {
      await expectWorkingLink(demo)
      expect(await localReference(pool, demo.requestId)).toEqual('active')
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
    } },
    { name: 'the end of a demo', prepare: async () => { const demo = await running(); await endDemo(pool, demo.sessionId, 'operator'); return demo }, expectDone: async demo => {
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped', registry_published: false, dropped_at: expect.any(Date) })
      expect([host.databases.size, await host.publishedHosts()]).toEqual([0, []])
      expect(await localReference(pool, demo.requestId)).toEqual('ended')
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
      expect((await pool.query('SELECT 1 FROM demo_requests WHERE purged_at IS NULL')).rowCount).toBe(0)
    } },
    { name: 'an extension', prepare: async () => { const demo = await running(); await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '3 hours'"); return demo }, expectDone: async demo => {
      const session = await sessionRow(pool, demo.sessionId)
      expect(session.applied_expires_at).toEqual(session.expires_at)
      expect(new Date(host.databases.get(session.database_name)!.expiresAt)).toEqual(session.expires_at)
      expect(await localReference(pool, demo.requestId)).toEqual('active')
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
      await expectWorkingLink(demo)
    } },
    { name: 'a re-entry', prepare: async () => reenter(await running()), expectDone: expectWorkingLink },
  ]

  /** A worker that lives until `mortal` dies. What it throws on its way out is lost with it. */
  async function workUntilDeath(mortal: MortalPool): Promise<void> {
    const engine = engineOf(mortal.pool, host)
    for (let tick = 0; tick < 4 && !mortal.died; tick++) await engine.tick().catch(error => { if (!mortal.died) throw error })
    await mortal.pool.end()
  }
  /** The next worker may not touch anything while the lease of the dead one runs; afterwards it finishes the work. */
  async function recover(): Promise<void> {
    const held = (await pool.query('SELECT 1 FROM demo_registry_state WHERE lease_until > clock_timestamp()')).rowCount
    if (held) {
      const before = [...host.calls]
      const published = await host.publishedHosts()
      await engineOf(pool, host).tick()
      expect([host.calls, await host.publishedHosts()]).toEqual([before, published])
    }
    await lapseLease(pool)
    await runUntilIdle(pool, host)
  }
  /** A database is only ever dropped once its host is closed. */
  function watchDrops(): void {
    host.before = async (moment, database) => {
      if (moment === 'drop') expect((await host.publishedHosts()).join()).not.toContain(database.slice('liwan_demo_'.length))
    }
  }

  describe.each(scenarios)('$name', scenario => {
    it('ends the same way wherever the worker dies between two statements', async () => {
      let deaths = 0
      for (let statement = 1; ; statement++) {
        await fresh()
        const demo = await scenario.prepare()
        watchDrops()
        const mortal = new MortalPool(statement)
        await workUntilDeath(mortal)
        if (!mortal.died) break
        deaths++
        await recover()
        await scenario.expectDone(demo)
      }
      expect(deaths).toBeGreaterThan(20)
    }, TIMEOUT_MS)

    it.each(['before', 'after'] as const)('ends the same way when it dies %s the effect changed the host', async side => {
      const demo = await scenario.prepare()
      const mortal = new MortalPool()
      host[side] = () => { mortal.die(); throw new Error('the process is dead') }
      await workUntilDeath(mortal)
      expect(mortal.died).toBe(true)
      host.before = () => {}
      host.after = () => {}
      watchDrops()
      await recover()
      await scenario.expectDone(demo)
    })
  })

  describe.each(scenarios.filter(scenario => scenario.name !== 'an extension' && scenario.name !== 'a re-entry'))('$name, inside a publication', scenario => {
    it.each<FileStep>(['rename', 'unlink'])('ends the same way when it dies before the %s', async step => {
      const demo = await scenario.prepare()
      const mortal = new MortalPool()
      files.before = async called => { if (called === step) { mortal.die(); throw new Error('the process is dead') } }
      await workUntilDeath(mortal)
      expect(mortal.died).toBe(true)
      expect(await fs.readFile(`${host.registryPath}.pending`, 'utf8')).toContain('snapshotRevision')
      files.before = async () => {}
      watchDrops()
      await lapseLease(pool)
      await runUntilIdle(pool, host)
      await scenario.expectDone(demo)
      expect(await fs.readdir(`${host.stateDir}/demo-registry`)).toEqual(['registry.json'])
    })
  })

  it('writes nothing from a worker whose lease was taken over during its effect', async () => {
    const demo = await startDemo(pool)
    const other = randomUUID()
    host.after = async () => { await pool.query("UPDATE demo_registry_state SET lease_holder=$1, lease_until=clock_timestamp() + interval '1 minute'", [other]) }
    const before = await sessionRow(pool, demo.sessionId)
    const logged: string[] = []
    await engineOf(pool, host, { log: message => { logged.push(message) } }).tick()
    expect(await sessionRow(pool, demo.sessionId)).toEqual(before)
    expect(await handoffRows(pool, demo.sessionId)).toMatchObject([{ state: 'pending', boxes: 0 }])
    expect((await pool.query('SELECT lease_holder FROM demo_registry_state')).rows).toEqual([{ lease_holder: other }])
    expect(logged).toEqual(['demo lease was lost; the result of this pass is discarded'])
  })

  it('writes nothing from a worker whose lease lapsed during its effect', async () => {
    const demo = await startDemo(pool)
    host.after = async () => { await lapseLease(pool) }
    await engineOf(pool, host).tick()
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'provisioning', failures: 0 })
  })

  describe('an operator command in the middle of the work', () => {
    const endings = [['demo-drop', 'operator', false], ['demo-drain', 'drained', true]] as const

    it.each(endings)('%s during the clone throws the credentials away and drops the database', async (_command, reason, revoke) => {
      const demo = await startDemo(pool)
      host.after = async moment => { if (moment === 'clone') await endDemo(pool, demo.sessionId, reason, revoke) }
      await engineOf(pool, host).tick()
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropping', end_reason: reason, database_verified_at: null })
      expect(await handoffRows(pool, demo.sessionId)).toMatchObject([{ state: 'expired', boxes: 0 }])
      watchDrops()
      await runUntilIdle(pool, host)
      expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped' })
      expect([host.databases.size, await host.publishedHosts()]).toEqual([0, []])
      expect(await localReference(pool, demo.requestId)).toEqual('ended')
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
      expect(await claimOf(pool, demo.sessionId)).toBe(revoke ? 'revoked' : 'open')
    })

    it.each(['before', 'after'] as const)('demo-drop %s the file is renamed opens no link and closes the host before the drop', async side => {
      const demo = await startDemo(pool)
      let ended = false
      files[side] = async (step: string) => {
        if (step !== 'rename' || ended) return
        ended = true
        await endDemo(pool, demo.sessionId, 'operator')
      }
      watchDrops()
      await engineOf(pool, host).tick()
      expect(ended).toBe(true)
      expect(await demoStatus(pool, KEYS, demo)).toEqual({ status: 'expired' })
      expect(await localReference(pool, demo.requestId)).toEqual(null)
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual<Moment[]>(['clone', 'drop'])
      expect(await localReference(pool, demo.requestId)).toEqual('ended')
      expect(await queuedReferences(pool, demo.requestId)).toEqual([])
      expect(await host.publishedHosts()).toEqual([])
    })

    it('demo-drop between the first publication of a pass and its effect waits for the next publication', async () => {
      const demo = await running()
      await host.resetRegistry()
      await pool.query('UPDATE demo_sessions SET registry_published=false')
      files.after = async step => { if (step === 'rename') { files.after = async () => {}; await endDemo(pool, demo.sessionId, 'operator') } }
      watchDrops()
      await engineOf(pool, host).tick()
      expect(host.calls).toEqual<Moment[]>(['clone'])
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual<Moment[]>(['clone', 'drop'])
    })

    it('a second extension during the first one is applied after it', async () => {
      const demo = await running()
      await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '1 hour'")
      let again = false
      host.after = async moment => {
        if (moment !== 'extend' || again) return
        again = true
        await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '2 hours'")
      }
      await runUntilIdle(pool, host)
      expect(host.calls).toEqual(['clone', 'extend', 'extend'])
      const session = await sessionRow(pool, demo.sessionId)
      expect(session.applied_expires_at).toEqual(session.expires_at)
      expect(new Date(host.databases.get(session.database_name)!.expiresAt)).toEqual(session.expires_at)
    })
  })

  it('clones again after a clone whose answer was lost, and fails when the leftover cannot be dropped twice', async () => {
    const demo = await startDemo(pool)
    const { database_name: database } = await sessionRow(pool, demo.sessionId)
    host.databases.set(database, { expiresAt: '', password: 'lost' })
    await runUntilIdle(pool, host)
    expect(host.calls).toEqual(['clone', 'drop', 'clone'])
    await expectWorkingLink(demo)

    await fresh()
    const stuck = await startDemo(pool)
    host.databases.set((await sessionRow(pool, stuck.sessionId)).database_name, { expiresAt: '', password: 'lost' })
    host.before = moment => { if (moment === 'drop') throw new DemoEffectFailure('demo_command_failed', true) }
    for (let attempt = 0; attempt < 2; attempt++) { await engineOf(pool, host).tick(); await retryNow(pool) }
    expect(await sessionRow(pool, stuck.sessionId)).toMatchObject({ state: 'failed', end_reason: 'clone_failed' })
  })
})
