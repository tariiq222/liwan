import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { snapshotOf } from '../../billing-source/__tests__/support.js'
import { transaction } from '../../db.js'
import { declareWriter } from '../../entitlements/source.js'
import { insertRelease, markApplied } from '../../entitlements/store.js'

const DIGEST = 'a'.repeat(64)
let lastSubscription = 0
/** An id no other suite of this database uses. */
const nextSubscription = () => (lastSubscription = Math.max(lastSubscription + 1, Date.now() * 1000 + Math.floor(Math.random() * 1000)))

export type FoundedOptions = {
  /** The onboarding's stage; its payload is there until `active`, as the database demands. */
  stage?: 'reserved' | 'queued' | 'verifying' | 'activating' | 'active' | 'needs_intervention'
  status?: 'founding' | 'active' | 'suspended' | 'ended'
  /** The first release is applied. */
  delivered?: boolean
  /** The onboarding was created this long ago. */
  ageMinutes?: number
}

/** The first release of the workspace, applied. */
export async function deliverFirstRelease(pool: Pool, tenant: string): Promise<void> {
  const id = randomUUID()
  await transaction(pool, async client => {
    await insertRelease(client, { id, tenantId: tenant, source: 'billing_source', revisionId: randomUUID(), entitlement: { modules: [], features: {}, digest: DIGEST, compiler_version: 1 } })
    await markApplied(client, id)
  })
}

/** What a founding leaves for a workspace whose tenant, customer and route exist: the state row, the onboarding with its frozen administrator and the
 *  bound subscription. The snapshot names another administrator: the source changed it after the reservation. */
export async function foundedRows(pool: Pool, workspace: { tenant: string; slug: string; database: string; host: string; login: string }, options: FoundedOptions = {}) {
  const stage = options.stage ?? 'active', subscription = nextSubscription()
  await transaction(pool, async client => {
    await declareWriter(client, 'billing_source')
    await client.query("INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,'billing_source')", [workspace.tenant])
  })
  await pool.query(`INSERT INTO shared_onboardings(request_id,control_tenant_id,issuer,actor_uid,request_digest,admin_name,admin_login,host,tenant_slug,database_name,stage,founding,founding_sha256,created_at)
    VALUES($1,$1,'founded-test',7,$2,'Frozen Manager',$3,$4,$5,$6,$7,$8,$2,now() - make_interval(mins => $9))`,
  [workspace.tenant, DIGEST, workspace.login, workspace.host, workspace.slug, workspace.database, stage,
    stage === 'active' ? null : JSON.stringify({ supportAccount: { name: 'Support', login: 'support@liwan.test' }, profile: { phone: '+966500000777' } }), options.ageMinutes ?? 0])
  const snapshot = snapshotOf({ id: subscription, status: options.status ?? 'active', admin: { name: 'Newer Manager', login: `newer-${workspace.login}` } })
  await pool.query(`INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,founding_mode,control_tenant_id,bound_at) VALUES($1,$2,$3::jsonb,'pull','auto',$4,now())`,
    [subscription, snapshot.revision, JSON.stringify(snapshot), workspace.tenant])
  if (options.delivered) await deliverFirstRelease(pool, workspace.tenant)
  return { subscription, snapshot }
}

/** A customer whose workspace a Liwan subscription founded. It has no billing subscription. */
export async function foundedWorkspace(pool: Pool, name: string, options: FoundedOptions = {}) {
  const customer = randomUUID(), tenant = randomUUID(), slug = `t${tenant.replaceAll('-', '')}`
  const workspace = { tenant, slug, database: `liwan_scratch_${slug.slice(1)}`, host: `${slug}.founded.test`, login: `${slug}@example.test` }
  await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,$2,'saas','shared_managed',$3,true,'active')", [tenant, name, slug])
  await pool.query("INSERT INTO customers(id,name,tenant_id,admin_name,admin_login,enrollment_request_id,created_at) VALUES($1,$2,$3,'Frozen Manager',$4,$3,now() - interval '2 days')", [customer, name, tenant, workspace.login])
  await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$4,$4,true,1)', [tenant, slug, workspace.host, workspace.database])
  return { customer, ...workspace, ...await foundedRows(pool, workspace, options) }
}

/** A stored subscription the team has not bound: nothing but the operator's command may touch its row. */
export async function byHandSubscription(pool: Pool): Promise<{ subscription: number; row: () => Promise<unknown> }> {
  const subscription = nextSubscription(), snapshot = snapshotOf({ id: subscription, status: 'active' })
  await pool.query("INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin) VALUES($1,$2,$3::jsonb,'pull')", [subscription, snapshot.revision, JSON.stringify(snapshot)])
  return { subscription, row: async () => (await pool.query('SELECT to_jsonb(s) AS row FROM billing_source_subscriptions s WHERE subscription_id=$1', [subscription])).rows[0].row }
}
