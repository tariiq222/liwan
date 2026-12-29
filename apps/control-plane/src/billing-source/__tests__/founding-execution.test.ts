import type { Pool, PoolClient } from 'pg'
import { describe, expect, it } from 'vitest'
import { bindJob, businessKey, payloadDigest } from '../../shared/provisioning.js'
import { foundingDigest } from '../../shared/founding-payload.js'
import * as implementation from '../founding-execution.js'

const binding = { subscription_id: 41, source_revision: 3, job_id: '11111111-1111-4111-8111-111111111111', request_id: '22222222-2222-4222-8222-222222222222',
  control_tenant_id: '22222222-2222-4222-8222-222222222222', attempt_id: '33333333-3333-4333-8333-333333333333', fence: 2,
  payload_digest: 'a'.repeat(64), founding_digest: 'b'.repeat(64), database: 'tenant_a', filestore: 'tenant_a', host: 'a.example.test' }
const grant = { execution_id: '44444444-4444-4444-8444-444444444444', generation: 1, deadline_at: '2099-01-01T00:00:00Z' }
const claim = { jobId: binding.job_id, attemptId: binding.attempt_id, fence: 2 }
const founding = { supportAccount: { name: 'Support', login: 'support@example.test' }, profile: { city: 'Riyadh' } }

