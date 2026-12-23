import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { auditListQuerySchema, auditListSchema } from '@liwan/commercial-contracts'
import { runAdminCli } from '../../__tests__/helpers/admin-cli.js'
import { removeAuditEvents } from '../../__tests__/helpers/audit-events.js'
import { RUNTIME_ROLE, roleUrl } from '../../__tests__/helpers/control-roles.js'
import { listAudit } from '../../audit-feed.js'
import { migrate } from '../../db.js'
import { lockAllocation } from '../transitions.js'
import { lockWaiters } from './support-engine.js'
import { activeSession, receivedRequest, resetDemo, url } from './support-surface.js'

const who = ['--reason', 'the visitor asked for more time', '--operator', 'alice']

describe.skipIf(!url)('demo operator commands on scratch PostgreSQL', { timeout: 60_000 }, () => {
  const pool = new Pool({ connectionString: url })
  let runtimeUrl = ''
  beforeAll(async () => { await migrate(pool); runtimeUrl = await roleUrl(url!, RUNTIME_ROLE) })
  const clear = async () => { await resetDemo(pool); await removeAuditEvents(pool, "action LIKE 'demo.%'") }
  beforeEach(clear)
  afterAll(async () => { await clear(); await pool.end() })

  // The demo is not configured for this process: every command works with it switched off.
  const run = (...args: string[]) => runAdminCli(args, { databaseUrl: runtimeUrl, installationId: 'demo-cli-test' })
  const demo = async (email = 'sara@company.example.com') => {
    const request = await receivedRequest(pool, email)
    return { ...await activeSession(pool, request), requestId: request.id }
  }
  const session = async (id: string) => (await pool.query('SELECT state,end_reason,expires_at,extended_count FROM demo_sessions WHERE id=$1', [id])).rows[0]
  const audit = async () => (await pool.query("SELECT actor,action,subject,reason,metadata FROM audit_events WHERE action LIKE 'demo.%' ORDER BY created_at,subject")).rows
  const openClaims = async () => (await pool.query('SELECT count(*)::int AS n FROM demo_claims WHERE revoked_at IS NULL')).rows[0].n

  it('lists the demos that may still have a database, without visitor data', async () => {
    const one = await demo()
    const listed = await run('demo-list')
    expect(listed.code, listed.stderr).toBe(0)
    expect(listed.stdout).toBe(`${one.slug}\t${one.requestId}\tactive\t${(await session(one.id)).expires_at.toISOString()}\n`)
    expect(await audit()).toEqual([])
    expect((await run('demo-list', 'extra')).code).toBe(1)
  })

  it('extends an active demo and records the slug, the hours and the reason alone', async () => {
    const one = await demo()
    const before = (await session(one.id)).expires_at.getTime()
    const dry = await run('demo-extend', one.slug, '--hours', '2', ...who, '--dry-run')
    expect(dry.code, dry.stderr).toBe(0)
    expect((await session(one.id)).expires_at.getTime()).toBe(before)
    expect(await audit()).toEqual([])

    const done = await run('demo-extend', one.slug, '--hours', '2', ...who)
    expect(done.code, done.stderr).toBe(0)
    expect(done.stdout).toContain('the shared worker applies it')
    expect(await session(one.id)).toMatchObject({ extended_count: 1 })
    expect((await session(one.id)).expires_at.getTime() - before).toBe(2 * 3_600_000)
    expect(await audit()).toEqual([{ actor: 'cli:alice', action: 'demo.extended', subject: one.slug, reason: who[1], metadata: { hours: 2 } }])

    const feed = auditListSchema.parse(await listAudit(pool, auditListQuerySchema.parse({ action: 'demo' })))
    expect(feed.items[0]!.subject_ref).toEqual({ kind: 'demo', name: null, customer_id: null, tenant_id: null, invoice_id: null })
  })

  it('refuses to extend what is not active, and a mistyped command', async () => {
    const one = await demo()
    await pool.query("UPDATE demo_sessions SET expires_at = now() - interval '1 second', created_at = now() - interval '25 hours'")
    const late = await run('demo-extend', one.slug, '--hours', '1', ...who)
    expect(late.code).toBe(1)
    expect(late.stderr).toContain('demo is not active')
    for (const args of [['demo-extend', one.slug, '--hours', '25', ...who], ['demo-extend', one.slug, ...who], ['demo-extend', 'demo-x', '--hours', '1', ...who],
      ['demo-drop', one.slug, '--reason', 'no operator'], ['demo-drop', one.slug, '--clear-cooldown', '--clear-cooldown', ...who], ['demo-drop', 'demo-000000000000', ...who]])
      expect((await run(...args)).code, args.join(' ')).toBe(1)
    expect(await audit()).toEqual([])
  })

  it('drops a demo now and keeps its cooldown unless asked to clear it', async () => {
    const one = await demo()
    expect((await run('demo-drop', one.slug, ...who, '--dry-run')).code).toBe(0)
    expect(await session(one.id)).toMatchObject({ state: 'active' })

    const dropped = await run('demo-drop', one.slug, ...who)
    expect(dropped.code, dropped.stderr).toBe(0)
    expect(await session(one.id)).toMatchObject({ state: 'dropping', end_reason: 'operator' })
    expect(await openClaims()).toBe(1)

    const again = await run('demo-drop', one.slug, ...who)
    expect(again.stdout).toContain('already ended')
    expect(await audit()).toHaveLength(1)

    const cleared = await run('demo-drop', one.slug, '--clear-cooldown', ...who)
    expect(cleared.stdout).toContain('cooldown cleared')
    expect(await openClaims()).toBe(0)
    expect(await audit()).toEqual(Array(2).fill({ actor: 'cli:alice', action: 'demo.dropped', subject: one.slug, reason: who[1], metadata: {} }))
  })

  it('drains every live demo with its own audit row and clears the cooldowns', async () => {
    expect((await run('demo-drain', ...who)).stdout).toBe('0\n')
    const demos = [await demo(), await demo('other@company.example.com')]
    expect((await run('demo-drain', ...who, '--dry-run')).stdout).toBe('dry run: would drop 2\n')
    expect(await audit()).toEqual([])

    const drained = await run('demo-drain', ...who)
    expect(drained.stdout, drained.stderr).toBe('2\n')
    for (const one of demos) expect(await session(one.id)).toMatchObject({ state: 'dropping', end_reason: 'drained' })
    expect(await openClaims()).toBe(0)
    expect((await audit()).map(row => row.subject).sort()).toEqual(demos.map(one => one.slug).sort())
  })

  it('waits for a demo that is being made at the same moment and drains it too', async () => {
    const request = await receivedRequest(pool, 'sara@company.example.com')
    const verify = await pool.connect()
    try {
      await verify.query('BEGIN')
      await lockAllocation(verify)
      const made = await activeSession(verify, request)
      const draining = run('demo-drain', ...who)
      // The drain is a process of its own: it either waits for the lock or, without one, has already finished.
      await Promise.race([lockWaiters(pool, 1, 30_000), draining])
      await verify.query('COMMIT')
      const drained = await draining
      expect(drained.stdout, drained.stderr).toBe('1\n')
      expect(await session(made.id)).toMatchObject({ state: 'dropping', end_reason: 'drained' })
      expect(await openClaims()).toBe(0)
    } finally { verify.release() }
  })
})
