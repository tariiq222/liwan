import { randomUUID } from 'node:crypto'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Pool } from 'pg'
import { enqueueSharedJob } from '../../shared/job-store.js'
import { expireSharedLeases } from '../../shared/job-worker.js'
import { bindJob, businessKey, payloadDigest } from '../../shared/provisioning.js'
import { publishRegistryMutation, type RegistryActor } from '../../shared/registry-store.js'

/** A saas tenant with operations enabled and a published registry binding: the one a shared job can be queued for. */
export async function sharedTenantWithBinding(pool: Pool, actor: RegistryActor, label: string): Promise<string> {
  const tenant = randomUUID()
  await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,operations_enabled) VALUES ($1,$2,'saas','shared_managed',$3,'live-v1','core',true)", [tenant, `${label} tenant`, `${label}-gate-${tenant.slice(0, 8)}`])
  const revision = Number((await pool.query('SELECT revision FROM shared_registry_state')).rows[0].revision)
  const database = `${label}_gate_${tenant.slice(0, 8)}`
  await publishRegistryMutation(pool, join(await mkdtemp(join(tmpdir(), `liwan-${label}-`)), 'registry.json'), actor,
    { controlTenantId: tenant, expectedSnapshotRevision: revision, target: { host: `${tenant.slice(0, 8)}.live-gate.invalid`, tenantId: `${label}_${tenant.slice(0, 8)}`, database, filestore: database, enabled: true, registryRevision: 1 }, reason: `Publish ${label} tenant` })
  return tenant
}

/** A backup job whose worker died mid-run: its lease expired, so the dispatcher quarantined it in needs_intervention. */
export async function stuckBackupJob(pool: Pool, tenant: string, actor: RegistryActor): Promise<string> {
  const id = (await enqueueSharedJob(pool, tenant, actor, { schemaVersion: 1, operation: 'backup', requestId: randomUUID() }, 'Crashing backup')).id
  const payload = (await pool.query('SELECT payload FROM shared_jobs WHERE id=$1', [id])).rows[0].payload
  const attempt = randomUUID()
  await pool.query("UPDATE shared_jobs SET state='running',attempt_id=$1,fence=1,lease_until=clock_timestamp()+interval '120 seconds' WHERE id=$2 AND state='queued'", [attempt, id])
  await pool.query("INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,1,1,'prepared','{\"state\":\"absent\"}'::jsonb)", [id, attempt])
  await pool.query('UPDATE shared_jobs SET journal=$1 WHERE id=$2 AND attempt_id=$3', [{ schemaVersion: 1, job: payload, attemptId: attempt, sequence: 1, stage: 'prepared' }, id, attempt])
  await pool.query("UPDATE shared_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", [id])
  await expireSharedLeases(pool)
  return id
}

/** A provision that failed half-way: `vendor` published its disabled binding, and `owner` is the actor its onboarding and its job were queued for. */
export async function stuckProvisionJob(pool: Pool, vendor: RegistryActor, owner: RegistryActor): Promise<{ id: string; attempt: string }> {
  const tenant = randomUUID(), id = randomUUID(), attempt = randomUUID(), hex = tenant.replaceAll('-', ''), host = `p${hex.slice(0, 12)}.live-gate.invalid`
  const binding = { tenantId: `t${hex}`, database: `liwan_scratch_${hex}`, filestore: `liwan_scratch_${hex}`, registryRevision: 1 }
  await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,operations_enabled,status) VALUES($1,'Stuck setup','saas','shared_managed',$2,'live-v1','core',true,'provisioning')", [tenant, `shared-${hex}`])
  const revision = Number((await pool.query('SELECT revision FROM shared_registry_state')).rows[0].revision)
  await publishRegistryMutation(pool, join(await mkdtemp(join(tmpdir(), 'liwan-stuck-provision-')), 'registry.json'), vendor,
    { controlTenantId: tenant, expectedSnapshotRevision: revision, target: { host, ...binding, enabled: false }, reason: 'Publish a stuck setup' })
  const job = bindJob({ schemaVersion: 1, requestId: tenant, operation: 'provision', binding, catalog: { version: 'live-v1', tier: 'core', sourceSha256: 'a'.repeat(64) },
    policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': 1, 'storage.limit_mb': 1 } } })
  await pool.query("INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,attempt_id,fence) VALUES($1,$2,$3,$4,$5,$6,$7,'Stuck setup','needs_intervention',$8,1)",
    [id, tenant, businessKey(job), job, payloadDigest(job), owner.issuer, owner.actorUid, attempt])
  await pool.query("INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,job_id,job_digest,stage) VALUES($1,$1,$2,$3,$4,'Admin','admin@example.test',$5,$6,$7,$8,$9,'queued')",
    [tenant, owner.issuer, owner.actorUid, 'b'.repeat(64), host, binding.tenantId, binding.database, id, payloadDigest(job)])
  return { id, attempt }
}