function fixture() {
  const job = bindJob({ schemaVersion: 1, requestId: binding.request_id, operation: 'provision', binding: { tenantId: 'tenant_a', database: 'tenant_a', filestore: 'tenant_a', registryRevision: 1 },
    catalog: { version: 'v1', tier: 'core', sourceSha256: 'c'.repeat(64) }, policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': 1, 'storage.limit_mb': 1 } }, foundingSha256: foundingDigest(founding) })
  if (job.operation !== 'provision') throw Error('invalid fixture')
  const row = { id: binding.job_id, control_tenant_id: binding.control_tenant_id, payload: job, payload_digest: payloadDigest(job), business_key: businessKey(job), attempt_id: claim.attemptId, fence: 2,
    state: 'running', lease_until: new Date('2099-01-01'), issuer: 'test:commercial-fulfillment', actor_uid: 1, receipt: null as unknown }
  const onboarding = { request_id: binding.request_id, control_tenant_id: binding.control_tenant_id, job_id: row.id, job_digest: row.payload_digest, founding_sha256: job.foundingSha256,
    founding, host: binding.host, database_name: 'tenant_a', tenant_slug: 'tenant_a', issuer: row.issuer, actor_uid: 1, stage: 'verifying' }
  const subscription = { subscription_id: '41', control_tenant_id: binding.control_tenant_id, revision: 3, pull_seen_revision: 3, status: 'active', snapshot: { delivery_state: 'pending' } }
  const target = { enabled: false, host: binding.host, tenant_id: 'tenant_a', database_name: 'tenant_a', filestore: 'tenant_a', registry_revision: 1 }
  let stored: Record<string, any> | undefined, transactionOpen = false, source = 'billing_source', now = new Date('2026-12-28T00:00:00Z')
  let checkedOut = false, deliveryLockHeld = false, settlementCheckout = false, failConfirmedRecord = false
  let deliveryBody: unknown = { state: 'pending' }
  const settlementEvents: string[] = []
  const queries: string[] = []
  const result = (rows: unknown[]) => ({ rows, rowCount: rows.length })
  const connection = { release() {
    if (settlementCheckout) { settlementEvents.push('release'); settlementCheckout = false }
    checkedOut = false
  }, async query(sql: string, args: any[] = []) {
    queries.push(sql)
    if (sql === 'SELECT pg_advisory_lock(hashtextextended($1,0))') {
      expect(args).toEqual(['billing-source-pending-delivery:41'])
      expect(transactionOpen).toBe(false)
      deliveryLockHeld = true; settlementCheckout = true; settlementEvents.push('lock')
      return result([])
    }
    if (sql === 'SELECT pg_advisory_unlock(hashtextextended($1,0))') {
      expect(args).toEqual(['billing-source-pending-delivery:41'])
      expect(transactionOpen).toBe(false)
      deliveryLockHeld = false; settlementEvents.push('unlock')
      return result([])
    }
    if (sql === 'BEGIN') { transactionOpen = true; if (deliveryLockHeld) settlementEvents.push('begin'); return result([]) }
    if (sql === 'COMMIT' || sql === 'ROLLBACK') { transactionOpen = false; if (deliveryLockHeld) settlementEvents.push(sql.toLowerCase()); return result([]) }
    if (sql.includes('clock_timestamp() AS now')) return result([{ now }])
    if (sql.startsWith('INSERT INTO billing_source_founding_executions')) {
      const b = args[0]
      stored = { ...b, database_name: b.database, execution_id: null, generation: null, deadline_at: null, state: 'issuing', closure_receipt_id: null }
      return result([stored])
    }
    if (sql.startsWith('UPDATE billing_source_founding_executions') && sql.includes('execution_id=$2')) {
      if (args[4] === 'confirmed') {
        expect(deliveryLockHeld && transactionOpen).toBe(true)
        settlementEvents.push('confirm')
        if (failConfirmedRecord) throw Error('settlement_write_failed')
      }
      stored = { ...stored, execution_id: args[1], generation: args[2], deadline_at: args[3] ? new Date(args[3]) : null, state: stored?.state === 'closing' ? 'closing' : args[4] }
      return result([stored])
    }
    if (sql.startsWith('UPDATE billing_source_writebacks') || sql.startsWith('INSERT INTO billing_source_writebacks')) {
      expect(deliveryLockHeld && transactionOpen).toBe(true)
      deliveryBody = JSON.parse(args[1])
      settlementEvents.push(sql.startsWith('UPDATE') ? 'held-delivery-replaced' : 'delivery-queued')
      return result([])
    }
    if (sql.startsWith('UPDATE billing_source_founding_executions') && sql.includes("state='closing'")) { if (stored?.state !== 'closed') stored = { ...stored, state: 'closing' }; return result(stored ? [stored] : []) }
    if (sql.startsWith('UPDATE billing_source_founding_executions') && sql.includes('SET closure_receipt_id=$2')) { stored = { ...stored, closure_receipt_id: args[1] }; return result([stored]) }
    if (sql.startsWith('UPDATE billing_source_founding_executions') && sql.includes("state='closed'")) { stored = { ...stored, state: 'closed', closure_receipt_id: args[1] }; return result([stored]) }
    if (sql.startsWith('INSERT INTO audit_events')) { settlementEvents.push('confirmation-reconciled'); return result([]) }
    if (sql.startsWith('UPDATE billing_source_founding_executions') && sql.includes("state='confirmed_held'")) { stored = { ...stored, state: 'confirmed_held' }; return result([stored]) }
    if (sql.startsWith('SELECT') && sql.includes('FROM billing_source_founding_executions')) return result(stored ? [stored] : [])
    if (sql.startsWith('SELECT') && sql.includes('FROM billing_source_subscriptions')) return result(source === 'billing_source' ? [subscription] : [])
    if (sql.startsWith('SELECT') && sql.includes('FROM entitlement_state')) return result([{ source }])
    if (sql.startsWith('SELECT') && sql.includes('FROM shared_onboardings')) return result([onboarding])
    if (sql.startsWith('SELECT') && sql.includes('FROM shared_jobs')) return result([row])
    if (sql.startsWith('SELECT') && sql.includes('FROM shared_registry_bindings')) return result([target])
    if (sql.startsWith('UPDATE shared_onboardings')) { onboarding.stage = 'needs_intervention'; return result([]) }
    if (sql.includes('FROM customers')) return result([{ id: binding.control_tenant_id, enrollment_request_id: binding.request_id }])
    if (sql.startsWith('SELECT') && sql.includes('FROM tenants')) return result([{ status: 'active' }])
    if (sql.startsWith('UPDATE tenants')) return result([])
    throw Error(`unexpected query: ${sql}`)
  } }
  const pool = { connect: async () => {
    if (checkedOut) throw Error('second_pool_checkout')
    checkedOut = true
    return connection
  }, query: connection.query } as unknown as Pool
  return { pool, target, connection: connection as unknown as PoolClient, row, onboarding, subscription, queries,
    get stored() { return stored }, get transactionOpen() { return transactionOpen }, setSource(value: string) { source = value }, setNow(value: Date) { now = value },
    get deliveryLockHeld() { return deliveryLockHeld }, get checkedOut() { return checkedOut }, get deliveryBody() { return deliveryBody }, settlementEvents,
    failConfirmedRecord() { failConfirmedRecord = true },
    verify() { row.state = 'verified'; row.receipt = { status: 'verified', payloadDigest: row.payload_digest, attemptId: claim.attemptId } },
    seed(value: Record<string, any>) { stored = value },
  }
}

function executionBinding(f: ReturnType<typeof fixture>) {
  const digest = f.onboarding.founding_sha256
  if (!digest) throw Error('founding execution fixture requires its founding digest')
  return { ...binding, payload_digest: f.row.payload_digest, founding_digest: digest }
}

describe('durable founding execution admission', () => {
  it('recovers delivered source readback after a lost delivery reply without replaying an earlier publish', async () => {
    const f = fixture(), actions: string[] = []
    let state: implementation.FoundingExecutionState = 'issued'
    const source = { async foundingExecution(request: implementation.FoundingExecutionRequest) {
      actions.push(request.action)
      if (request.action === 'consume') state = 'consumed'
      if (request.action === 'publish') {
        if (state !== 'consumed' && state !== 'publishing') return { ok: false as const, reason: 'terminal' as const }
        state = 'publishing'
      }
      return { ok: true as const, binding: request.binding, grant, state }
    } }
    const proof = (await implementation.consumeFoundingExecution(f.pool, source, claim))!
    f.verify()
    await implementation.publishFoundingExecution(f.pool, source, proof)
    state = 'delivered' // The source committed delivery; its response never reached the control-plane record.
    const recovered = await implementation.publishFoundingExecution(f.pool, source, proof)
    expect(recovered.state).toBe('delivered')
    expect(actions).toEqual(['issue', 'consume', 'publish', 'status'])
    await implementation.requireFoundingExecutionPublication(f.connection, recovered, true)
  })

  it.each(['binding', 'grant', 'closing', 'cutoff'] as const)('refuses a resumed publication with changed %s status and returns no enabling permit', async change => {
    const f = fixture()
    const source = { async foundingExecution(request: implementation.FoundingExecutionRequest) {
      return { ok: true as const, binding: request.binding, grant, state: (request.action === 'issue' ? 'issued' : request.action === 'consume' ? 'consumed' : 'publishing') as implementation.FoundingExecutionState }
    } }
    const proof = (await implementation.consumeFoundingExecution(f.pool, source, claim))!
    f.verify()
    await implementation.publishFoundingExecution(f.pool, source, proof)
    const actions: string[] = []
    await expect(implementation.publishFoundingExecution(f.pool, { async foundingExecution(request) {
      actions.push(request.action)
      if (change === 'cutoff') f.setNow(new Date(grant.deadline_at))
      return { ok: true, binding: change === 'binding' ? { ...request.binding, fence: 3 } : request.binding,
        grant: change === 'grant' ? { ...grant, generation: 2 } : grant, state: change === 'closing' ? 'closing' : 'delivered' }
    } }, proof)).rejects.toThrow(change === 'cutoff' ? 'founding_execution_expired' : change === 'closing' ? 'founding_execution_source_changed' : 'invalid_body')
    expect(actions).toEqual(['status'])
    expect(f.stored?.state).toBe('closing')
  })

  it('reconciles exact source success only to terminal denied knowledge, never admission or a delivery writeback', async () => {
    const f = fixture()
    const actualBinding = executionBinding(f)
    f.seed({ ...actualBinding, database_name: actualBinding.database, ...grant, deadline_at: new Date(grant.deadline_at), state: 'closing', closure_receipt_id: null })
    f.setNow(new Date('2100-01-01T00:00:00Z'))
    const actions: string[] = []
    const source = { async foundingExecution(request: any) {
      expect(f.transactionOpen || f.checkedOut).toBe(false)
      actions.push(request.action)
      return { ok: true as const, binding: request.binding, grant, state: 'confirmed' as const }
    } }
    expect(await implementation.reconcileFoundingConfirmationHeld(f.pool, source, { binding: actualBinding, grant })).toBe(true)
    expect(actions).toEqual(['status'])
    expect(f.stored?.state).toBe('confirmed_held')
    expect(f.settlementEvents).toEqual(['confirmation-reconciled'])
    expect(f.deliveryBody).toEqual({ state: 'pending' })
    await expect(implementation.requireFoundingRegistryPublication(f.connection, binding.control_tenant_id)).rejects.toThrow('founding_execution_closing')
    await expect(implementation.markFoundingExecutionClosing(f.pool, { binding: actualBinding, grant })).rejects.toThrow('founding_execution_confirmed')
  })

  it('does not record source-confirmed knowledge without exact durable disabled route identity', async () => {
    const f = fixture()
    const actualBinding = executionBinding(f)
    f.seed({ ...actualBinding, database_name: actualBinding.database, ...grant, deadline_at: new Date(grant.deadline_at), state: 'closing', closure_receipt_id: null })
    f.target.enabled = true
    const source = { async foundingExecution(request: any) { return { ok: true as const, binding: request.binding, grant, state: 'confirmed' as const } } }
    await expect(implementation.reconcileFoundingConfirmationHeld(f.pool, source, { binding: actualBinding, grant })).rejects.toThrow('founding_execution_route_enabled')
    expect(f.stored?.state).toBe('closing')
    expect(f.settlementEvents).toEqual([])
  })

  it.each(['delivered', 'closing', 'closed'] as const)('never treats source %s as proof of original success', async state => {
    const f = fixture()
    const actualBinding = executionBinding(f)
    f.seed({ ...actualBinding, database_name: actualBinding.database, ...grant, deadline_at: new Date(grant.deadline_at), state: 'closing', closure_receipt_id: null })
    expect(await implementation.reconcileFoundingConfirmationHeld(f.pool, { async foundingExecution(request) {
      return { ok: true, binding: request.binding, grant, state }
    } }, { binding: actualBinding, grant })).toBe(false)
    expect(f.stored?.state).toBe('closing')
    expect(f.settlementEvents).toEqual([])
  })

  it('refuses a confirmed status for a different generation before any durable settlement', async () => {
    const f = fixture()
    await expect(implementation.reconcileFoundingConfirmationHeld(f.pool, { async foundingExecution(request) {
      return { ok: true, binding: request.binding, grant: { ...grant, generation: 2 }, state: 'confirmed' }
    } }, { binding, grant })).rejects.toThrow('invalid_body')
    expect(f.queries).toEqual([])
  })

  it('recovers a lost confirm response by exact status after the cutoff without a second effect or closing revival', async () => {
    const f = fixture()
    let sourceState = 'issued', lost = false
    const actions: string[] = []
    const source = { async foundingExecution(request: any) {
      expect(f.transactionOpen || f.deliveryLockHeld || f.checkedOut).toBe(false)
      actions.push(request.action)
      sourceState = ({ issue: 'issued', consume: 'consumed', publish: 'publishing', deliver: 'delivered', confirm: 'confirmed' } as Record<string,string>)[request.action] ?? sourceState
      if (request.action === 'confirm' && !lost) { lost = true; f.setNow(new Date(grant.deadline_at)); throw Error('timeout') }
      return { ok: true as const, binding: request.binding, grant, state: sourceState as implementation.FoundingExecutionState }
    } }
    const proof = (await implementation.consumeFoundingExecution(f.pool, source, claim))!; f.verify()
    await implementation.publishFoundingExecution(f.pool, source, proof)
    await implementation.completeFoundingExecution(f.pool, source, proof, 'https://a.example.test')
    f.onboarding.stage = 'active'; f.onboarding.founding = null as unknown as typeof founding
    f.target.enabled = true; f.target.registry_revision = 2
    expect(typeof implementation.confirmFoundingExecution).toBe('function')
    const confirmed = await implementation.confirmFoundingExecution(f.pool, source, proof)
    expect(confirmed.state).toBe('confirmed')
    await implementation.requireFoundingExecutionConfirmation(f.connection, confirmed)
    expect(actions).toEqual(['issue','consume','publish','deliver','status','confirm','status'])
    expect(f.stored?.state).toBe('confirmed')
    expect(f.deliveryBody).toEqual({ state: 'delivered', workspace_url: 'https://a.example.test' })
    expect(f.settlementEvents).toEqual(['lock','begin','confirm','held-delivery-replaced','delivery-queued','commit','unlock','release'])
    expect(f.deliveryLockHeld || f.transactionOpen || f.checkedOut).toBe(false)
    await expect(implementation.markFoundingExecutionClosing(f.pool, proof)).rejects.toThrow('founding_execution_confirmed')
  })

  it('rolls back and releases the delivery barrier when final confirmation cannot be stored', async () => {
    const f = fixture(), actions: string[] = []
    const source = { async foundingExecution(request: any) {
      expect(f.transactionOpen || f.deliveryLockHeld || f.checkedOut).toBe(false)
      actions.push(request.action)
      return { ok: true as const, binding: request.binding, grant,
        state: ({ issue: 'issued', consume: 'consumed', publish: 'publishing', deliver: 'delivered', status: 'delivered', confirm: 'confirmed' } as const)[request.action as 'issue'] }
    } }
    const proof = (await implementation.consumeFoundingExecution(f.pool, source, claim))!
    f.verify()
    await implementation.publishFoundingExecution(f.pool, source, proof)
    await implementation.completeFoundingExecution(f.pool, source, proof, 'https://a.example.test')
    f.onboarding.stage = 'active'; f.onboarding.founding = null as unknown as typeof founding
    f.target.enabled = true; f.target.registry_revision = 2
    f.failConfirmedRecord()
    await expect(implementation.confirmFoundingExecution(f.pool, source, proof)).rejects.toThrow('settlement_write_failed')
    expect(f.settlementEvents).toEqual(['lock','begin','confirm','rollback','unlock','release'])
    expect(f.deliveryLockHeld || f.transactionOpen || f.checkedOut).toBe(false)
    expect(f.deliveryBody).toEqual({ state: 'pending' })
    expect(f.stored?.state).toBe('closing')
    expect(actions).toEqual(['issue','consume','publish','deliver','status','confirm'])
  })

  it('persists the exact initial unmarked source attempt before requesting issue and consume outside locks', async () => {
    const f = fixture(), actions: string[] = []
    const proof = await implementation.consumeFoundingExecution(f.pool, { async foundingExecution(request) {
      expect(f.transactionOpen).toBe(false)
      expect(f.stored?.attempt_id).toBe(claim.attemptId)
      actions.push(request.action)
      return { ok: true, binding: request.binding, grant, state: request.action === 'issue' ? 'issued' : 'consumed' }
    } }, claim)
    expect(actions).toEqual(['issue', 'consume'])
    expect(proof).toMatchObject({ state: 'consumed', binding: { ...binding, payload_digest: f.row.payload_digest, founding_digest: f.onboarding.founding_sha256 }, grant })
    await expect(implementation.assertFoundingExecutionRetryAllowed(f.connection, claim.jobId)).rejects.toThrow('founding_execution_attempt_exists')
  })

  it('quarantines a lost issue reply and replays only its exact binding to recover an abort grant', async () => {
    const f = fixture()
    await expect(implementation.consumeFoundingExecution(f.pool, { async foundingExecution() { throw Error('timeout') } }, claim)).rejects.toThrow()
    expect(f.stored?.state).toBe('closing')
    expect(f.onboarding.stage).toBe('needs_intervention')
    const actions: string[] = [], savedAttempt = f.stored?.attempt_id
    const proof = await implementation.recoverFoundingExecutionForClosure(f.pool, { async foundingExecution(request) {
      expect(f.transactionOpen).toBe(false)
      expect(request.binding.attempt_id).toBe(savedAttempt)
      actions.push(request.action)
      return { ok: true, binding: request.binding, grant, state: request.action === 'issue' ? 'issued' : 'closing' }
    } }, claim.jobId)
    expect(actions).toEqual(['issue', 'abort'])
    expect(proof.grant).toEqual(grant)
    expect(f.stored?.state).toBe('closing')
    await expect(implementation.consumeFoundingExecution(f.pool, { async foundingExecution() { throw Error('must not send') } }, claim)).rejects.toThrow('founding_execution_closing')
  })

  it('refuses a missing source identity for founding payload but leaves an ordinary unmarked job ordinary', async () => {
    const f = fixture(); f.setSource('billing')
    await expect(implementation.beginFoundingExecution(f.pool, claim)).rejects.toThrow('founding_execution_identity')
    const { foundingSha256: _digest, ...ordinary } = f.row.payload
    f.row.payload = ordinary
    f.onboarding.founding_sha256 = undefined
    f.onboarding.founding = null as unknown as typeof founding
    expect(await implementation.beginFoundingExecution(f.pool, claim)).toBeUndefined()
  })

  it('requires current ephemeral publication authority and blocks exact-cutoff and changed generations', async () => {
    const f = fixture()
    const source = { async foundingExecution(request: any) { return { ok: true as const, binding: request.binding, grant, state: ({ issue: 'issued', consume: 'consumed', publish: 'publishing', deliver: 'delivered' } as const)[request.action as 'issue'] } } }
    const proof = (await implementation.consumeFoundingExecution(f.pool, source, claim))!
    f.verify()
    const permit = await implementation.publishFoundingExecution(f.pool, source, proof)
    await expect(implementation.requireFoundingExecutionPublication(f.connection, JSON.parse(JSON.stringify(permit)))).rejects.toThrow('founding_execution_unconfirmed')
    await expect(implementation.requireFoundingExecutionPublication(f.connection, permit)).resolves.toBeUndefined()
    f.row.fence = 3
    await expect(implementation.requireFoundingExecutionPublication(f.connection, permit)).rejects.toThrow('founding_execution_identity')
    f.row.fence = 2; f.setNow(new Date(grant.deadline_at))
    await expect(implementation.requireFoundingExecutionPublication(f.connection, permit)).rejects.toThrow('founding_execution_expired')
  })

  it('requires this generation source delivery and accepts durable abort after the deadline', async () => {
    const f = fixture()
    const source = { async foundingExecution(request: any) { return { ok: true as const, binding: request.binding, grant, state: ({ issue: 'issued', consume: 'consumed', publish: 'publishing', deliver: 'delivered', abort: 'closing', close: 'closed', status: 'closed' } as const)[request.action as 'issue'] } } }
    const proof = (await implementation.consumeFoundingExecution(f.pool, source, claim))!; f.verify()
    await implementation.publishFoundingExecution(f.pool, source, proof)
    const delivered = await implementation.completeFoundingExecution(f.pool, source, proof, 'https://a.example.test')
    await expect(implementation.requireFoundingExecutionPublication(f.connection, delivered, true)).resolves.toBeUndefined()
    f.setNow(new Date(grant.deadline_at))
    await implementation.markFoundingExecutionClosing(f.pool, proof)
    await implementation.closeFoundingExecution(f.pool, source, proof, { host_closed: true, route_disabled: true, receipt_id: '55555555-5555-4555-8555-555555555555' })
    expect(f.stored?.state).toBe('closed')
  })
})
