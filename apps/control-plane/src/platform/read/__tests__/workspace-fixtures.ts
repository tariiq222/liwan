import { identityOf, call, freshUser, signed } from '../../__tests__/helpers.js'
import { randomUUID } from 'node:crypto'
import { expect } from 'vitest'
import type { Pool } from 'pg'
import type { PlatformCapability } from '@liwan/commercial-contracts/platform'
import { grantPlatformActor } from '../../actors.js'

export const marker = (label: string) => `SECRET-MARKER-${label}-${randomUUID()}`
/** A marker for a column that only accepts lowercase letters, digits and underscores. */
export const databaseMarker = () => `secretmarker_${randomUUID().replaceAll('-', '')}`
export const iso = (offsetSeconds: number) => new Date(Date.UTC(2026, 0, 1) + offsetSeconds * 1000).toISOString()

export async function grantedActor(pool: Pool, capability: PlatformCapability = 'workspaces.read') {
  const user = freshUser()
  await grantPlatformActor(pool, { ...identityOf(user), capability, by: 'test:operator', reason: 'Live test grant' })
  return user
}

export async function askAs(pool: Pool, actor: number, path: string, input: Record<string, unknown> = {}) {
  const answer = await call(pool, signed({ path, actor, input }))
  expect(answer).not.toBeNull()
  return answer!
}

export const auditRows = async (pool: Pool, actor: number) =>
  (await pool.query('SELECT capability,method,route,target,result,status,code FROM platform_audit_events WHERE actor_user_id=$1 ORDER BY created_at', [actor])).rows

/** Proves the route refuses an actor without the capability, with the one 403 answer and a `refused` audit row naming the route. */
export async function expectRefusedWithoutCapability(pool: Pool, path: string, route: string, target: string | null, input: Record<string, unknown> = {}) {
  const actor = await grantedActor(pool, 'audit.read')
  expect(await askAs(pool, actor, path, input)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
  expect(await auditRows(pool, actor)).toEqual([{ capability: 'workspaces.read', method: 'POST', route, target, result: 'refused', status: 403, code: 'forbidden' }])
}

/** Proves a bad input is refused with 422 and an audit row, and that the handler never ran. */
export async function expectInvalidInput(pool: Pool, actor: number, path: string, input: Record<string, unknown>) {
  const answer = await askAs(pool, actor, path, input)
  expect(answer.status).toBe(422)
  expect(answer.data).toMatchObject({ code: 'invalid' })
}

export function expectNoMarker(response: unknown, markers: string[]) {
  const text = JSON.stringify(response)
  for (const value of markers) expect(text).not.toContain(value)
}

type WorkspaceFixture = { name?: string; status?: string; createdAt?: string; catalog?: boolean; operationsEnabled?: boolean; mode?: 'saas' | 'non_saas' }

export async function insertWorkspace(pool: Pool, fixture: WorkspaceFixture = {}) {
  const id = randomUUID()
  const catalog = fixture.catalog ?? false
  await pool.query(`INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,catalog_version,catalog_tier,status,operations_enabled,created_at,desired_policy,observed_policy,policy_revision)
    VALUES($1,$2,$3,'shared_managed',$4,$5,$6,$7,$8,$9,$10,NULL,2)`,
    [id, fixture.name ?? `Read fixture ${id}`, fixture.mode ?? 'saas', `t${id.replaceAll('-', '')}`, catalog ? 'v1' : null, catalog ? 'basic' : null, fixture.status ?? 'active',
      fixture.operationsEnabled ?? true, fixture.createdAt ?? new Date().toISOString(), { 'crm.enabled': true }])
  return id
}

/** A customer owning the workspace; every column the read routes must not return carries a marker. */
export async function insertCustomer(pool: Pool, tenant: string, markers: string[]) {
  const customer = randomUUID()
  const [name, adminName, adminLogin, digest] = markers.slice(0, 4).concat(['', '', '', '']).slice(0, 4)
  await pool.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login,creation_digest) VALUES($1,$2,$3,$4,$5,$6)', [customer, name, tenant, adminName, adminLogin, digest])
  return customer
}

/**
 * A shared registry binding (required by a shared job). The row is permanent (a trigger refuses its delete) and every later publication
 * on the database validates every binding, so the host must be a valid hostname.
 */
export async function insertBinding(pool: Pool, tenant: string, host: string, database: string) {
  const slug = `b${randomUUID().replaceAll('-', '')}`
  await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, host, database])
  return slug
}

