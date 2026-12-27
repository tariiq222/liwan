import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { transaction } from '../../db.js'
import { declareWriter, type TenantSource } from '../../entitlements/source.js'
import { subscriptionSnapshotSchema, type SubscriptionSnapshot } from '../../events/catalogue.js'
import { fixture } from '../../events/__tests__/fixtures.js'
import { billingSourceMappingSchema, type BillingSourceContext, type BillingSourceMapping } from '../mapping.js'

export const MAPPING: BillingSourceMapping = billingSourceMappingSchema.parse({
  version: 1,
  base: { users: 3, storage_mb: 10240, extra_branches: 0 },
  platform_limits: {},
  products: {
    'APP-CRM': { kind: 'app', app: 'crm' },
    'APP-PEOPLE': { kind: 'app', app: 'people' },
    'APP-HELPDESK': { kind: 'app', app: 'appointments' },
    'SETUP-FEE': { kind: 'ignored' },
    'USERS-EXTRA': { kind: 'users', per_unit: 2 },
    'BRANCH-EXTRA': { kind: 'branches', per_unit: 1 },
    'STORAGE-10GB': { kind: 'storage', mb_per_unit: 10240 },
    'AI-CREDIT-100': { kind: 'ai_pack', units_per_unit: 100000 },
    'STORAGE-PACK-10GB': { kind: 'storage_pack', mb_per_unit: 10240 },
  },
})

/** For a fixture that creates a release of its own: no line of the shared database has an application, so only a feature removed from `core` can refuse it (`setup` of the commercial helpers ends the leftover rows). */
export const NO_PRODUCTS: BillingSourceMapping = { ...MAPPING, products: {} }

/** A valid snapshot: the created fixture with the given keys replaced. */
export function snapshotOf(over: Partial<SubscriptionSnapshot>): SubscriptionSnapshot {
  return subscriptionSnapshotSchema.parse({ ...fixture('subscription.created').event.data, ...over })
}

/** A workspace of the given source: tenant, registry binding and state row. */
export async function seedTenant(pool: Pool, source: TenantSource = 'billing_source'): Promise<string> {
  const id = randomUUID()
  const slug = `t${id.replaceAll('-', '').slice(0, 20)}`
  await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Billing source','saas','shared_managed',$2,true)", [id, `bs-${id}`])
  await pool.query('INSERT INTO shared_registry_bindings(control_tenant_id,tenant_id,host,database_name,filestore,enabled,registry_revision) VALUES($1,$2,$3,$2,$2,true,1)', [id, slug, `${slug}.example.test`])
  await transaction(pool, async client => {
    await declareWriter(client, source)
    await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [id, source])
  })
  return id
}

export const clockAt = (iso: string): BillingSourceContext['now'] => () => new Date(iso)

export const PULL_INTERVAL_MS = 300_000
