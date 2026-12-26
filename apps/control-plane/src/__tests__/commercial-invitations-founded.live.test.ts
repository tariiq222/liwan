import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { InvitationError, INVITATION_MAX_ATTEMPTS, onFoundedWorkspaceDelivered } from '../commercial/invitations.js'
import type { MailAdapter, MailMessage } from '../commercial/mail-adapter.js'
import { enqueueOutbox } from '../commercial/outbox.js'
import { createCommercialScheduler } from '../commercial/scheduler.js'
import { migrate } from '../db.js'
import { seedTenant } from '../billing-source/__tests__/support.js'
import { url } from './commercial-helpers.js'
import { byHandSubscription, deliverFirstRelease, foundedWorkspace } from './helpers/founded-workspace.js'

const suite = url ? describe : describe.skip
suite('the first invitation of a founded workspace', () => {
  // A database of its own: a whole scheduler tick runs here, and it must not act on what other suites left behind.
  const dbName = `liwan_control_scratch_foundinvite${randomUUID().slice(0, 8)}`
  const withDb = (name: string) => { const u = new URL(url!); u.pathname = `/${name}`; return u.toString() }
  let pool: Pool
  let created = false
  const sent: MailMessage[] = []
  const mail: MailAdapter = { async send(message) { sent.push(message); return { accepted: true, provider_message_id: `p-${message.message_id}` } } }
  const scheduler = (over: Partial<Parameters<typeof createCommercialScheduler>[0]> = {}) => createCommercialScheduler({ pool, config: { key: 'k'.repeat(40) } as never, mailAdapter: mail,
    env: { LIWAN_TENANCY_MODE: 'shared', LIWAN_PAYMENT_RETURN_ORIGINS: 'https://*.founded.test' }, log: () => {}, ...over })

  beforeAll(async () => {
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`CREATE DATABASE ${dbName}`); created = true } finally { await admin.end() }
    pool = new Pool({ connectionString: withDb(dbName), max: 4 })
    await migrate(pool)
    vi.spyOn(console, 'debug').mockImplementation(() => {})
  })
  afterAll(async () => {
    vi.restoreAllMocks()
    await pool?.end()
    if (!created) return
    const admin = new Pool({ connectionString: withDb('postgres') })
    try { await admin.query(`DROP DATABASE ${dbName}`) } finally { await admin.end() }
  })
  beforeEach(async () => { sent.length = 0; await pool.query('TRUNCATE admin_invitations, commercial_outbox') })

  /** The row the first delivery queues for a founded workspace. */
  const queueIssue = (tenant: string) => enqueueOutbox(pool, { kind: 'invitation.issue', aggregate_id: tenant, dedupe_key: 'first-activation', payload: { tenant_id: tenant } })
  const makeDue = () => pool.query("UPDATE commercial_outbox SET next_attempt_at=now() WHERE status='pending'")
  const invitations = async (tenant: string) => (await pool.query('SELECT id,customer_id,admin_login,delivery_status FROM admin_invitations WHERE tenant_id=$1', [tenant])).rows
  const issueRow = async () => (await pool.query("SELECT status,attempts,payload->>'error' AS error FROM commercial_outbox WHERE kind='invitation.issue'")).rows[0]

  it('is one mail to the frozen administrator, however often the scheduler runs, and leaves a row kept by hand alone', async () => {
    const byHand = await byHandSubscription(pool), before = await byHand.row()
    const f = await foundedWorkspace(pool, 'Founded', { delivered: true })
    // The workspace was built with the onboarding's address: neither the snapshot, which names a newer one, nor the customer's record decides.
    await pool.query("UPDATE customers SET admin_login='record@example.test' WHERE id=$1", [f.customer])
    expect(await queueIssue(f.tenant)).toBe(true)
    expect(await queueIssue(f.tenant)).toBe(false)
    await scheduler().tick(); await makeDue(); await scheduler().tick()
    expect(await invitations(f.tenant)).toEqual([{ id: expect.any(String), customer_id: f.customer, admin_login: f.login, delivery_status: 'sent' }])
    expect(sent.map(message => message.to)).toEqual([f.login])
    expect(sent[0]!.text).toContain(`https://${f.host}/invite/accept`)
    expect(await issueRow()).toMatchObject({ status: 'done' })
    expect(await byHand.row()).toEqual(before)
  })

  it('is one mail when the worker dies between issuing the invitation and closing its row', async () => {
    const f = await foundedWorkspace(pool, 'Interrupted', { delivered: true })
    await queueIssue(f.tenant)
    // The process ends on the statement that closes the row: the invitation is committed, and the row stays leased and open.
    const dead = new AbortController()
    const dying = new Proxy(pool, { get(target, property) {
      if (property === 'query') return (text: string, values?: unknown[]) => {
        if (dead.signal.aborted || (typeof text === 'string' && text.startsWith("UPDATE commercial_outbox SET status='done'"))) { dead.abort(); return Promise.reject(new Error('the process is gone')) }
        return target.query(text, values)
      }
      const value = Reflect.get(target, property)
      return typeof value === 'function' ? value.bind(target) : value
    } })
    await scheduler({ pool: dying, signal: dead.signal }).tick()
    expect(dead.signal.aborted).toBe(true)
    expect(await invitations(f.tenant)).toHaveLength(1)
    expect(await issueRow()).toEqual({ status: 'pending', attempts: 0, error: null })
    expect(sent).toEqual([])
    await makeDue(); await scheduler().tick(); await makeDue(); await scheduler().tick()
    expect(await invitations(f.tenant)).toHaveLength(1)
    expect(sent.map(message => message.to)).toEqual([f.login])
    expect(await issueRow()).toMatchObject({ status: 'done' })
  })

  it('waits for the first applied release, and gives up only after its retries', async () => {
    const f = await foundedWorkspace(pool, 'Undelivered')
    await queueIssue(f.tenant)
    await scheduler().tick()
    expect(await issueRow()).toEqual({ status: 'pending', attempts: 1, error: 'not_ready' })
    expect(await invitations(f.tenant)).toEqual([])
    for (let attempt = 2; attempt <= INVITATION_MAX_ATTEMPTS; attempt++) { await makeDue(); await scheduler().tick() }
    expect(await issueRow()).toMatchObject({ status: 'failed', error: 'not_ready' })
    await deliverFirstRelease(pool, f.tenant)
    await onFoundedWorkspaceDelivered(pool, f.tenant)
    expect(await invitations(f.tenant)).toHaveLength(1)
  })

  it('is refused for a workspace that is not active yet, has no address, or was adopted and not founded', async () => {
    const refused = (tenant: string) => expect(onFoundedWorkspaceDelivered(pool, tenant)).rejects.toEqual(new InvitationError('not_ready'))
    await refused((await foundedWorkspace(pool, 'Building', { delivered: true, stage: 'activating' })).tenant)
    const nameless = await foundedWorkspace(pool, 'No address', { delivered: true })
    await pool.query('UPDATE shared_onboardings SET admin_login=NULL WHERE control_tenant_id=$1', [nameless.tenant])
    await refused(nameless.tenant)
    const adopted = await seedTenant(pool)
    await pool.query("INSERT INTO customers(id,name,tenant_id,admin_login) VALUES($1,'Adopted',$2,'adopted@example.test')", [randomUUID(), adopted])
    await deliverFirstRelease(pool, adopted)
    await refused(adopted)
    expect((await pool.query('SELECT 1 FROM admin_invitations')).rowCount).toBe(0)
  })

  it('answers with the invitation the workspace has, also after its administrator accepted it and moved to another address', async () => {
    const f = await foundedWorkspace(pool, 'Moved', { delivered: true })
    const [first, second] = await Promise.all([onFoundedWorkspaceDelivered(pool, f.tenant), onFoundedWorkspaceDelivered(pool, f.tenant)])
    expect(second).toBe(first)
    await pool.query('UPDATE admin_invitations SET consumed_at=now() WHERE id=$1', [first])
    for (const table of ['customers', 'shared_onboardings']) await pool.query(`UPDATE ${table} SET admin_login='moved@example.test' WHERE ${table === 'customers' ? 'tenant_id' : 'control_tenant_id'}=$1`, [f.tenant])
    expect(await onFoundedWorkspaceDelivered(pool, f.tenant)).toBe(first)
    expect(await invitations(f.tenant)).toHaveLength(1)
  })
})