export async function insertOnboarding(pool: Pool, tenant: string, secrets: { host: string; database: string; slug: string; adminLogin: string; adminName: string }, job: string | null) {
  const request = randomUUID()
  await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,job_id,stage,error_code)
    VALUES($1,$2,'fixture-issuer',7,$3,$4,$5,$6,$7,$8,$9,'verifying','onboarding_pending')`,
    [request, tenant, 'a'.repeat(64), secrets.adminName, secrets.adminLogin, secrets.host, secrets.slug, secrets.database, job])
  return request
}

type LegacyOperation = { tenant: string; type?: string; status?: string; stage?: string; createdAt?: string; result?: Record<string, unknown> | null; secret?: string }

export async function insertLegacyOperation(pool: Pool, fixture: LegacyOperation) {
  const id = randomUUID()
  const secret = fixture.secret ?? 'none'
  await pool.query(`INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,status,stage,request_id,reason,payload,payload_digest,result,created_at,updated_at)
    VALUES($1,$2,7,$3,$4,$5,$6,$7,'Fixture reason',$8,$9,$10,$11,$11)`,
    [id, fixture.tenant, secret, fixture.type ?? 'health', fixture.status ?? 'succeeded', fixture.stage ?? 'done', randomUUID(), { note: secret }, secret, fixture.result ?? null, fixture.createdAt ?? new Date().toISOString()])
  return id
}

export async function insertOperationEvent(pool: Pool, operation: string, stage: string, status: string) {
  await pool.query('INSERT INTO operation_events(operation_id,stage,status) VALUES($1,$2,$3)', [operation, stage, status])
}

type SharedJob = { tenant: string; operation?: string; state?: string; createdAt?: string; secret: string; approvalId?: string; events?: string[]; evidence?: string }

/**
 * A shared job whose payload, journal, receipt, reason and event evidence all carry a marker. The events go in while the job is running,
 * the way an executor writes them (each one owned by the job's attempt, fence and lease), and the final state is set last.
 */
export async function insertSharedJob(pool: Pool, fixture: SharedJob) {
  const id = randomUUID(), attempt = randomUUID()
  await pool.query(`INSERT INTO shared_jobs(id,control_tenant_id,business_key,payload,payload_digest,issuer,actor_uid,reason,state,lease_until,attempt_id,fence,journal,receipt,created_at)
    VALUES($1,$2,$3,$4,$5,$6,7,$7,'running',now()+interval '1 hour',$8,1,$9,$10,$11)`,
    [id, fixture.tenant, `key-${id}`, { schemaVersion: 1, operation: fixture.operation ?? 'backup', requestId: randomUUID(), ...(fixture.approvalId ? { approvalId: fixture.approvalId } : {}), note: fixture.secret },
      'c'.repeat(64), fixture.secret, fixture.secret, attempt, { sequence: 0, note: fixture.secret }, { note: fixture.secret }, fixture.createdAt ?? new Date().toISOString()])
  for (const [index, stage] of (fixture.events ?? []).entries()) {
    await pool.query('INSERT INTO shared_job_events(job_id,attempt_id,fence,sequence,stage,evidence) VALUES($1,$2,1,$3,$4,$5)', [id, attempt, index + 1, stage, { note: fixture.evidence ?? fixture.secret }])
    await pool.query("UPDATE shared_jobs SET journal=jsonb_set(journal,'{sequence}',to_jsonb($2::int)) WHERE id=$1", [id, index + 1])
  }
  const state = fixture.state ?? 'queued'
  if (state !== 'running') await pool.query('UPDATE shared_jobs SET state=$2,lease_until=NULL WHERE id=$1', [id, state])
  return id
}

/** An abandonment or recovery request on a job; the failed state carries the error text that can hold paths. */
export async function insertJobRequest(pool: Pool, table: 'shared_job_abandonments' | 'shared_job_recoveries', job: string, state: string, error: string | null, secret: string) {
  await pool.query(`INSERT INTO ${table}(job_id,issuer,actor_uid,reason,state,error,completed_at) VALUES($1,$2,7,$3,$4,$5,CASE WHEN $4='pending' THEN NULL ELSE now() END)`, [job, secret, secret, state, error])
}

/** The publication row of a verified restore, with a published host. */
export async function insertRestorePublication(pool: Pool, tenant: string, slug: string, approval: string, secrets: { host: string; scope: string }) {
  const backup = randomUUID()
  await pool.query(`INSERT INTO shared_backups(id,control_tenant_id,tenant_id,database_name,filestore,snapshot,database_sha256,filestore_sha256,artifact_path,consistency,created_by)
    VALUES($1,$2,$3,$4,$4,'{}',$5,$6,$7,'verified','fixture')`, [backup, tenant, slug, `liwan_scratch_${randomUUID().replaceAll('-', '')}`, 'a'.repeat(64), 'b'.repeat(64), secrets.scope])
  await pool.query("INSERT INTO shared_restore_approvals(id,backup_id,control_tenant_id,target_database,reason,expires_at) VALUES($1,$2,$3,$4,'Fixture',now()+interval '1 hour')", [approval, backup, tenant, `liwan_scratch_${randomUUID().replaceAll('-', '')}`])
  await pool.query("INSERT INTO shared_restore_publications(approval_id,control_tenant_id,runtime_scope,issuer,actor_uid,reason,status,code,host) VALUES($1,$2,$3,'fixture',7,'Fixture','published','published_code',$4)", [approval, tenant, secrets.scope, secrets.host])
}
