import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool, type PoolClient } from 'pg'
import { runAudited } from '../admin-cli/audit.js'
import { migrate, transaction } from '../db.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
const suite = url ? describe : describe.skip
suite('the audited transaction of the break-glass CLI (requires CONTROL_TEST_DATABASE_URL)', () => {
  // One connection, so the client a test sees is the client the wrapper must hand back as it found it.
  const pool = new Pool({ connectionString: url, max: 1 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  const who = { operator: 'cli:alice', reason: 'checked on the host', dryRun: false }
  const audit = () => ({ action: 'tenant.billing_source_adopted', subject: randomUUID() })
  const rows = async (subject: string) => (await pool.query('SELECT actor,action,reason FROM audit_events WHERE subject=$1', [subject])).rows
  const note = (client: PoolClient, text: string) => client.query("SELECT set_config('liwan.test_note',$1,false)", [text])

  it('writes the audit row in the same transaction and commits once', async () => {
    const a = audit()
    expect(await runAudited(pool, who, a, handle => transaction(handle, async client => { await note(client, 'x'); return 'done' }))).toBe('done')
    expect(await rows(a.subject)).toEqual([{ actor: 'cli:alice', action: a.action, reason: 'checked on the host' }])
  })

  it('keeps nothing on a dry run, on a result that is no change, and on a failure', async () => {
    const dry = audit(), unchanged = audit(), failed = audit()
    await runAudited(pool, { ...who, dryRun: true }, dry, handle => transaction(handle, async () => 'done'))
    expect(await runAudited(pool, who, unchanged, handle => transaction(handle, async () => ({ already: true })), result => !('already' in result))).toEqual({ already: true })
    await expect(runAudited(pool, who, failed, handle => transaction(handle, async () => { throw new Error('the write was refused') }))).rejects.toThrow('the write was refused')
    for (const a of [dry, unchanged, failed]) expect(await rows(a.subject)).toEqual([])
  })

  it('hands the connection back as it found it, whether the command committed, rolled back or failed', async () => {
    const probe = await pool.connect()
    const query = probe.query
    probe.release()
    for (const run of [
      () => runAudited(pool, who, audit(), handle => transaction(handle, async client => { expect(client).toBe(probe); return 1 })),
      () => runAudited(pool, { ...who, dryRun: true }, audit(), handle => transaction(handle, async () => 1)),
      () => runAudited(pool, who, audit(), handle => transaction(handle, async () => { throw new Error('refused') })).catch(() => 0),
    ]) {
      await run()
      expect(probe.query).toBe(query)
    }
    // The one connection went back to the pool each time: it is the same client, and it is free.
    const idle = await pool.connect()
    expect(idle).toBe(probe)
    idle.release()
  })

  it('offers exactly one transaction and one COMMIT', async () => {
    const twice = audit(), commits = audit(), none = audit()
    await expect(runAudited(pool, who, twice, async handle => {
      await transaction(handle, async () => 1)
      await transaction(handle, async () => 2)
    })).rejects.toThrow('an audited command opens exactly one transaction')
    await expect(runAudited(pool, who, commits, async handle => {
      const client = await handle.connect()
      await client.query('BEGIN')
      await client.query('COMMIT')
      await client.query('COMMIT')
    })).rejects.toThrow('an audited command commits exactly once')
    await expect(runAudited(pool, who, none, async () => 1)).rejects.toThrow('the audited command opened no transaction')
    for (const a of [twice, commits, none]) expect(await rows(a.subject)).toEqual([])
    // The single connection was released each time: another checkout does not wait.
    const idle = await pool.connect()
    idle.release()
  })
})
