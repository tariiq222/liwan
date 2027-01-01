import { randomUUID } from 'node:crypto'
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import { afterEach, expect, it, vi } from 'vitest'
import { createSourceClient } from '../billing-source/client.js'
import { recoverFoundingExecutionForClosure } from '../billing-source/founding-execution.js'
import { openEffectChannel } from './effect-channel.js'
import { createOdooAdapter } from './odoo-adapter.js'
import { bindJob, businessKey, payloadDigest } from './provisioning.js'

vi.mock('./effect-channel.js', async original => ({ ...await original<typeof import('./effect-channel.js')>(), openEffectChannel: vi.fn() }))
vi.mock('../billing-source/client.js', async original => ({ ...await original<typeof import('../billing-source/client.js')>(), createSourceClient: vi.fn() }))
const roots: string[] = []
afterEach(() => { vi.restoreAllMocks(); for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true }) })
function fixture() {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'liwan-cleaned-founding-'))); roots.push(root)
  for (const name of ['compose.yml', 'runtime.env']) writeFileSync(join(root, name), '')
  writeFileSync(join(root, 'config.json'), JSON.stringify({ schemaVersion: 1, projectName: 'liwan-saas-cleaned', composeFile: join(root, 'compose.yml'), envFile: join(root, 'runtime.env'), stateDir: root, domainSuffix: 'example.test' }))
  const id = randomUUID(), attempt = randomUUID()
  const job = bindJob({ schemaVersion: 1, operation: 'provision', requestId: id, binding: { tenantId: 'a', database: 'tenant_a', filestore: 'tenant_a', registryRevision: 1 },
    catalog: { version: 'v1', tier: 'core', sourceSha256: 'c'.repeat(64) }, policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': 1, 'storage.limit_mb': 1 } }, foundingSha256: 'b'.repeat(64) })
  const proof = { binding: { subscription_id: 41, source_revision: 3, job_id: id, request_id: id, control_tenant_id: id, attempt_id: attempt, fence: 2,
    payload_digest: payloadDigest(job), founding_digest: 'b'.repeat(64), database: 'tenant_a', filestore: 'tenant_a', host: 'a.example.test' },
    grant: { execution_id: randomUUID(), generation: 1, deadline_at: '2020-01-01T00:00:00Z' } }
  const execution = { ...proof.binding, database_name: 'tenant_a', ...proof.grant, state: 'delivered' }
  const onboarding = { admin_name: 'A', admin_login: 'a@example.test', name: 'Company', issuer: 'test:commercial-fulfillment', actor_uid: 1,
    request_id: id, control_tenant_id: id, job_id: id, job_digest: payloadDigest(job), founding_sha256: 'b'.repeat(64), founding: null, stage: 'active', host: proof.binding.host, source_owned: true,
    database_name: 'tenant_a', tenant_slug: 'a' }
  const row = { id, control_tenant_id: id, payload: job, payload_digest: payloadDigest(job), business_key: businessKey(job), state: 'verified', attempt_id: attempt, fence: 2,
    receipt: { status: 'verified', payloadDigest: payloadDigest(job), attemptId: attempt }, issuer: onboarding.issuer, actor_uid: 1 }
  const target = { enabled: true, retired: false, host: proof.binding.host, tenant_id: 'a', database_name: 'tenant_a', filestore: 'tenant_a', registry_revision: 2 }
  const result = (rows: unknown[] = []) => ({ rows, rowCount: rows.length })
  const connection = { release() {}, async query(sql: string, args: unknown[] = []) {
    if (sql.startsWith('UPDATE billing_source_founding_executions')) {
      if (sql.includes('execution_id=$2')) Object.assign(execution, { execution_id: args[1], generation: args[2], deadline_at: args[3] })
      else execution.state = 'closing'
      return result([execution])
    }
    if (sql.startsWith('UPDATE')) return result()
    if (sql.includes('FROM billing_source_founding_executions')) return result([execution])
    if (sql.includes('FROM shared_onboardings')) return result([onboarding])
    if (sql.includes('FROM shared_jobs')) return result([row])
    if (sql.includes('FROM shared_registry_bindings')) return result([target])
    if (sql.includes('FROM tenants')) return result([{ status: 'active' }])
    if (sql.includes('FROM entitlement_state')) return result([{ source: 'billing_source' }])
    if (sql.includes('FROM billing_source_subscriptions')) return result([{ subscription_id: 41, control_tenant_id: id, revision: 3, pull_seen_revision: 3, status: 'active', snapshot: { delivery_state: 'pending' } }])
    if (sql.includes('FROM customers')) return result([{ enrollment_request_id: id }])
    return result()
  } }
  const pool = { query: connection.query, connect: async () => connection } as unknown as Pool
  const source = { foundingExecution: vi.fn(async (request: any) => ({ ok: true, binding: request.binding, grant: proof.grant, state: request.action === 'issue' ? 'issued' : 'closing' })) }
  vi.mocked(createSourceClient).mockReturnValue(source as unknown as ReturnType<typeof createSourceClient>)
  const adapter = createOdooAdapter(pool, { sharedRuntimeConfigPath: join(root, 'config.json'), tenantRegistryPath: join(root, 'registry.json'), billingSource: { sourceUrl: 'https://source.example.test', key: 'test' } } as any, new AbortController().signal)
  return { adapter, pool, job, proof, execution, onboarding, row, target, source }
}

it('observes the original settled physical identity after personal payload cleanup, even after cutoff with new founding off', async () => {
  const f = fixture()
  vi.mocked(openEffectChannel).mockImplementation(input => {
    queueMicrotask(() => { input.onLine(JSON.stringify({ result: { state: 'present', verified: true, binding: f.job.binding, businessKey: businessKey(f.job), payloadDigest: payloadDigest(f.job) } })); input.onClose(0) })
    return { send() {}, stop() { input.onClose(null) } }
  })
  expect(await f.adapter.observe(f.job)).toMatchObject({ state: 'present', verified: true })
  const request = vi.mocked(openEffectChannel).mock.calls.at(-1)![0].request
  expect(request).toMatchObject({ action: 'observe', job: f.job, payloadDigest: payloadDigest(f.job), foundingExecution: f.proof, attemptId: f.proof.binding.attempt_id, fence: 2 })
  expect(request).not.toHaveProperty('founding')
  await expect(f.adapter.applyFenced({ job: f.job, jobId: f.proof.binding.job_id, attemptId: f.proof.binding.attempt_id, fence: 2, foundingExecution: f.proof, assertOwned: async () => {} })).rejects.toThrow()
})

it.each(['route', 'receipt', 'stage', 'digest'] as const)('refuses a cleaned observation with changed %s', async change => {
  const f = fixture(); vi.mocked(openEffectChannel).mockClear()
  if (change === 'route') f.target.enabled = false
  if (change === 'receipt') f.row.receipt.attemptId = randomUUID()
  if (change === 'stage') f.onboarding.stage = 'activating'
  if (change === 'digest') f.execution.founding_digest = 'd'.repeat(64)
  expect(await f.adapter.observe(f.job)).toEqual({ state: 'unknown' })
  expect(openEffectChannel).not.toHaveBeenCalled()
})

it('recovers only an exact grantless closure issue through the disabled production adapter and never admits a new issue or consume', async () => {
  const f = fixture(); f.execution.state = 'closing'; Object.assign(f.execution, { execution_id: null, generation: null, deadline_at: null })
  const proof = await recoverFoundingExecutionForClosure(f.pool, { foundingExecution: f.adapter.foundingExecution! }, f.proof.binding.job_id)
  expect(proof).toEqual(f.proof)
  expect(f.source.foundingExecution.mock.calls.map(([request]) => request.action)).toEqual(['issue', 'abort'])
  await expect(f.adapter.foundingExecution!({ action: 'issue', binding: { ...f.proof.binding, attempt_id: randomUUID() } })).rejects.toThrow('founding_execution_paused')
  await expect(f.adapter.foundingExecution!({ action: 'consume', ...f.proof })).rejects.toThrow('founding_execution_paused')
  f.execution.state = 'issuing'; Object.assign(f.execution, { execution_id: null, generation: null, deadline_at: null })
  await expect(f.adapter.foundingExecution!({ action: 'issue', binding: f.proof.binding })).rejects.toThrow('founding_execution_paused')
})
