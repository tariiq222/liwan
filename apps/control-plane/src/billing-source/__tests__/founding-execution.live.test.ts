import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { setup, url } from '../../__tests__/commercial-helpers.js'
import { migrateBelow } from '../../__tests__/helpers/migrations.js'
import { roleUrl, RUNTIME_ROLE } from '../../__tests__/helpers/control-roles.js'
import { createRelease } from '../../commercial/catalog-releases.js'
import { transaction } from '../../db.js'
import { businessKey, payloadDigest } from '../../shared/provisioning.js'
import { foundingRetryFixture } from './founding-retry-support.js'
import { NO_PRODUCTS } from './support.js'
import { stubClient } from './source-support.js'
import { reportDelivery, sendDueWritebacks, waitForPendingDelivery } from '../writeback.js'
import {
  assertFoundingExecutionRetryAllowed, beginFoundingExecution, closeFoundingExecution, completeFoundingExecution,
  consumeFoundingExecution, confirmFoundingExecution, claimFoundingExecutionClosure, pendingFoundingExecutionClosures, markFoundingExecutionClosing, publishFoundingExecution, readFoundingExecution,
  readTenantFoundingExecution, recoverFoundingExecutionForClosure, requireFoundingExecutionPublication, requireFoundingExecutionConfirmation,
  type FoundingExecutionProof, type FoundingExecutionRequest, type FoundingExecutionSource, type FoundingExecutionState,
} from '../founding-execution.js'

