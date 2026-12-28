import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { url } from '../../__tests__/commercial-helpers.js'
import { migrate } from '../../db.js'
import { SourceError } from '../client.js'
import { syncDelayedIssues } from '../delayed-issues.js'
import { reportDelivery, reportUsage, restampDivergentDeliveries, sendDueWritebacks, waitForPendingDelivery } from '../writeback.js'
import { seedSubscription, stubClient } from './source-support.js'
import { seedTenant } from './support.js'

const suite = url ? describe : describe.skip
const USAGE = [{ product_code: 'USERS-EXTRA', used: 4, limit: 5 }]

suite('billing source write-back', () => {
  const pool = new Pool({ connectionString: url })
  const row = async (id: number, kind = 'delivery') => (await pool.query(`SELECT body, reported_at, acknowledged_at, attempts, last_error, next_attempt_at, next_attempt_at > clock_timestamp() AS waiting,
    to_char(reported_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"') AS sent_at,
    to_char(reported_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS exact_at FROM billing_source_writebacks WHERE subscription_id=$1 AND kind=$2`, [id, kind])).rows[0]
  const forceDue = (id: number, kind = 'delivery') => pool.query("UPDATE billing_source_writebacks SET next_attempt_at=clock_timestamp() - interval '1 second' WHERE subscription_id=$1 AND kind=$2", [id, kind])

  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await pool.query('TRUNCATE billing_source_issues, billing_source_writebacks, billing_source_activations, billing_source_subscriptions CASCADE') })
  afterAll(async () => { await pool.end() })

  it('queues a delivery state once: the same body changes nothing, another body is stamped again', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'awaiting_workspace' })
    const first = await row(41)
    expect(first).toMatchObject({ body: { state: 'pending', reason: 'awaiting_workspace' }, acknowledged_at: null, attempts: 0 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'awaiting_workspace' })
    expect((await row(41)).reported_at).toEqual(first.reported_at)
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'unmapped_product_code' })
    const changed = await row(41)
    expect(changed.body).toEqual({ state: 'pending', reason: 'unmapped_product_code' })
    // Compare at the microsecond: two stamps can share a millisecond.
    expect(changed.exact_at > first.exact_at).toBe(true)
  })

  it('never takes a delivered state back, and sends the workspace address with it', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://acme.example.com' })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'configuration_refused' })
    await reportDelivery(pool, { subscriptionId: '41', state: 'failed', reason: 'delivery_failed' })
    expect((await row(41)).body).toEqual({ state: 'delivered', workspace_url: 'https://acme.example.com' })
  })

  it('queues usage again only when its lines change or the last report is older than the interval', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportUsage(pool, { subscriptionId: '41', lines: USAGE })
    const first = await row(41, 'usage')
    await reportUsage(pool, { subscriptionId: '41', lines: USAGE })
    expect((await row(41, 'usage')).reported_at).toEqual(first.reported_at)
    await reportUsage(pool, { subscriptionId: '41', lines: USAGE }, 0)
    const aged = await row(41, 'usage')
    expect(aged.exact_at > first.exact_at).toBe(true)
    await reportUsage(pool, { subscriptionId: '41', lines: [{ product_code: 'USERS-EXTRA', used: 5, limit: 5 }] })
    expect((await row(41, 'usage')).body).toEqual({ lines: [{ product_code: 'USERS-EXTRA', used: 5, limit: 5 }] })
  })

  it('sends a due row with its reported_at to the millisecond and acknowledges exactly that stamp', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://acme.example.com' })
    await reportUsage(pool, { subscriptionId: '41', lines: USAGE })
    const client = stubClient()
    const delivery = await row(41)
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 2, failed: 0 })
    expect(client.putDelivery).toHaveBeenCalledWith('41', { state: 'delivered', workspace_url: 'https://acme.example.com' }, delivery.sent_at)
    expect(client.putUsage).toHaveBeenCalledWith('41', { lines: USAGE }, (await row(41, 'usage')).sent_at)
    const done = await row(41)
    expect(done.acknowledged_at).toEqual(done.reported_at)
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 0 })
  })

  it('stamps a delivery again when the instance holds a newer report, and closes a usage report that it holds a newer one for', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'awaiting_workspace' })
    await reportUsage(pool, { subscriptionId: '41', lines: USAGE })
    const before = await row(41)
    const client = stubClient()
    client.putDelivery.mockResolvedValue(false)
    client.putUsage.mockResolvedValue(false)
    await sendDueWritebacks(pool, { client })
    const delivery = await row(41)
    expect(delivery.exact_at > before.exact_at).toBe(true)
    expect(delivery).toMatchObject({ acknowledged_at: null, attempts: 1, last_error: null, waiting: true })
    const usage = await row(41, 'usage')
    expect(usage.acknowledged_at).toEqual(usage.reported_at)
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 0 })
    await forceDue(41)
    client.putDelivery.mockResolvedValue(true)
    await sendDueWritebacks(pool, { client })
    const sent = client.putDelivery.mock.calls.at(-1)!
    expect(sent[2]).toBe((await row(41)).sent_at)
    expect((await row(41)).acknowledged_at).not.toBeNull()
  })

  it('leaves a failing row due with a fixed class and a backoff of 1, 2, 4 minutes, without touching the others', async () => {
    await seedSubscription(pool, { id: 41 })
    await seedSubscription(pool, { id: 42 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'awaiting_workspace' })
    await reportDelivery(pool, { subscriptionId: '42', state: 'pending', reason: 'awaiting_workspace' })
    const client = stubClient()
    client.putDelivery.mockImplementation(async id => { if (id === '41') throw new SourceError('http_503'); return true })
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 1, failed: 1 })
    const failing = await row(41)
    expect(failing).toMatchObject({ attempts: 1, last_error: 'http_503', acknowledged_at: null, waiting: true })
    expect((await row(42)).acknowledged_at).not.toBeNull()
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 0 })
    const minutesAhead = async () => Number((await pool.query("SELECT extract(epoch FROM next_attempt_at - clock_timestamp())/60 AS m FROM billing_source_writebacks WHERE subscription_id=41")).rows[0].m)
    expect(await minutesAhead()).toBeGreaterThan(0.9)
    expect(await minutesAhead()).toBeLessThanOrEqual(1)
    await forceDue(41)
    await sendDueWritebacks(pool, { client })
    expect(await minutesAhead()).toBeGreaterThan(1.9)
    expect(await minutesAhead()).toBeLessThanOrEqual(2)
    expect((await row(41)).attempts).toBe(2)
  })

  it('stores a class for an error that is not a source error, never its message', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending' })
    const client = stubClient()
    client.putDelivery.mockRejectedValue(new Error('something with a token in it'))
    await sendDueWritebacks(pool, { client })
    expect((await row(41)).last_error).toBe('internal_error')
  })

  it('does not acknowledge a report that changed while it was in flight', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'pending', reason: 'awaiting_workspace' })
    const client = stubClient()
    client.putDelivery.mockImplementation(async () => {
      await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://acme.example.com' })
      return true
    })
    await sendDueWritebacks(pool, { client })
    const after = await row(41)
    expect(after.body.state).toBe('delivered')
    expect(after.acknowledged_at).toBeNull()
    await sendDueWritebacks(pool, { client })
    expect(client.putDelivery).toHaveBeenCalledTimes(2)
    expect((await row(41)).acknowledged_at).not.toBeNull()
  })

  it('sends for unbound subscriptions and tenants this source feeds, and for no other source', async () => {
    const fed = await seedTenant(pool, 'billing_source')
    const manual = await seedTenant(pool, 'manual')
    const billing = await seedTenant(pool, 'billing')
    await seedSubscription(pool, { id: 1 })
    await seedSubscription(pool, { id: 2, tenantId: fed })
    await seedSubscription(pool, { id: 3, tenantId: manual })
    await seedSubscription(pool, { id: 4, tenantId: billing })
    for (const id of [1, 2, 3, 4]) await reportDelivery(pool, { subscriptionId: String(id), state: 'pending' })
    const client = stubClient()
    await sendDueWritebacks(pool, { client })
    expect(client.putDelivery.mock.calls.map(call => call[0]).sort()).toEqual(['1', '2'])
    expect((await row(3)).acknowledged_at).toBeNull()
    expect((await row(4)).acknowledged_at).toBeNull()
  })

  it('stamps an acknowledged delivery again when a snapshot stored well after it says another state, and only then', async () => {
    await seedSubscription(pool, { id: 41, deliveryState: 'pending' })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://acme.example.com' })
    await sendDueWritebacks(pool, { client: stubClient() })
    expect(await restampDivergentDeliveries(pool)).toBe(0)
    await pool.query("UPDATE billing_source_subscriptions SET stored_at=clock_timestamp() + interval '1 minute'")
    expect(await restampDivergentDeliveries(pool)).toBe(0)
    await pool.query("UPDATE billing_source_subscriptions SET stored_at=clock_timestamp() + interval '6 minutes'")
    const acknowledged = await row(41)
    expect(await restampDivergentDeliveries(pool)).toBe(1)
    const stamped = await row(41)
    expect(stamped.reported_at.getTime()).toBeGreaterThan(acknowledged.reported_at.getTime())
    expect(stamped.acknowledged_at).not.toEqual(stamped.reported_at)
    expect(await restampDivergentDeliveries(pool)).toBe(0)
  })

  const refused = () => ({ applied: false as const, reason: 'delivery_deadline_reached' as const, sourceFingerprint: 'a'.repeat(64) })
  const deadlineIssues = async () => (await pool.query(`SELECT kind,subject,detail,opened_at,resolved_at FROM billing_source_issues
    WHERE kind='delivery_failed' AND subject LIKE 'subscription:41:delivery-deadline:%' ORDER BY subject`)).rows

  it.each(['pending', 'failed', 'delivered'] as const)('holds execution-required %s feedback for audited settlement without retrying or acknowledging', async state => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state, workspaceUrl: 'https://private.example.test' })
    const original = await row(41), client = stubClient()
    client.putDelivery.mockResolvedValue({ applied: false, reason: 'founding_execution_required', sourceFingerprint: 'a'.repeat(64) })
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 1 })
    const held = await row(41)
    expect(held).toMatchObject({ body: original.body, exact_at: original.exact_at, acknowledged_at: null,
      attempts: 1, last_error: 'founding_execution_required' })
    expect(await waitForPendingDelivery(pool, '41')).toBe(false)
    await forceDue(41)
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 0 })
    expect(client.putDelivery).toHaveBeenCalledTimes(1)
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://unproven.example.test' })
    expect((await row(41)).body).toEqual(original.body)
    const issues = (await pool.query("SELECT detail FROM billing_source_issues WHERE subject LIKE 'subscription:41:founding-execution:%'")).rows
    expect(issues).toHaveLength(1)
    expect(issues[0].detail).toMatchObject({ code: 'founding_execution_required', reported_at: original.exact_at,
      source_sha256: 'a'.repeat(64), request_sha256: expect.stringMatching(/^[a-f0-9]{64}$/) })
    expect(JSON.stringify(issues)).not.toContain('private.example.test')
    await pool.query("UPDATE billing_source_writebacks SET acknowledged_at=reported_at WHERE subscription_id=41")
    await pool.query("UPDATE billing_source_subscriptions SET stored_at=clock_timestamp()+interval '1 day'")
    expect(await restampDivergentDeliveries(pool)).toBe(0)
  })

  it('holds a terminal refusal without acknowledging or restamping it, with one durable non-sensitive issue', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://private.example.com' })
    const before = await row(41)
    const client = stubClient()
    client.putDelivery.mockResolvedValue(refused())
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 1 })
    const held = await row(41)
    expect(held).toMatchObject({ body: before.body, exact_at: before.exact_at, acknowledged_at: null, last_error: 'delivery_deadline_reached', attempts: 1 })
    expect((await pool.query("SELECT next_attempt_at='infinity'::timestamptz AS held FROM billing_source_writebacks WHERE subscription_id=41 AND kind='delivery'")).rows[0].held).toBe(true)
    const issues = await deadlineIssues()
    expect(issues).toHaveLength(1)
    expect(issues[0]).toMatchObject({ kind: 'delivery_failed', resolved_at: null, detail: {
      code: 'delivery_deadline_reached', source_sha256: 'a'.repeat(64), reported_at: before.exact_at, request_sha256: expect.stringMatching(/^[a-f0-9]{64}$/),
    } })
    expect(JSON.stringify(issues)).not.toContain('private.example.com')
    await forceDue(41)
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 0 })
    expect(client.putDelivery).toHaveBeenCalledTimes(1)
    expect((await row(41)).exact_at).toBe(before.exact_at)
    expect(await deadlineIssues()).toEqual(issues)
  })

  it('keeps the newest packet and binds a late refusal to the original request instead of overwriting it', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://original.example.com' })
    const original = await row(41)
    const client = stubClient()
    client.putDelivery.mockImplementation(async () => {
      await reportDelivery(pool, { subscriptionId: '41', state: 'delivered', workspaceUrl: 'https://newest.example.com' })
      return refused()
    })
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 0, failed: 1 })
    const newest = await row(41)
    expect(newest.body).toEqual({ state: 'delivered', workspace_url: 'https://newest.example.com' })
    expect(newest.exact_at > original.exact_at).toBe(true)
    expect(newest).toMatchObject({ acknowledged_at: null, last_error: 'delivery_deadline_reached' })
    expect((await deadlineIssues())[0].detail.reported_at).toBe(original.exact_at)
    for (const state of ['pending', 'failed', 'delivered'] as const) await reportDelivery(pool, {
      subscriptionId: '41', state, workspaceUrl: 'https://later.example.com',
    })
    expect(await row(41)).toEqual(newest)
    await pool.query("UPDATE billing_source_subscriptions SET stored_at=clock_timestamp()+interval '1 day'")
    expect(await restampDivergentDeliveries(pool)).toBe(0)
    await syncDelayedIssues(pool, { alertAfterMs: 0, now: new Date() })
    expect((await deadlineIssues())[0].resolved_at).toBeNull()
    expect((await deadlineIssues())[0].detail.reported_at).toBe(original.exact_at)
  })

  it('blocks a competing resend and failure after the first sender records a terminal hold', async () => {
    await seedSubscription(pool, { id: 41 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered' })
    let started!: () => void, release!: () => void
    const entered = new Promise<void>(resolve => { started = resolve })
    const waiting = new Promise<void>(resolve => { release = resolve })
    const first = stubClient(), second = stubClient()
    first.putDelivery.mockImplementation(async () => { started(); await waiting; return refused() })
    second.putDelivery.mockRejectedValue(new SourceError('http_503'))
    const sending = sendDueWritebacks(pool, { client: first })
    await entered
    const competing = sendDueWritebacks(pool, { client: second })
    release()
    expect(await sending).toEqual({ acknowledged: 0, failed: 1 })
    expect(await competing).toEqual({ acknowledged: 0, failed: 0 })
    expect(second.putDelivery).not.toHaveBeenCalled()
    expect(await row(41)).toMatchObject({ last_error: 'delivery_deadline_reached', acknowledged_at: null, attempts: 1 })
    expect(await deadlineIssues()).toHaveLength(1)
  })

  it('keeps ordinary usage and other subscriptions flowing while delivery settlement is held', async () => {
    await seedSubscription(pool, { id: 41 })
    await seedSubscription(pool, { id: 42 })
    await reportDelivery(pool, { subscriptionId: '41', state: 'delivered' })
    const client = stubClient()
    client.putDelivery.mockImplementation(async id => id === '41' ? refused() : true)
    await sendDueWritebacks(pool, { client })
    await reportUsage(pool, { subscriptionId: '41', lines: USAGE })
    await reportDelivery(pool, { subscriptionId: '42', state: 'pending' })
    client.putUsage.mockResolvedValue(false)
    expect(await sendDueWritebacks(pool, { client })).toEqual({ acknowledged: 2, failed: 0 })
    expect((await row(41, 'usage')).acknowledged_at).not.toBeNull()
    expect((await row(42)).acknowledged_at).not.toBeNull()
    expect((await row(41)).last_error).toBe('delivery_deadline_reached')
  })
})
