import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { createRelease } from '../../commercial/catalog-releases.js'
import { billingSourceFounding } from '../../admin-cli/billing-source-founding.js'
import { expireSharedLeases, runSharedJob } from '../../shared/job-worker.js'
import { dispatchSharedOnce } from '../../shared/job-dispatcher.js'
import { processJobRecoveries } from '../../shared/job-recovery.js'
import { processFoundingRetryRequests, requestFoundingRetry, stopFoundingRetry } from '../founding-retry.js'
import { foundingRetryFixture } from './founding-retry-support.js'
import { NO_PRODUCTS } from './support.js'
import { evaluateSubscription } from '../evaluate.js'
import { reportDelivery, sendDueWritebacks } from '../writeback.js'
import { transaction } from '../../db.js'
import { MAPPING } from './support.js'
import { applySnapshot } from '../snapshot-store.js'
import { stubClient } from './source-support.js'
import { SourceError } from '../client.js'

const suite = url ? describe : describe.skip
suite('the operator retries the same interrupted founding before any effect started', () => {
  let pool: Pool, fixture: Awaited<ReturnType<typeof foundingRetryFixture>>, database: string
  const reason = 'Operator checked the interrupted founding'
  const run = async (f: Awaited<ReturnType<typeof fixture.create>>, dryRun = false) => {
    const requested = await requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun })
    if (dryRun) return requested
    await processFoundingRetryRequests(pool, f.config, f.adapter)
    const marker = (await pool.query('SELECT state,error FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0]
    if (marker.state === 'refused') throw new Error(marker.error)
    return { state: marker.state === 'approved' ? 'queued' : marker.state, job_id: f.jobId, replay: requested.replay }
  }
  const row = async (id: string) => (await pool.query('SELECT * FROM shared_jobs WHERE id=$1', [id])).rows[0]

  const retryState = async (f: Awaited<ReturnType<typeof fixture.create>>) => (await pool.query(`SELECT
    (SELECT to_jsonb(j) FROM shared_jobs j WHERE id=$1) AS job,
    (SELECT to_jsonb(o) FROM shared_onboardings o WHERE job_id=$1) AS onboarding,
    (SELECT to_jsonb(e) FROM billing_source_founding_executions e WHERE job_id=$1) AS execution,
    (SELECT to_jsonb(t) FROM tenants t WHERE id=$2) AS tenant,
    (SELECT to_jsonb(r) FROM billing_source_founding_retries r WHERE job_id=$1) AS retry,
    (SELECT jsonb_agg(to_jsonb(a) ORDER BY a.id) FROM audit_events a WHERE subject IN ($1::text,$2::text,$3::text)) AS audits`, [f.jobId, f.tenantId, f.id])).rows[0]

  it.each([true, false])('refuses retry without interrupting a healthy verifying execution (dryRun=%s)', async dryRun => {
    const f = await fixture.create(null, { original: true })
    let reached!: () => void, release!: () => void
    const waiting = new Promise<void>(resolve => { reached = resolve }), held = new Promise<void>(resolve => { release = resolve })
    const apply = f.adapter.applyFenced
    f.adapter.applyFenced = async input => {
      await pool.query("UPDATE shared_onboardings SET stage='verifying' WHERE job_id=$1", [f.jobId])
      reached(); await held; return apply(input)
    }
    const running = runSharedJob(pool, f.jobId, f.adapter)
    await waiting
    try {
      const before = await retryState(f)
      expect(before.execution.state).toBe('consumed')
      await expect(requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun })).rejects.toThrow('founding_execution_attempt_exists')
      expect(await retryState(f)).toEqual(before)
    } finally { release(); await running.catch(() => {}) }
    expect(await running).toMatchObject({ state: 'verified' })
  })

  it('refuses a stale pending retry marker without closing its healthy original execution', async () => {
    const f = await fixture.create(null, { original: true })
    let reached!: () => void, release!: () => void
    const waiting = new Promise<void>(resolve => { reached = resolve }), held = new Promise<void>(resolve => { release = resolve })
    const apply = f.adapter.applyFenced
    f.adapter.applyFenced = async input => { reached(); await held; return apply(input) }
    const running = runSharedJob(pool, f.jobId, f.adapter)
    await waiting
    try {
      await pool.query(`INSERT INTO billing_source_founding_retries(job_id,request_id,subscription_id,source_revision,queued_fence,issuer,actor_uid,operator,reason)
        VALUES($1,$2,$3,3,0,$4,$5,'cli:alice',$6)`, [f.jobId, randomUUID(), f.id, f.actor.issuer, f.actor.actorUid, reason])
      const before = await retryState(f)
      await processFoundingRetryRequests(pool, f.config, f.adapter)
      const after = await retryState(f)
      expect([after.job, after.onboarding, after.execution, after.tenant]).toEqual([before.job, before.onboarding, before.execution, before.tenant])
      expect(after.retry).toMatchObject({ state: 'refused', error: 'founding_execution_attempt_exists' })
    } finally { release(); await running.catch(() => {}) }
  })

  it.each(['pending', 'approved'] as const)('stop dry-run preserves a %s retry and all execution state, including refusals', async state => {
    const f = await fixture.create()
    await requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })
    if (state === 'approved') await processFoundingRetryRequests(pool, f.config, f.adapter)
    const before = await retryState(f)
    const stopping = stopFoundingRetry(pool, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: true })
    if (state === 'approved') await expect(stopping).rejects.toThrow('founding_retry_stop_unavailable')
    else await expect(stopping).resolves.toMatchObject({ job_id: f.jobId, replay: false })
    expect(await retryState(f)).toEqual(before)
  })

  it.each([true, false])('requires operator authority for retry and stop without mutation (dryRun=%s)', async dryRun => {
    const f = await fixture.create()
    await requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })
    const input = { subscriptionId: f.id, actor: { issuer: 'vendor:vendor-account', actorUid: 987654321 }, operator: 'cli:ungranted', reason, dryRun }
    const before = await retryState(f)
    await expect(requestFoundingRetry(pool, f.config, input)).rejects.toThrow('shared_job_forbidden')
    await expect(stopFoundingRetry(pool, input)).rejects.toThrow('shared_job_forbidden')
    expect(await retryState(f)).toEqual(before)
  })

  it.each(['quarantined', 'deadline', 'lease'] as const)('retry preview refuses an existing %s execution without changing any durable state', async hazard => {
    const f = await fixture.create(null, { original: true })
    if (hazard === 'deadline') f.sourceState.deadline = new Date(Date.now() + 3000)
    let reached!: () => void, release!: () => void
    const waiting = new Promise<void>(resolve => { reached = resolve }), held = new Promise<void>(resolve => { release = resolve })
    const apply = f.adapter.applyFenced
    f.adapter.applyFenced = async input => { reached(); await held; return apply(input) }
    const running = runSharedJob(pool, f.jobId, f.adapter)
    await waiting
    try {
      if (hazard === 'quarantined') await pool.query("UPDATE shared_jobs SET state='needs_intervention',lease_until=NULL WHERE id=$1", [f.jobId])
      if (hazard === 'deadline') {
        const deadline = (await pool.query('SELECT deadline_at FROM billing_source_founding_executions WHERE job_id=$1', [f.jobId])).rows[0].deadline_at as Date
        expect(deadline.getTime()).toBe(Math.floor(f.sourceState.deadline.getTime() / 1000) * 1000)
        await new Promise(resolve => setTimeout(resolve, Math.max(0, deadline.getTime() - Date.now()) + 20))
      }
      if (hazard === 'lease') await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [f.jobId])
      const before = await retryState(f)
      await expect(requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: true })).rejects.toThrow('founding_execution_attempt_exists')
      expect(await retryState(f)).toEqual(before)
      await expect(requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })).rejects.toThrow('founding_execution_attempt_exists')
      expect((await retryState(f)).execution.state).toBe('closing')
    } finally { release(); await running.catch(() => {}) }
  })

  it.each(['failed', 'pending', 'missing'])('holds intermediate feedback with a %s local outbox until a true outcome', async initial => {
    const f = await fixture.create()
    if (initial === 'failed') await reportDelivery(pool, { subscriptionId: f.id, state: 'failed', reason: 'founding_failed' })
    if (initial === 'missing') await pool.query("DELETE FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [f.id])
    await run(f)
    const deadline = f.sourceState.deadline.toISOString(), sent: string[] = []
    let delivery = 'failed'
    const source = stubClient()
    source.putDelivery.mockImplementation(async (id, body) => {
      if (id === f.id) {
        sent.push(body.state)
        if (delivery !== body.state) { delivery = body.state; f.sourceState.revision++ }
      }
      return true
    })
    const tick = async () => {
      await transaction(pool, client => evaluateSubscription(client, f.id, { mapping: MAPPING, now: () => new Date() }))
      // Source boundary fixture models its documented revision rule: a delivery-state change bumps revision; a repeated
      // failed report changes neither revision nor its original clock. Actual Odoo writer tests remain a separate gate.
      await sendDueWritebacks(pool, { client: source, limit: 1000 })
      const snapshot = (await pool.query('SELECT snapshot FROM billing_source_subscriptions WHERE subscription_id=$1', [f.id])).rows[0].snapshot
      await transaction(pool, client => applySnapshot(client, { ...snapshot, revision: f.sourceState.revision, delivery_state: delivery }, 'pull', { mapping: MAPPING, now: () => new Date() }))
    }
    await tick()
    expect(sent).toEqual(initial === 'failed' ? ['failed'] : [])
    const apply = f.adapter.applyFenced
    f.adapter.applyFenced = async input => { await tick(); await input.assertOwned(); return apply(input) }
    expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'verified' })
    expect(f.sourceState.deadline.toISOString()).toBe(deadline)
    await reportDelivery(pool, { subscriptionId: f.id, state: 'delivered', workspaceUrl: 'https://ready.example.test' })
    await sendDueWritebacks(pool, { client: source, limit: 1000 })
    expect(sent.at(-1)).toBe('delivered')
    const changed = await fixture.create()
    await run(changed)
    const snapshot = (await pool.query('SELECT snapshot FROM billing_source_subscriptions WHERE subscription_id=$1', [changed.id])).rows[0].snapshot
    changed.sourceState.revision++
    await transaction(pool, client => applySnapshot(client, { ...snapshot, revision: changed.sourceState.revision,
      lines: snapshot.lines.map((line: { quantity: number }, i: number) => i === 0 ? { ...line, quantity: line.quantity + 1 } : line) }, 'pull', { mapping: MAPPING, now: () => new Date() }))
    expect(await runSharedJob(pool, changed.jobId, changed.adapter)).toMatchObject({ state: 'needs_intervention' })
  })

  it.each(['allowed', 'refused'])('does not let an old %s preflight quarantine a replacement request', async outcome => {
    const f = await fixture.create()
    await run(f)
    let reached!: () => void, release!: () => void
    const waiting = new Promise<void>(r => { reached = r }), held = new Promise<void>(r => { release = r })
    const original = f.adapter.getFoundingRetryEligibility!
    f.adapter.getFoundingRetryEligibility = async id => {
      const answer = await original(id)
      reached(); await held
      return outcome === 'allowed' ? answer : { ...answer, allowed: false as const, reason: 'refund_due' as const, retry_before: null }
    }
    const old = runSharedJob(pool, f.jobId, f.adapter)
    await waiting
    try {
      f.adapter.getFoundingRetryEligibility = async () => ({ subscription_id: Number(f.id), revision: 3,
        allowed: false, reason: 'refund_due', checked_at: new Date().toISOString(), retry_before: null })
      await runSharedJob(pool, f.jobId, f.adapter)
      f.adapter.getFoundingRetryEligibility = original
      await run(f)
      const before = await row(f.jobId)
      release(); await old
      expect(await row(f.jobId)).toEqual(before)
    } finally { release(); await old }
  })

  it('drains a previously in-flight pending report before reading source eligibility', async () => {
    const f = await fixture.create(), source = stubClient()
    let reached!: () => void, release!: () => void, finished = false, read = false
    const waiting = new Promise<void>(r => { reached = r }), held = new Promise<void>(r => { release = r })
    source.putDelivery.mockImplementation(async id => {
      if (id === f.id) { reached(); await held; f.sourceState.revision++; finished = true }
      return true
    })
    const sending = sendDueWritebacks(pool, { client: source, limit: 1000 })
    await waiting
    await requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })
    f.adapter.getFoundingRetryEligibility = async () => { read = true; expect(finished).toBe(true); return f.reader.getFoundingRetryEligibility() }
    const processing = processFoundingRetryRequests(pool, f.config, f.adapter)
    try {
      let blocked = false
      for (let attempt = 0; attempt < 200 && !read; attempt++) {
        blocked = Boolean((await pool.query("SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND wait_event='advisory' LIMIT 1")).rowCount)
        if (blocked) break
        await new Promise(resolve => setTimeout(resolve, 5))
      }
      expect(blocked).toBe(true); expect(read).toBe(false)
    } finally { release(); await sending; await processing }
    expect((await row(f.jobId)).state).toBe('needs_intervention')
    expect((await pool.query('SELECT state,error FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0])
      .toEqual({ state: 'refused', error: 'founding_retry_source_changed' })
  })

  it('rechecks already selected pending feedback after a request is created and keeps ordinary outcomes flowing', async () => {
    const blocker = await fixture.create(), f = await fixture.create(), source = stubClient()
    let reached!: () => void, release!: () => void
    const waiting = new Promise<void>(r => { reached = r }), held = new Promise<void>(r => { release = r }), sent: string[] = []
    source.putDelivery.mockImplementation(async (id, body) => {
      if (id === blocker.id) { reached(); await held }
      if (id === f.id) sent.push(body.state)
      return true
    })
    const sending = sendDueWritebacks(pool, { client: source, limit: 1000 })
    await waiting
    try { await run(f) } finally { release(); await sending }
    expect(sent).toEqual([])
    expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'verified' })
    const ordinary = await fixture.create()
    const ordinarySource = stubClient(), ordinarySent: string[] = []
    ordinarySource.putDelivery.mockImplementation(async (id, body) => { if (id === ordinary.id) ordinarySent.push(body.state); return true })
    await reportDelivery(pool, { subscriptionId: ordinary.id, state: 'failed', reason: 'founding_failed' })
    await reportDelivery(pool, { subscriptionId: ordinary.id, state: 'pending', reason: 'awaiting_workspace' })
    await sendDueWritebacks(pool, { client: ordinarySource, limit: 1000 })
    expect(ordinarySent).toEqual(['pending'])
    await reportDelivery(pool, { subscriptionId: ordinary.id, state: 'delivered', workspaceUrl: 'https://ordinary.example.test' })
    await reportDelivery(pool, { subscriptionId: ordinary.id, state: 'pending' })
    await sendDueWritebacks(pool, { client: ordinarySource, limit: 1000 })
    expect(ordinarySent).toEqual(['pending', 'delivered'])
  })

  it('does not approve after a locally unconfirmed pending timeout', async () => {
    const f = await fixture.create(), source = stubClient()
    source.putDelivery.mockImplementation(async id => { if (id === f.id) throw new SourceError('timeout'); return true })
    await sendDueWritebacks(pool, { client: source, limit: 1000 })
    await requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })
    f.adapter.getFoundingRetryEligibility = async () => { throw new Error('unconfirmed feedback must refuse before a source read') }
    await processFoundingRetryRequests(pool, f.config, f.adapter)
    expect((await pool.query('SELECT state,error FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0])
      .toEqual({ state: 'refused', error: 'founding_retry_feedback_unconfirmed' })
    expect((await row(f.jobId)).state).toBe('needs_intervention')
  })

  beforeAll(async () => {
    database = `liwan_control_scratch_fretry${randomUUID().replaceAll('-', '').slice(0, 8)}`
    const adminUrl = new URL(url!); adminUrl.pathname = '/postgres'
    const admin = new Pool({ connectionString: adminUrl.toString() })
    try { await admin.query(`CREATE DATABASE ${database}`) } finally { await admin.end() }
    const dsn = new URL(url!); dsn.pathname = `/${database}`
    pool = new Pool({ connectionString: dsn.toString(), max: 8 })
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'founding-retry', actorUid: 7 }, { catalog_version: version, reason: 'Retry fixture release' }, NO_PRODUCTS)
    fixture = await foundingRetryFixture(pool)
  })
  afterAll(async () => {
    await fixture?.close(); await pool?.end()
    if (!database) return
    const dsn = new URL(url!); dsn.pathname = '/postgres'
    const admin = new Pool({ connectionString: dsn.toString() })
    try { await admin.query(`DROP DATABASE ${database} WITH (FORCE)`) } finally { await admin.end() }
  })

  it('requeues the original payload and job, audits once, replays unchanged, then uses the fenced worker', async () => {
    const f = await fixture.create(), before = await row(f.jobId)
    const held = (await pool.query('SELECT held_since FROM billing_source_subscriptions WHERE subscription_id=$1', [f.id])).rows[0].held_since
    expect(await run(f)).toMatchObject({ state: 'queued', job_id: f.jobId, replay: false })
    expect(await run(f)).toMatchObject({ state: 'queued', job_id: f.jobId, replay: true })
    expect(await row(f.jobId)).toMatchObject({ id: before.id, payload: before.payload, payload_digest: before.payload_digest, business_key: before.business_key, fence: before.fence })
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1', [f.tenantId])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='subscription.billing_source_founding_retry_requested' AND subject=$1", [f.jobId])).rows[0].n).toBe(1)
    expect((await pool.query('SELECT held_since FROM billing_source_subscriptions WHERE subscription_id=$1', [f.id])).rows[0].held_since).toEqual(held)
    expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'verified' })
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_effects WHERE tenant_id=$1', [f.payload.binding.tenantId])).rows[0].n).toBe(1)
  })

  it('checks dry runs fully and changes no job, retry marker or audit', async () => {
    const f = await fixture.create(null), before = await row(f.jobId)
    expect(await run(f, true)).toMatchObject({ state: 'pending', replay: false })
    expect(await row(f.jobId)).toEqual(before)
    expect((await pool.query('SELECT 1 FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rowCount).toBe(0)
  })

  it('quarantines a contended approved retry without advancing its marker, so ordinary jobs keep progressing', async () => {
    const f = await fixture.create()
    // A source founding consumes a grant even without a retry marker. Use a genuine non-source job to pin ordinary backoff.
    const ordinary = await fixture.createOrdinary()
    await run(f)
    const marker = (await pool.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0]
    const before = await row(f.jobId)
    let retried = 0, unmarkedAttempts = 0
    const adapter = { ...f.adapter,
      observe: (job: Parameters<typeof f.adapter.observe>[0]) => job.requestId === f.payload.requestId ? f.adapter.observe(job) : ordinary.adapter.observe(job),
      applyFenced: async (input: Parameters<typeof f.adapter.applyFenced>[0]) => {
        if (input.job.requestId === f.payload.requestId) { retried++; throw new Error('runtime_writer_present') }
        unmarkedAttempts++
        if (unmarkedAttempts <= 2) throw new Error('runtime_writer_present')
        await ordinary.adapter.applyFenced(input)
      },
    }
    expect(await dispatchSharedOnce(pool, adapter)).toEqual({ state: 'needs_intervention', reason: 'runtime_writer_contended' })
    const quarantined = await row(f.jobId)
    expect(quarantined).toMatchObject({ state: 'needs_intervention', lease_until: null, receipt: null, payload: before.payload, payload_digest: before.payload_digest })
    expect(Number(quarantined.fence)).toBe(Number(before.fence) + 1)
    expect(quarantined.journal.stage).toBe('needs_intervention')
    expect((await pool.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0]).toEqual(marker)
    expect((await pool.query('SELECT state FROM billing_source_founding_executions WHERE job_id=$1', [f.jobId])).rows[0].state).toBe('closing')
    expect(f.executionActions).toEqual(['issue', 'consume'])
    expect((await pool.query(`SELECT j.state,o.stage,t.commercial_mode,t.operations_enabled,b.enabled,
      j.payload->'binding'=jsonb_build_object('tenantId',b.tenant_id,'database',b.database_name,'filestore',b.filestore,'registryRevision',b.registry_revision) AS binding_matches
      FROM shared_jobs j JOIN shared_onboardings o ON o.job_id=j.id JOIN tenants t ON t.id=j.control_tenant_id
      JOIN shared_registry_bindings b ON b.control_tenant_id=t.id WHERE j.id=$1`, [ordinary.jobId])).rows[0])
      .toMatchObject({ state: 'queued', stage: 'queued', commercial_mode: 'saas', operations_enabled: true, enabled: false, binding_matches: true })
    for (let attempt = 0; attempt < 2; attempt++) {
      expect(await dispatchSharedOnce(pool, adapter)).toEqual({ state: 'contended', reason: 'runtime_writer_present' })
      expect((await row(ordinary.jobId)).state).toBe('queued')
      expect((await row(ordinary.jobId)).lease_until.getTime()).toBeGreaterThan(Date.now())
      expect(await dispatchSharedOnce(pool, adapter)).toEqual({ state: 'idle' })
      await pool.query('UPDATE shared_jobs SET lease_until=NULL WHERE id=$1', [ordinary.jobId])
    }
    expect(await dispatchSharedOnce(pool, adapter)).toMatchObject({ state: 'verified' })
    expect([retried, unmarkedAttempts]).toEqual([1, 3])
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_effects WHERE tenant_id=$1', [f.payload.binding.tenantId])).rows[0].n).toBe(0)
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_effects WHERE tenant_id=$1', [ordinary.payload.binding.tenantId])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM shared_job_events WHERE job_id=$1 AND evidence->>'retry'='runtime_writer_present'", [ordinary.jobId])).rows[0].n).toBe(2)
    expect((await pool.query('SELECT 1 FROM billing_source_founding_retries WHERE job_id=$1', [ordinary.jobId])).rowCount).toBe(0)
    expect((await pool.query('SELECT 1 FROM billing_source_founding_executions WHERE job_id=$1', [ordinary.jobId])).rowCount).toBe(0)
    expect(await row(f.jobId)).toEqual(quarantined)
    expect((await pool.query('SELECT * FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0]).toEqual(marker)
  })

  it('exposes the retry through the operator CLI with required reason, identity and full dry-run checks', async () => {
    const f = await fixture.create(), output: string[] = []
    const command = billingSourceFounding
    const config = { ...f.config, founding: undefined, sharedRuntimeConfigPath: undefined, tenantRegistryPath: undefined, billingSource: { ...f.config.billingSource!, key: undefined } }
    const context = { pool, config, out: (line: string) => { output.push(line) } }
    await expect(command(context, [f.id, '--retry', '--reason', reason])).rejects.toThrow('--operator <name> required')
    await command(context, [f.id, '--retry', '--operator', 'alice', '--reason', reason, '--dry-run'])
    expect(output.at(-1)).toBe(`dry run: would request recovery of the original founding job ${f.jobId}; the worker must verify its effect and source deadline`)
    expect((await row(f.jobId)).state).toBe('needs_intervention')
    await command(context, [f.id, '--retry', '--operator', 'alice', '--reason', reason])
    expect(output.at(-1)).toBe(`requested recovery of original founding job ${f.jobId}; the worker must verify its effect and source deadline`)
    expect((await pool.query("SELECT actor,reason FROM audit_events WHERE action='subscription.billing_source_founding_retry_requested' AND subject=$1", [f.jobId])).rows)
      .toEqual([{ actor: 'cli:alice', reason }])
  })

  it('stops a still pending request once for settlement without changing the original job or sending an effect', async () => {
    const f = await fixture.create(), input = { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false }
    await requestFoundingRetry(pool, f.config, input)
    const before = await row(f.jobId)
    expect(await stopFoundingRetry(pool, input)).toMatchObject({ replay: false })
    expect(await stopFoundingRetry(pool, input)).toMatchObject({ replay: true })
    f.adapter.getFoundingRetryEligibility = async () => { throw new Error('a stopped request must not reach the source') }
    expect(await processFoundingRetryRequests(pool, f.config, f.adapter)).toBe(0)
    expect(await row(f.jobId)).toEqual(before)
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='subscription.billing_source_founding_retry_stopped' AND subject=$1", [f.jobId])).rows[0].n).toBe(1)
  })

  it('cannot stop an approved attempt or change an original job after it was approved', async () => {
    const f = await fixture.create()
    await run(f)
    const before = await row(f.jobId)
    await expect(stopFoundingRetry(pool, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })).rejects.toThrow('founding_retry_stop_unavailable')
    expect(await row(f.jobId)).toEqual(before)
  })

  it('refuses stopping a request once the worker is checking it, without claiming that a live effect was stopped', async () => {
    const f = await fixture.create(), input = { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false }
    await requestFoundingRetry(pool, f.config, input)
    let reached!: () => void, release!: () => void
    const waiting = new Promise<void>(resolve => { reached = resolve }), held = new Promise<void>(resolve => { release = resolve })
    const observe = f.adapter.observe
    f.adapter.observe = async job => { reached(); await held; return observe(job) }
    const processing = processFoundingRetryRequests(pool, f.config, f.adapter)
    await waiting
    try { await expect(stopFoundingRetry(pool, input)).rejects.toThrow('founding_retry_stop_unavailable') }
    finally { release(); await processing }
    expect((await row(f.jobId)).state).toBe('queued')
  })

  it('runs an unmarked original founding without asking for retry-source permissions', async () => {
    const f = await fixture.create(null)
    await pool.query("UPDATE shared_jobs SET state='queued' WHERE id=$1", [f.jobId])
    f.adapter.getFoundingRetryEligibility = async () => { throw new Error('ordinary founding must not read retry eligibility') }
    expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'verified' })
  })

  it('propagates an unrelated database failure during retry preflight without quarantining the queued job', async () => {
    const f = await fixture.create()
    await run(f)
    let failure: unknown
    try { await pool.query("DO $$ BEGIN RAISE EXCEPTION 'simulated connection failure' USING ERRCODE='08006'; END $$") }
    catch (error) { failure = error }
    const before = await row(f.jobId)
    f.adapter.getFoundingRetryEligibility = async () => { throw failure }
    await expect(runSharedJob(pool, f.jobId, f.adapter)).rejects.toBe(failure)
    expect(await row(f.jobId)).toEqual(before)
  })

  it('recovers an already present original effect through observation only, without creating another job or effect', async () => {
    const f = await fixture.create('started'), before = await row(f.jobId)
    await pool.query("UPDATE shared_jobs SET state='running',lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1", [f.jobId])
    await f.adapter.applyFenced({ job: f.payload, attemptId: before.attempt_id, fence: Number(before.fence), assertOwned: async () => {} })
    await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [f.jobId])
    await expireSharedLeases(pool)
    expect(await run(f)).toMatchObject({ state: 'recovery_requested' })
    expect(await processJobRecoveries(pool, f.adapter)).toBe(1)
    expect((await row(f.jobId)).state).toBe('verified')
    // The durable state of a stop after ordinary recovery verified, before this request recorded its outcome.
    await pool.query("UPDATE billing_source_founding_retries SET state='checking',completed_at=NULL WHERE job_id=$1", [f.jobId])
    f.adapter.getFoundingRetryEligibility = async () => { throw new Error('completed receipt must not cause another source request or effect') }
    expect(await processFoundingRetryRequests(pool, f.config, f.adapter)).toBe(1)
    expect((await pool.query('SELECT state FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0].state).toBe('recovery_requested')
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_effects WHERE tenant_id=$1', [f.payload.binding.tenantId])).rows[0].n).toBe(1)
    expect((await pool.query('SELECT count(*)::int AS n FROM shared_jobs WHERE control_tenant_id=$1', [f.tenantId])).rows[0].n).toBe(1)
  })

  it('keeps unknown, partial and started effects quarantined', async () => {
    for (const state of ['unknown', 'partial'] as const) {
      const f = await fixture.create()
      f.adapter.observe = async () => ({ state })
      await expect(run(f)).rejects.toThrow('founding_retry_effect_unproven')
      expect((await row(f.jobId)).state).toBe('needs_intervention')
    }
    const started = await fixture.create('started')
    await expect(run(started)).rejects.toThrow('founding_retry_effect_started')
  })

  it('refuses worker approval when founding is switched off', async () => {
    const f = await fixture.create()
    await requestFoundingRetry(pool, f.config, { subscriptionId: f.id, actor: f.actor, operator: 'cli:alice', reason, dryRun: false })
    await processFoundingRetryRequests(pool, { ...f.config, founding: undefined }, f.adapter)
    expect((await pool.query('SELECT state,error FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rows[0])
      .toEqual({ state: 'refused', error: 'founding_retry_paused' })
    expect((await row(f.jobId)).state).toBe('needs_intervention')
  })

  it('refuses stale source revision, expired deadline and a changed immutable payload', async () => {
    const stale = await fixture.create(); stale.sourceState.revision++
    await expect(run(stale)).rejects.toThrow('founding_retry_source_changed')
    const expired = await fixture.create(); expired.sourceState.deadline = new Date(Date.now() - 1)
    await expect(run(expired)).rejects.toThrow('founding_retry_deadline_expired')
    const changed = await fixture.create()
    await pool.query("UPDATE shared_onboardings SET founding=jsonb_set(founding,'{profile,legalName}',to_jsonb('Changed profile'::text)) WHERE job_id=$1", [changed.jobId])
    await expect(run(changed)).rejects.toThrow('shared_job_identity_corrupt')
  })

  it('refuses an eligibility change after queueing before the worker claims or applies an effect', async () => {
    const beforeClaim = await fixture.create()
    await run(beforeClaim)
    beforeClaim.sourceState.revision++
    expect(await runSharedJob(pool, beforeClaim.jobId, beforeClaim.adapter)).toMatchObject({ state: 'needs_intervention' })
    expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1', [beforeClaim.payload.binding.tenantId])).rowCount).toBe(0)
    const beforeEffect = await fixture.create()
    await run(beforeEffect)
    const observe = beforeEffect.adapter.observe
    beforeEffect.adapter.observe = async job => {
      const observation = await observe(job)
      beforeEffect.sourceState.deadline = new Date(Date.now() - 1)
      return observation
    }
    expect(await runSharedJob(pool, beforeEffect.jobId, beforeEffect.adapter)).toMatchObject({ state: 'needs_intervention' })
    expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1', [beforeEffect.payload.binding.tenantId])).rowCount).toBe(0)
  })

  it('refuses a source refund decision and a contradictory local terminal state before any effect', async () => {
    const refund = await fixture.create()
    await run(refund)
    refund.adapter.getFoundingRetryEligibility = async () => ({ subscription_id: Number(refund.id), revision: 3,
      allowed: false, reason: 'refund_due', checked_at: new Date().toISOString(), retry_before: null })
    expect(await runSharedJob(pool, refund.jobId, refund.adapter)).toMatchObject({ state: 'needs_intervention', reason: 'founding_retry_source_refused:refund_due' })
    expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1', [refund.payload.binding.tenantId])).rowCount).toBe(0)
    const ended = await fixture.create()
    await run(ended)
    // A restored or racing local row must fail closed even if the source read still answers the old revision.
    await pool.query("UPDATE billing_source_subscriptions SET snapshot=jsonb_set(snapshot,'{status}','\"ended\"') WHERE subscription_id=$1", [ended.id])
    expect(await runSharedJob(pool, ended.jobId, ended.adapter)).toMatchObject({ state: 'needs_intervention' })
    expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1', [ended.payload.binding.tenantId])).rowCount).toBe(0)
  })

  it('checks the source deadline again after waiting for the claim locks', async () => {
    const f = await fixture.create()
    await run(f)
    const blocker = await pool.connect()
    let released = false, timer: ReturnType<typeof setTimeout> | undefined
    const release = async () => { if (released) return; released = true; await blocker.query('ROLLBACK'); blocker.release() }
    f.adapter.getFoundingRetryEligibility = async () => {
      await blocker.query('BEGIN')
      await blocker.query('SELECT 1 FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [f.id])
      f.sourceState.deadline = new Date(Date.now() + 100)
      const decision = await f.reader.getFoundingRetryEligibility()
      timer = setTimeout(() => { void release() }, 250)
      return decision
    }
    try {
      expect(await runSharedJob(pool, f.jobId, f.adapter)).toMatchObject({ state: 'needs_intervention', reason: 'founding_retry_deadline_expired' })
      expect((await pool.query('SELECT 1 FROM shared_effects WHERE tenant_id=$1', [f.payload.binding.tenantId])).rowCount).toBe(0)
    } finally { if (timer) clearTimeout(timer); await release() }
  })
})
