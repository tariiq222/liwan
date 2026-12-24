import type { PoolClient } from 'pg'
import { randomUUID } from 'node:crypto'
import { lockTenantJobs } from '../shared/job-store.js'

type Queryable = Pick<PoolClient, 'query'>
/**
 * The one source that feeds a tenant (`entitlement_state.source`): billing's engine, the Liwan instance
 * (`billing_source`) or the team (`manual`). The database refuses a release or a status write from any other writer.
 */
export type TenantSource = 'billing' | 'billing_source' | 'manual'

/** Only a tenant on the shared runtime is moved by this control plane's controls: any other is hosted, and so fed, elsewhere. */
export const onSharedRuntime = (hostingModel: string): boolean => hostingModel === 'shared_managed'

/**
 * Why nothing more is accepted here for a tenant whose route is disabled: it was handed over to its own host (`tenant-hosting`), or its route is off.
 * Undefined while the route is enabled, and for a tenant that never had one (the vendor registered it as dedicated). The hand-over holds the tenant's
 * row to its commit, so read this with that row locked, in a statement of its own.
 */
export async function disabledRouteRefusal(client: Queryable, tenantId: string): Promise<'tenant_hosted_elsewhere' | 'tenant_binding_unavailable' | undefined> {
  const tenant = (await client.query('SELECT t.hosting_model FROM tenants t JOIN shared_registry_bindings b ON b.control_tenant_id=t.id WHERE t.id=$1 AND NOT b.enabled', [tenantId])).rows[0]
  if (!tenant) return undefined
  return onSharedRuntime(tenant.hosting_model) ? 'tenant_binding_unavailable' : 'tenant_hosted_elsewhere'
}

/** The tenant's source, or undefined when it has no state row. A tenant without one is billing's. */
export async function sourceOf(client: Queryable, tenantId: string): Promise<TenantSource | undefined> {
  return (await client.query('SELECT source FROM entitlement_state WHERE control_tenant_id=$1', [tenantId])).rows[0]?.source
}

/**
 * Names the writer of the status writes that follow in this transaction (`liwan.entitlement_writer`, read by the
 * database guard). It is a guard against a writer's mistake, not a security boundary: every writer is control-plane code.
 * `switch` is the one writer that may change `source` itself; `operator` (the host CLI and the platform API) may only enter or leave a vendor suspension.
 */
export async function declareWriter(client: Queryable, writer: TenantSource | 'switch' | 'operator'): Promise<void> {
  await client.query("SELECT set_config('liwan.entitlement_writer',$1,true)", [writer])
}

/**
 * Moves a tenant to another source, the only way a source changes. Locks the tenant's unapplied releases, then its state
 * row. Refuses an unknown or ended tenant, a tenant hosted elsewhere, the same source, and a tenant with a job (AI pushes and on-demand backups aside) queued, running or in
 * intervention (the old source's delivery would race the new one). Revokes the old source's unapplied releases, declares
 * the writer `switch`, updates the source and records the change. Nothing returns to `billing` (the database refuses it).
 */
export async function switchSource(client: PoolClient, input: { tenantId: string; to: Exclude<TenantSource, 'billing'>; actor: string; reason: string }): Promise<void> {
  const { tenantId, to, actor, reason } = input
  await client.query('SELECT 1 FROM entitlement_releases WHERE control_tenant_id=$1 AND applied_at IS NULL FOR UPDATE', [tenantId])
  const state = (await client.query('SELECT source,status FROM entitlement_state WHERE control_tenant_id=$1 FOR UPDATE', [tenantId])).rows[0]
  if (!state) throw new Error('entitlement_state_missing')
  // Read after the lock, in a statement of its own: `tenant-hosting` holds the state row to its commit, so a hand-over that landed meanwhile is seen.
  const { hosting_model } = (await client.query('SELECT hosting_model FROM tenants WHERE id=$1', [tenantId])).rows[0]
  if (!onSharedRuntime(hosting_model)) throw new Error('tenant_hosted_elsewhere')
  if (state.status === 'ended') throw new Error('entitlement_source_switch_refused')
  if (state.source === to) throw new Error('entitlement_source_unchanged')
  await lockTenantJobs(client, tenantId)
  const busy = await client.query(`SELECT 1 FROM shared_jobs WHERE control_tenant_id=$1 AND state IN ('queued','running','needs_intervention')
    AND COALESCE(payload#>>'{authority,ai_push}','false')='false' AND payload->>'operation' IS DISTINCT FROM 'capture' LIMIT 1`, [tenantId])
  if (busy.rowCount) throw new Error('entitlement_source_switch_busy')
  await client.query('UPDATE entitlement_releases SET authorized=false WHERE control_tenant_id=$1 AND source=$2 AND applied_at IS NULL AND authorized', [tenantId, state.source])
  await declareWriter(client, 'switch')
  await client.query('UPDATE entitlement_state SET source=$2 WHERE control_tenant_id=$1', [tenantId, to])
  await client.query('INSERT INTO entitlement_source_switches(id,control_tenant_id,from_source,to_source,actor,reason) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), tenantId, state.source, to, actor, reason])
}