const suite = url ? describe : describe.skip
suite('durable founding execution against PostgreSQL with a synthetic source and no physical effect', () => {
  let pool: Pool, runtime: Pool, fixture: Awaited<ReturnType<typeof foundingRetryFixture>>, database: string
  const source = (deadlineAt: string | null = new Date(Date.now() + 3_600_000).toISOString().replace(/\.\d{3}Z$/, 'Z')) => {
    let state: FoundingExecutionState = 'issued', first: FoundingExecutionRequest['binding'] | undefined
    const grant = { execution_id: randomUUID(), generation: 1, deadline_at: deadlineAt }
    const calls: FoundingExecutionRequest[] = []
    const client: FoundingExecutionSource = { async foundingExecution(request) {
      calls.push(request)
      if (first) expect(request.binding).toEqual(first)
      else first = structuredClone(request.binding)
      if ('grant' in request) expect(request.grant).toEqual(grant)
      const next: Partial<Record<FoundingExecutionRequest['action'], FoundingExecutionState>> = { consume: 'consumed', publish: 'publishing', deliver: 'delivered', confirm: 'confirmed', abort: state === 'closed' ? 'closed' : 'closing', close: 'closed' }
      state = next[request.action] ?? state
      return { ok: true, binding: request.binding, grant, state }
    } }
    return { client, calls, grant }
  }
  const prepared = async () => {
    const f = await fixture.create(null)
    const row = (await pool.query('SELECT attempt_id,fence FROM shared_jobs WHERE id=$1', [f.jobId])).rows[0]
    await pool.query("UPDATE shared_jobs SET state='running',lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1", [f.jobId])
    return { ...f, claim: { jobId: f.jobId, attemptId: row.attempt_id as string, fence: Number(row.fence) } }
  }
  const verified = async (f: Awaited<ReturnType<typeof prepared>>) => {
    const receipt = { schemaVersion: 1, operation: 'provision', binding: f.payload.binding, businessKey: businessKey(f.payload), payloadDigest: payloadDigest(f.payload),
      attemptId: f.claim.attemptId, sequence: 1, status: 'verified' }
    await pool.query("UPDATE shared_jobs SET state='verified',lease_until=NULL,receipt=$2 WHERE id=$1", [f.jobId, receipt])
    await pool.query("UPDATE shared_onboardings SET stage='activating' WHERE job_id=$1", [f.jobId])
  }
  const route = (tenantId: string, enabled: boolean) => pool.query('UPDATE shared_registry_bindings SET enabled=$2,registry_revision=registry_revision+1 WHERE control_tenant_id=$1', [tenantId, enabled])
  const closure = () => ({ host_closed: true as const, route_disabled: true as const, receipt_id: randomUUID() })

  beforeAll(async () => {
    database = `liwan_control_scratch_fexec${randomUUID().replaceAll('-', '').slice(0, 8)}`
    const adminDsn = new URL(url!); adminDsn.pathname = '/postgres'
    const admin = new Pool({ connectionString: adminDsn.toString() })
    try { await admin.query(`CREATE DATABASE ${database}`) } finally { await admin.end() }
    const dsn = new URL(url!); dsn.pathname = `/${database}`
    pool = new Pool({ connectionString: dsn.toString(), max: 8 })
    // The unpublished migration must still load on the full previous baseline.
    await migrateBelow(pool, 110)
    const { version } = await setup(pool)
    await createRelease(pool, { issuer: 'founding-execution', actorUid: 7 }, { catalog_version: version, reason: 'Execution protocol fixture' }, NO_PRODUCTS)
    fixture = await foundingRetryFixture(pool)
    runtime = new Pool({ connectionString: await roleUrl(url!, RUNTIME_ROLE, database), max: 4 })
  })
  afterAll(async () => {
    await runtime?.end(); await fixture?.close(); await pool?.end()
    if (!database) return
    const dsn = new URL(url!); dsn.pathname = '/postgres'
    const admin = new Pool({ connectionString: dsn.toString() })
    try { await admin.query(`DROP DATABASE ${database} WITH (FORCE)`) } finally { await admin.end() }
  })

  it('settles only after exact active/route readback, then keeps confirmed service ordinary across later source revisions', async () => {
    const f = await prepared(), synthetic = source()
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    await publishFoundingExecution(runtime, synthetic.client, proof)
    await completeFoundingExecution(runtime, synthetic.client, proof, `https://${proof.binding.host}`)
    await expect(confirmFoundingExecution(runtime, synthetic.client, proof)).rejects.toThrow('founding_execution_unverified')
    // A failed pre-readback is closure intent; a separate fresh generation exercises the successful confirmation below.
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('closing')
    const ready = await prepared(), accepted = source()
    const original = (await consumeFoundingExecution(runtime, accepted.client, ready.claim))!
    await verified(ready)
    await publishFoundingExecution(runtime, accepted.client, original)
    await completeFoundingExecution(runtime, accepted.client, original, `https://${original.binding.host}`)
    await route(ready.tenantId, true)
    await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE job_id=$1", [ready.jobId])
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [ready.tenantId])
    const confirmed = await confirmFoundingExecution(runtime, accepted.client, original)
    expect(confirmed.state).toBe('confirmed')
    await transaction(runtime, client => requireFoundingExecutionConfirmation(client, confirmed))
    await expect(markFoundingExecutionClosing(runtime, original)).rejects.toThrow('founding_execution_confirmed')
    await pool.query("UPDATE billing_source_subscriptions SET revision=revision+1 WHERE subscription_id=$1", [ready.id])
    expect((await confirmFoundingExecution(runtime, accepted.client, original)).state).toBe('confirmed')
  })

  it('uses exact status to recover a lost confirm acknowledgement after cutoff without reopening a closing attempt', async () => {
    const f = await prepared()
    const deadline = new Date(Date.now() + 4000).toISOString().replace(/\.\d{3}Z$/, 'Z'), synthetic = source(deadline)
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    await publishFoundingExecution(runtime, synthetic.client, proof)
    await completeFoundingExecution(runtime, synthetic.client, proof, `https://${proof.binding.host}`)
    await route(f.tenantId, true)
    await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE job_id=$1", [f.jobId])
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [f.tenantId])
    const confirmed = await confirmFoundingExecution(runtime, { async foundingExecution(request) {
      const reply = await synthetic.client.foundingExecution(request)
      if (request.action === 'confirm') {
        await new Promise(resolve => setTimeout(resolve, Math.max(0, Date.parse(deadline) - Date.now()) + 50))
        throw Error('timeout')
      }
      return reply
    } }, proof)
    expect(confirmed.state).toBe('confirmed')
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('confirmed')
    expect(synthetic.calls.map(request => request.action)).toEqual(['issue','consume','publish','deliver','status','confirm','status'])
  }, 15_000)

  it('uses runtime defaults and persists an original source job with no retry marker before its first request', async () => {
    const f = await prepared(), synthetic = source()
    expect((await pool.query('SELECT 1 FROM billing_source_founding_retries WHERE job_id=$1', [f.jobId])).rowCount).toBe(0)
    const proof = await consumeFoundingExecution(runtime, { async foundingExecution(request) {
      // If the protocol kept a subscription/job lock over the source call, this update would block this request.
      await pool.query('UPDATE billing_source_subscriptions SET evaluated_at=NULL WHERE subscription_id=$1', [f.id])
      const saved = await readFoundingExecution(runtime, f.jobId)
      expect(saved?.binding).toEqual(request.binding)
      return synthetic.client.foundingExecution(request)
    } }, f.claim)
    expect(proof).toMatchObject({ state: 'consumed', binding: { subscription_id: Number(f.id), source_revision: 3, attempt_id: f.claim.attemptId, fence: f.claim.fence } })
    expect(await readTenantFoundingExecution(runtime, f.tenantId)).toEqual(await readFoundingExecution(runtime, f.jobId))
    expect(synthetic.calls.map(request => request.action)).toEqual(['issue', 'consume'])
    await transaction(runtime, client => expect(assertFoundingExecutionRetryAllowed(client, f.jobId)).rejects.toThrow('founding_execution_attempt_exists'))
  })

  it.each(['pending', 'failed', 'delivered'] as const)('queues fresh exact confirmed delivery after holding an older %s packet, without acknowledging it', async state => {
    const f = await prepared(), synthetic = source()
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    await publishFoundingExecution(runtime, synthetic.client, proof)
    await completeFoundingExecution(runtime, synthetic.client, proof, `https://${proof.binding.host}`)
    await reportDelivery(runtime, { subscriptionId: f.id, state })
    const client = stubClient()
    client.putDelivery.mockResolvedValue({ applied: false, reason: 'founding_execution_required', sourceFingerprint: 'a'.repeat(64) })
    await sendDueWritebacks(runtime, { client })
    const held = (await pool.query("SELECT * FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [f.id])).rows[0]
    expect(held.last_error).toBe('founding_execution_required')
    expect(await waitForPendingDelivery(runtime, f.id)).toBe(false)
    await route(f.tenantId, true)
    await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE job_id=$1", [f.jobId])
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [f.tenantId])
    await confirmFoundingExecution(runtime, synthetic.client, proof)
    const fresh = (await pool.query("SELECT *,reported_at>$2::timestamptz AS newer FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [f.id, held.reported_at])).rows[0]
    expect(fresh).toMatchObject({ body: { state: 'delivered', workspace_url: `https://${proof.binding.host}` },
      last_error: null, acknowledged_at: null, newer: true, attempts: 0 })
    expect(await waitForPendingDelivery(runtime, f.id)).toBe(true)
    expect((await pool.query("SELECT 1 FROM billing_source_issues WHERE subject LIKE $1 AND resolved_at IS NULL", [`subscription:${f.id}:founding-execution:%`])).rowCount).toBe(1)
    // Exact confirmation replay cannot restamp a newer independent report or clear a deadline settlement hold.
    await pool.query("UPDATE billing_source_writebacks SET last_error='delivery_deadline_reached',next_attempt_at='infinity'::timestamptz WHERE subscription_id=$1 AND kind='delivery'", [f.id])
    await confirmFoundingExecution(runtime, synthetic.client, proof)
    expect((await pool.query("SELECT last_error FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [f.id])).rows[0].last_error).toBe('delivery_deadline_reached')
  })

  it('audits a late generic refusal without holding or acknowledging the later exact confirmed delivery', async () => {
    const f = await prepared(), synthetic = source()
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    await publishFoundingExecution(runtime, synthetic.client, proof)
    await completeFoundingExecution(runtime, synthetic.client, proof, `https://${proof.binding.host}`)
    await route(f.tenantId, true)
    await pool.query("UPDATE shared_onboardings SET stage='active',founding=NULL WHERE job_id=$1", [f.jobId])
    await pool.query("UPDATE tenants SET status='active' WHERE id=$1", [f.tenantId])
    await reportDelivery(runtime, { subscriptionId: f.id, state: 'pending' })
    const client = stubClient()
    let confirmation: ReturnType<typeof confirmFoundingExecution> | undefined
    client.putDelivery.mockImplementation(async () => {
      confirmation = confirmFoundingExecution(runtime, synthetic.client, proof)
      return { applied: false, reason: 'founding_execution_required', sourceFingerprint: 'a'.repeat(64) }
    })
    const result = await sendDueWritebacks(runtime, { client })
    await confirmation
    expect(result.acknowledged).toBe(0)
    const fresh = (await pool.query("SELECT * FROM billing_source_writebacks WHERE subscription_id=$1 AND kind='delivery'", [f.id])).rows[0]
    expect(fresh).toMatchObject({ body: { state: 'delivered', workspace_url: `https://${proof.binding.host}` }, last_error: null, acknowledged_at: null })
    expect((await pool.query("SELECT 1 FROM billing_source_issues WHERE subject LIKE $1", [`subscription:${f.id}:founding-execution:%`])).rowCount).toBe(1)
  })

  it('rotates closing rows beyond the first twenty before downstream closure work can fail', async () => {
    const attempts = []
    for (let index = 0; index < 21; index++) {
      const f = await prepared(), synthetic = source()
      const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
      await markFoundingExecutionClosing(runtime, proof)
      attempts.push(await readFoundingExecution(runtime, f.jobId))
    }
    const ids = attempts.map(attempt => attempt!.binding.job_id)
    await pool.query("UPDATE billing_source_founding_executions SET updated_at='2000-01-01T00:00:00Z' WHERE job_id=ANY($1::uuid[])", [ids])
    const first = await pendingFoundingExecutionClosures(runtime)
    expect(first).toHaveLength(20)
    expect(first.every(attempt => ids.includes(attempt.binding.job_id))).toBe(true)
    for (const attempt of first) expect(await claimFoundingExecutionClosure(runtime, attempt)).toBe(true)
    // No source, route or host acknowledgement follows those claims: all first twenty remain stuck closing.
    const next = await pendingFoundingExecutionClosures(runtime)
    expect(next[0].binding.job_id).toBe(ids.find(id => !first.some(attempt => attempt.binding.job_id === id)))
  })

  it('rechecks a renewed live job lease under the closure claim locks', async () => {
    const f = await prepared(), synthetic = source()
    await consumeFoundingExecution(runtime, synthetic.client, f.claim)
    await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [f.jobId])
    const candidate = (await pendingFoundingExecutionClosures(runtime, 100)).find(attempt => attempt.binding.job_id === f.jobId)!
    expect(candidate).toBeDefined()
    await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$1", [f.jobId])
    expect(await claimFoundingExecutionClosure(runtime, candidate)).toBe(false)
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('consumed')
  })

  it('replays the same request idempotently and refuses a conflicting claim without changing the original binding', async () => {
    const f = await prepared(), synthetic = source()
    const one = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    const two = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    expect(two).toEqual(one)
    const saved = await readFoundingExecution(runtime, f.jobId)
    await expect(beginFoundingExecution(runtime, { ...f.claim, attemptId: randomUUID(), fence: f.claim.fence + 1 })).rejects.toThrow('founding_execution_identity')
    expect(await readFoundingExecution(runtime, f.jobId)).toEqual(saved)
    expect((await pool.query('SELECT count(*)::int AS n FROM billing_source_founding_executions WHERE job_id=$1', [f.jobId])).rows[0].n).toBe(1)
  })

  it('keeps a replaced claim quarantined when its issue response arrives late, then discovers only its original grant for closure', async () => {
    const f = await prepared(), synthetic = source()
    let changed = false
    await expect(consumeFoundingExecution(runtime, { async foundingExecution(request) {
      const response = await synthetic.client.foundingExecution(request)
      if (!changed) {
        changed = true
        await pool.query('UPDATE shared_jobs SET attempt_id=$2,fence=fence+1 WHERE id=$1', [f.jobId, randomUUID()])
      }
      return response
    } }, f.claim)).rejects.toThrow()
    const uncertain = await readFoundingExecution(runtime, f.jobId)
    expect(uncertain).toMatchObject({ state: 'closing', grant: null, binding: { attempt_id: f.claim.attemptId } })
    const proof = await recoverFoundingExecutionForClosure(runtime, synthetic.client, f.jobId)
    expect(proof.binding).toEqual(uncertain!.binding)
    expect(proof.grant).toEqual(synthetic.grant)
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('closing')
    expect(synthetic.calls.map(request => request.action)).toEqual(['issue', 'issue', 'abort'])
  })

  it('rejects direct forged inserts and binding, grant, clock and backward-transition changes as the runtime role', async () => {
    const f = await prepared()
    const columns = 'job_id,subscription_id,source_revision,request_id,control_tenant_id,attempt_id,fence,payload_digest,founding_digest,database_name,filestore,host'
    const row = (await pool.query(`SELECT j.id AS job_id,s.subscription_id,s.revision AS source_revision,o.request_id,o.control_tenant_id,j.attempt_id,j.fence,j.payload_digest,o.founding_sha256 AS founding_digest,o.database_name,b.filestore,o.host
      FROM shared_onboardings o JOIN shared_jobs j ON j.id=o.job_id JOIN billing_source_subscriptions s ON s.control_tenant_id=o.control_tenant_id
      JOIN shared_registry_bindings b ON b.control_tenant_id=o.control_tenant_id WHERE j.id=$1`, [f.jobId])).rows[0]
    const values = columns.split(',').map(column => row[column])
    await expect(runtime.query(`INSERT INTO billing_source_founding_executions(${columns},state,execution_id,generation) VALUES(${values.map((_, index) => `$${index + 1}`).join(',')},'consumed',$13,1)`, [...values, randomUUID()])).rejects.toThrow('must start issuing')
    const foreign = [...values]; foreign[5] = randomUUID()
    await expect(runtime.query(`INSERT INTO billing_source_founding_executions(${columns}) VALUES(${foreign.map((_, index) => `$${index + 1}`).join(',')})`, foreign)).rejects.toThrow('live binding changed')
    const synthetic = source(), proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    for (const [column, value] of [['attempt_id', randomUUID()], ['source_revision', 4], ['generation', 2], ['execution_id', randomUUID()], ['deadline_at', new Date(Date.now() + 7200000)], ['state', 'issued']] as const) {
      await expect(runtime.query(`UPDATE billing_source_founding_executions SET ${column}=$2 WHERE job_id=$1`, [f.jobId, value]), column).rejects.toThrow('immutable')
    }
    await expect(runtime.query('DELETE FROM billing_source_founding_executions WHERE job_id=$1', [f.jobId])).rejects.toThrow('permanent')
    expect((await readFoundingExecution(runtime, f.jobId))?.grant).toEqual(proof.grant)
  })

  it('requires verified physical generation plus fresh source publication and completion before local activation', async () => {
    const f = await prepared(), synthetic = source()
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    await expect(route(f.tenantId, true)).rejects.toThrow('does not authorize routing')
    const publishing = await publishFoundingExecution(runtime, synthetic.client, proof)
    await transaction(runtime, client => requireFoundingExecutionPublication(client, publishing))
    await expect(route(f.tenantId, true)).rejects.toThrow('does not authorize routing')
    const delivered = await completeFoundingExecution(runtime, synthetic.client, proof, `https://${proof.binding.host}`)
    await route(f.tenantId, true)
    await transaction(runtime, client => requireFoundingExecutionPublication(client, delivered, true))
    await expect(transaction(runtime, client => requireFoundingExecutionPublication(client, structuredClone(delivered), true))).rejects.toThrow('unconfirmed')
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('delivered')
  })

  it('keeps a missing grant durable across a lost issue response and closes only after disabled-route proof', async () => {
    const f = await prepared(), synthetic = source()
    await expect(consumeFoundingExecution(runtime, { async foundingExecution(request) { await synthetic.client.foundingExecution(request); throw Error('timeout') } }, f.claim)).rejects.toThrow('timeout')
    expect(await readFoundingExecution(runtime, f.jobId)).toMatchObject({ state: 'closing', grant: null })
    const proof = await recoverFoundingExecutionForClosure(runtime, synthetic.client, f.jobId)
    const stopped = closure()
    await expect(closeFoundingExecution(runtime, synthetic.client, proof, { ...stopped, host_closed: false } as unknown as typeof stopped)).rejects.toThrow()
    expect(synthetic.calls.map(request => request.action)).toEqual(['issue', 'issue', 'abort'])
    await closeFoundingExecution(runtime, synthetic.client, proof, stopped)
    await closeFoundingExecution(runtime, synthetic.client, proof, stopped)
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('closed')
    expect((await pool.query('SELECT closure_receipt_id FROM billing_source_founding_executions WHERE job_id=$1', [f.jobId])).rows[0].closure_receipt_id).toBe(stopped.receipt_id)
  })

  it('holds closure on a foreign close response and never re-enables a route after closing intent', async () => {
    const f = await prepared(), synthetic = source()
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    await publishFoundingExecution(runtime, synthetic.client, proof)
    await completeFoundingExecution(runtime, synthetic.client, proof, `https://${proof.binding.host}`)
    await route(f.tenantId, true)
    await expect(closeFoundingExecution(runtime, synthetic.client, proof, closure())).rejects.toThrow('route_enabled')
    await route(f.tenantId, false)
    await expect(route(f.tenantId, true)).rejects.toThrow()
    await expect(closeFoundingExecution(runtime, { async foundingExecution(request) {
      const response = await synthetic.client.foundingExecution(request)
      return request.action === 'close' && response.ok ? { ...response, grant: { ...response.grant, generation: 2 } } : response
    } }, proof, closure())).rejects.toThrow('invalid_body')
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('closing')
    await expect(route(f.tenantId, true)).rejects.toThrow()
  })

  it('blocks completion at the database cutoff and permits abort/close after the cutoff without another effect', async () => {
    const f = await prepared()
    // A grant that expires while PostgreSQL waits for the proof lock may never publish even if it was read earlier.
    const cutoff = new Date(Date.now() + 5000).toISOString().replace(/\.\d{3}Z$/, 'Z'), synthetic = source(cutoff)
    const proof = (await consumeFoundingExecution(runtime, synthetic.client, f.claim))!
    await verified(f)
    const blocker = await pool.connect()
    await blocker.query('BEGIN')
    await blocker.query('SELECT job_id FROM billing_source_founding_executions WHERE job_id=$1 FOR UPDATE', [f.jobId])
    const pending = publishFoundingExecution(runtime, synthetic.client, proof)
    void pending.catch(() => {})
    const delay = Math.max(0, Date.parse(cutoff) - Date.now()) + 50
    await new Promise(resolve => setTimeout(resolve, delay))
    await blocker.query('COMMIT'); blocker.release()
    await expect(pending).rejects.toThrow('founding_execution_expired')
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('closing')
    await closeFoundingExecution(runtime, synthetic.client, proof, closure())
    expect((await readFoundingExecution(runtime, f.jobId))?.state).toBe('closed')
    expect(synthetic.calls.map(request => request.action)).toEqual(['issue', 'consume', 'abort', 'close', 'status'])
  }, 15_000)
})
