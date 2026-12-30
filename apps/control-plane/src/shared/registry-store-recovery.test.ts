import { access, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import { expect, it } from 'vitest'
import { hostOperatorActor, recoverRegistry } from './registry-store.js'
import { bindJob, businessKey, payloadDigest } from './provisioning.js'

const installationId = 'recovery-test'
const tenantId = '10000000-0000-4000-8000-000000000001'
const jobId = '20000000-0000-4000-8000-000000000001'
const denyAll = JSON.stringify({ schemaVersion: 1, snapshotRevision: 0, targets: [] })

/** The persisted boundary after an ordinary commercial provision was independently verified
 * and its route enabled, before the separate active-finalization transaction. No founding source. */
function fixture() {
  const payload = bindJob({ schemaVersion: 1, operation: 'provision', requestId: tenantId,
    binding: { tenantId: 'testenant', database: 'liwan_scratch_recovery', filestore: 'liwan_scratch_recovery', registryRevision: 1 },
    catalog: { version: 'v1', tier: 'core', sourceSha256: 'a'.repeat(64) },
    policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': null, 'storage.limit_mb': null } } })
  const owner = { issuer: `${installationId}:commercial-fulfillment`, actor_uid: 1 }
  const onboarding = { ...owner, request_id: tenantId, control_tenant_id: tenantId, job_id: jobId,
    job_digest: payloadDigest(payload), stage: 'activating', founding: null, founding_sha256: null,
    host: 'tenant.recovery.test', tenant_slug: payload.binding.tenantId, database_name: payload.binding.database }
  const job = { ...owner, id: jobId, control_tenant_id: tenantId, state: 'verified', payload,
    payload_digest: payloadDigest(payload), business_key: businessKey(payload),
    attempt_id: '30000000-0000-4000-8000-000000000001',
    journal: { schemaVersion: 1, job: payload, attemptId: '30000000-0000-4000-8000-000000000001', sequence: 3, stage: 'verified' },
    receipt: { schemaVersion: 1, operation: 'provision', binding: payload.binding,
      businessKey: businessKey(payload), payloadDigest: payloadDigest(payload),
      attemptId: '30000000-0000-4000-8000-000000000001', sequence: 3, status: 'verified' } }
  const binding = { control_tenant_id: tenantId, tenant_id: payload.binding.tenantId,
    host: onboarding.host, database_name: payload.binding.database, filestore: payload.binding.filestore,
    enabled: true, retired: false, registry_revision: 2 }
  const tenant = { id: tenantId, commercial_mode: 'saas', hosting_model: 'shared_managed', operations_enabled: true, status: 'provisioning' }
  const flags = { paid: true, linked: true, retiring: false, maintenance: false, revokeOnCommit: false }
  const queries: string[] = [], audits: unknown[][] = []
  const target = () => ({ tenantId: binding.tenant_id, host: binding.host, database: binding.database_name,
    filestore: binding.filestore, enabled: binding.enabled, retired: binding.retired, registryRevision: binding.registry_revision })
  const query = async (sql: string, values: unknown[] = []) => {
    queries.push(sql)
    const result = (rows: unknown[] = []) => ({ rows, rowCount: rows.length })
    if (sql === 'COMMIT' && flags.revokeOnCommit) flags.paid = false
    if (sql === 'BEGIN' || sql === 'COMMIT' || sql === 'ROLLBACK' || sql.includes('pg_advisory_')) return result()
    if (sql.startsWith('SELECT queued.id FROM shared_jobs queued')) return result(flags.paid && flags.linked ? [job] : [])
    if (sql.includes('FROM billing_source_subscriptions') || sql.includes('FROM entitlement_state') || sql.includes('FROM billing_source_founding_executions')) return result()
    if (sql.includes('FROM customers c JOIN subscriptions')) return result(flags.paid ? [{}] : [])
    if (sql.includes('FROM customers')) return result()
    if (sql.includes('FROM shared_jobs')) return result(values[0] === onboarding.job_id ? [job] : [])
    if (sql.includes('FROM shared_onboardings o JOIN shared_registry_bindings')) return result(binding.enabled && onboarding.stage !== 'active' ? [{ control_tenant_id: tenantId }] : [])
    if (sql.includes('FROM shared_onboardings')) return result([onboarding])
    if (sql.includes('FROM shared_registry_state')) return result([{ revision: 2 }])
    if (sql === 'SELECT control_tenant_id FROM shared_registry_bindings WHERE enabled=true ORDER BY control_tenant_id') return result(binding.enabled ? [{ control_tenant_id: tenantId }] : [])
    if (sql.includes('FROM shared_registry_bindings JOIN tenants')) return result([target()])
    if (sql.includes('FROM shared_registry_bindings')) return result(sql.includes('tenant_id AS') ? [target()] : [binding])
    if (sql.includes('FROM tenants')) return result(sql.includes('operations_enabled=true') && !tenant.operations_enabled ? [] : [tenant])
    if (sql.includes('FROM tenant_deletion_requests')) return result(flags.retiring ? [{}] : [])
    if (sql.includes('FROM workspace_maintenance')) return result(flags.maintenance ? [{}] : [])
    if (sql.startsWith('INSERT INTO audit_events')) { audits.push(values); return result() }
    throw Error('unexpected_sql:' + sql)
  }
  return { pool: { connect: async () => ({ query, release() {} }) } as unknown as Pool,
    onboarding, job, binding, tenant, flags, queries, audits, target }
}

it('republishes a verified paid commercial activation through the installation-bound host operator without a worker', async () => {
  const f = fixture(), dir = await mkdtemp(join(tmpdir(), 'liwan-commercial-recovery-')), path = join(dir, 'registry.json')
  await writeFile(path, denyAll)
  try {
    const recovered = await recoverRegistry(f.pool, path, hostOperatorActor(installationId), 'Recover interrupted commercial activation')
    expect(recovered).toEqual({ schemaVersion: 1, snapshotRevision: 2, targets: [f.target()] })
    expect(JSON.parse(await readFile(path, 'utf8'))).toEqual(recovered)
    expect(f.onboarding.stage).toBe('activating')
    expect(f.job.state).toBe('verified')
    expect(f.audits).toHaveLength(1)
    expect(f.audits[0]?.slice(0, 2)).toEqual(['operator', 'registry.recovery_requested'])
    await expect(access(`${path}.pending`)).rejects.toThrow()
  } finally { await rm(dir, { recursive: true, force: true }) }
})

it.each<[string, (f: ReturnType<typeof fixture>) => void]>([
  ['another installation', f => { f.onboarding.issuer = 'other:commercial-fulfillment'; f.job.issuer = f.onboarding.issuer }],
  ['another owner', f => { f.onboarding.actor_uid = 2; f.job.actor_uid = 2 }],
  ['an unrelated request', f => { f.onboarding.request_id = jobId }],
  ['an unrelated tenant', f => { f.job.control_tenant_id = jobId }],
  ['a different job owner', f => { f.job.issuer = 'other:commercial-fulfillment' }],
  ['an unverified job', f => { f.job.state = 'needs_intervention' }],
  ['a changed payload', f => { f.job.payload = { ...f.job.payload, requestId: jobId } }],
  ['a stale onboarding digest', f => { f.onboarding.job_digest = 'b'.repeat(64) }],
  ['a different receipt digest', f => { f.job.receipt.payloadDigest = 'b'.repeat(64) }],
  ['a different receipt attempt', f => { f.job.receipt.attemptId = jobId }],
  ['a quarantined journal', f => { f.job.journal.stage = 'needs_intervention' }],
  ['a different public host', f => { f.binding.host = 'other.recovery.test' }],
  ['a different database', f => { f.binding.database_name = 'other_database' }],
  ['a different filestore', f => { f.binding.filestore = 'other_database' }],
  ['a stale route revision', f => { f.binding.registry_revision = 4 }],
  ['a retired binding', f => { f.binding.retired = true }],
  ['a non-SaaS tenant', f => { f.tenant.commercial_mode = 'non_saas' }],
  ['a dedicated tenant', f => { f.tenant.hosting_model = 'dedicated_managed' }],
  ['disabled tenant operations', f => { f.tenant.operations_enabled = false }],
  ['a quarantined tenant', f => { f.tenant.status = 'needs_intervention' }],
  ['a quarantined onboarding', f => { f.onboarding.stage = 'needs_intervention' }],
  ['revoked commercial authority', f => { f.flags.paid = false }],
  ['an unlinked subscription', f => { f.flags.linked = false }],
])('keeps rebuilt routing closed for %s', async (_name, mutate) => {
  const f = fixture(), dir = await mkdtemp(join(tmpdir(), 'liwan-commercial-recovery-denied-')), path = join(dir, 'registry.json')
  mutate(f)
  await writeFile(path, denyAll)
  try {
    await expect(recoverRegistry(f.pool, path, hostOperatorActor(installationId), 'Reject invalid recovery')).rejects.toMatchObject({ code: expect.stringMatching(/shared_onboarding_(forbidden|readiness_required)/) })
    expect(await readFile(path, 'utf8')).toBe(denyAll)
    expect(f.audits).toEqual([])
    await expect(access(`${path}.pending`)).rejects.toThrow()
  } finally { await rm(dir, { recursive: true, force: true }) }
})

it.each(['payload-and-journal', 'journal-only'])('refuses orphaned founding evidence in %s despite otherwise matching commercial proof', async evidence => {
  const f = fixture(), dir = await mkdtemp(join(tmpdir(), 'liwan-commercial-recovery-founding-')), path = join(dir, 'registry.json')
  const foundingJob = bindJob({ ...f.job.payload, foundingSha256: 'c'.repeat(64) })
  f.job.journal.job = foundingJob
  if (evidence === 'payload-and-journal') {
    f.job.payload = foundingJob
    // Keep all digest-bound evidence consistent: refusal must be about the orphaned
    // founding authority, not an incidental payload/onboarding/receipt mismatch.
    f.job.payload_digest = payloadDigest(foundingJob)
    f.onboarding.job_digest = f.job.payload_digest
    f.job.receipt.payloadDigest = f.job.payload_digest
    f.job.business_key = businessKey(foundingJob)
    f.job.receipt.businessKey = f.job.business_key
  }
  await writeFile(path, denyAll)
  try {
    await expect(recoverRegistry(f.pool, path, hostOperatorActor(installationId), 'Reject inconsistent founding evidence')).rejects.toMatchObject({ code: 'shared_onboarding_forbidden' })
    expect(await readFile(path, 'utf8')).toBe(denyAll)
    expect(f.audits).toEqual([])
    await expect(access(`${path}.pending`)).rejects.toThrow()
  } finally { await rm(dir, { recursive: true, force: true }) }
})

it.each([
  ['missing installation', () => hostOperatorActor()],
  ['forged operator identity', () => ({ issuer: 'operator', actorUid: 0 })],
  ['forged commercial identity', () => ({ issuer: `${installationId}:commercial-fulfillment`, actorUid: 1 })],
])('does not infer recovery authority from %s', async (_name, actor) => {
  const f = fixture(), dir = await mkdtemp(join(tmpdir(), 'liwan-commercial-recovery-identity-')), path = join(dir, 'registry.json')
  await writeFile(path, denyAll)
  try {
    await expect(recoverRegistry(f.pool, path, actor(), 'Reject identity-only recovery')).rejects.toMatchObject({ status: 403 })
    expect(await readFile(path, 'utf8')).toBe(denyAll)
    expect(f.audits).toEqual([])
  } finally { await rm(dir, { recursive: true, force: true }) }
})

it('rechecks commercial authority in the final publication transaction and retains its barrier on revocation', async () => {
  const f = fixture(), dir = await mkdtemp(join(tmpdir(), 'liwan-commercial-recovery-revoked-')), path = join(dir, 'registry.json')
  f.flags.revokeOnCommit = true
  await writeFile(path, denyAll)
  try {
    await expect(recoverRegistry(f.pool, path, hostOperatorActor(installationId), 'Authority lost after snapshot')).rejects.toMatchObject({ code: 'shared_onboarding_forbidden' })
    expect(await readFile(path, 'utf8')).toBe(denyAll)
    await access(`${path}.pending`)
  } finally { await rm(dir, { recursive: true, force: true }) }
})

it.each(['retiring', 'maintenance'] as const)('retains the existing %s refusal', async blocker => {
  const f = fixture(), dir = await mkdtemp(join(tmpdir(), 'liwan-commercial-recovery-blocked-')), path = join(dir, 'registry.json')
  f.flags[blocker] = true
  await writeFile(path, denyAll)
  try {
    await expect(recoverRegistry(f.pool, path, hostOperatorActor(installationId), 'Reject lifecycle blocker')).rejects.toMatchObject({ code: blocker === 'retiring' ? 'tenant_retiring' : 'workspace_maintenance_open' })
    expect(await readFile(path, 'utf8')).toBe(denyAll)
  } finally { await rm(dir, { recursive: true, force: true }) }
})
