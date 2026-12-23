import { chmod, mkdir, rename, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { DemoEffectFailure } from '../scheduler.js'
import {
  claimOf, engineOf, handoffRows, openDemoDatabase, pretendHost, queuedReferences, resetDemo, retryNow, runUntilIdle, sessionRow, startDemo, url, type PretendHost,
} from './support-engine.js'

describe.skipIf(!url)('a running demo whose database may be gone', { timeout: 60_000 }, () => {
  let pool: Pool, host: PretendHost
  beforeAll(async () => { pool = await openDemoDatabase() })
  beforeEach(async () => { await resetDemo(pool); host = await pretendHost() })
  afterAll(async () => { await resetDemo(pool); await pool.end() })

  async function runningDemo() {
    const demo = await startDemo(pool)
    await runUntilIdle(pool, host)
    return { ...demo, session: await sessionRow(pool, demo.sessionId) }
  }
  /** Records the file at the start and at the end of every effect from now on. */
  function watchFile(): string[][] {
    const seen: string[][] = []
    host.before = async () => { seen.push(await host.publishedHosts()) }
    host.after = host.before
    return seen
  }

  it.each([
    ['the release drain reset the file and dropped it', async (database: string) => { await host.loseDatabase(database); await host.resetRegistry() }],
    ['only the database and its classification went', (database: string) => host.loseDatabase(database)],
    ['only the file was reset and the classification stayed', async (database: string) => { host.databases.delete(database); await host.resetRegistry() }],
  ])('is ended and its host never comes back when %s', async (_name, lose) => {
    const demo = await runningDemo()
    const sibling = await runningDemo()
    await lose(demo.session.database_name)
    const seen = watchFile()
    await runUntilIdle(pool, host)
    expect(seen.length).toBeGreaterThan(0)
    expect(seen.flat()).not.toContain(demo.session.host)
    expect(await host.publishedHosts()).toEqual([sibling.session.host])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped', end_reason: 'database_missing' })
    expect(await claimOf(pool, demo.sessionId)).toBe('revoked')
    expect(await handoffRows(pool, demo.sessionId)).toMatchObject([{ state: 'expired', boxes: 0 }])
    expect(await queuedReferences(pool, demo.requestId)).toEqual(['active', 'ended'])
  })

  it('is not published for the first time either when the worker died before it could be', async () => {
    const demo = await runningDemo()
    await host.resetRegistry()
    await pool.query('UPDATE demo_sessions SET registry_published=false')
    await host.loseDatabase(demo.session.database_name)
    const seen = watchFile()
    await runUntilIdle(pool, host)
    expect(seen.flat()).toEqual([])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped', end_reason: 'database_missing' })
  })

  it('is published again once a probe has seen the database, with nothing changed for the visitor', async () => {
    const demo = await runningDemo()
    await host.resetRegistry()
    host.calls.length = 0
    const seen = watchFile()
    await runUntilIdle(pool, host)
    expect(host.calls).toEqual(['extend'])
    expect(seen).toEqual([[], []])
    expect(await host.publishedHosts()).toEqual([demo.session.host])
    const session = await sessionRow(pool, demo.sessionId)
    expect(session).toMatchObject({ state: 'active', registry_published: true })
    expect(session.expires_at).toEqual(demo.session.expires_at)
    expect(await handoffRows(pool, demo.sessionId)).toMatchObject([{ state: 'ready', boxes: 2 }])
    expect(await queuedReferences(pool, demo.requestId)).toEqual(['active'])
  })

  it('stays unpublished while the probe cannot answer', async () => {
    const demo = await runningDemo()
    await host.resetRegistry()
    host.before = () => { throw new DemoEffectFailure('demo_command_failed', true) }
    for (let attempt = 0; attempt < 3; attempt++) { await engineOf(pool, host).tick(); await retryNow(pool) }
    expect(await host.publishedHosts()).toEqual([])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'active', registry_published: false, failures: 3 })
    host.before = () => {}
    await runUntilIdle(pool, host)
    expect(await host.publishedHosts()).toEqual([demo.session.host])
  })

  it('is found by a normal extension or rotation too', async () => {
    const demo = await runningDemo()
    host.databases.delete(demo.session.database_name)
    await pool.query("UPDATE demo_sessions SET expires_at=expires_at + interval '1 hour'")
    await runUntilIdle(pool, host)
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'dropped', end_reason: 'database_missing' })
  })

  it('leaves a demo that is still being cloned to its clone', async () => {
    const demo = await startDemo(pool)
    host.before = () => { throw new DemoEffectFailure('runtime_busy', true) }
    await host.resetRegistry()
    await engineOf(pool, host).tick()
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'provisioning', end_reason: null })
  })

  it('takes a classification directory this account may not read as no sign', async () => {
    const demo = await runningDemo()
    const directory = join(host.stateDir, 'classifications')
    await chmod(directory, 0o000)
    host.calls.length = 0
    try { await engineOf(pool, host).tick() } finally { await chmod(directory, 0o755) }
    expect(host.calls).toEqual([])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'active', registry_published: true })
  })

  it('publishes nothing before it could look for missing databases once', async () => {
    const demo = await runningDemo()
    await rename(join(host.stateDir, 'classifications'), join(host.stateDir, 'moved'))
    await writeFile(join(host.stateDir, 'classifications'), 'a file where the directory should be')
    await host.resetRegistry()
    await pool.query('UPDATE demo_sessions SET registry_published=false')
    await expect(engineOf(pool, host).tick()).rejects.toThrow('demo step check failed: ENOTDIR')
    expect(await host.publishedHosts()).toEqual([])
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'active', registry_published: false })
  })

  it('asks once, not on every check, when only the classification stays away', async () => {
    const demo = await runningDemo()
    await rename(join(host.stateDir, 'classifications'), join(host.stateDir, 'moved'))
    await mkdir(join(host.stateDir, 'classifications'))
    host.calls.length = 0
    const clock = performance.now.bind(performance)
    let ahead = 0
    const original = performance.now
    performance.now = () => clock() + ahead
    try {
      const engine = engineOf(pool, host)
      await engine.tick(); await engine.tick()
      expect(host.calls).toEqual(['extend'])
      ahead += 61_000
      await engine.tick(); await engine.tick()
      expect(host.calls).toEqual(['extend'])
      ahead += 60 * 60_000
      await engine.tick(); await engine.tick()
      expect(host.calls).toEqual(['extend', 'extend'])
    } finally { performance.now = original }
    expect(await sessionRow(pool, demo.sessionId)).toMatchObject({ state: 'active', registry_published: true })
  })
})
