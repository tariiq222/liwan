import type { Pool } from 'pg'
import type { UsageLine } from './client.js'
import type { BillingSourceMapping, Queryable } from './mapping.js'
import { reportUsage } from './writeback.js'

// The usage lines the Liwan instance shows next to each subscription (README section 8): for every line the mapping reads as users or
// storage, what the tenant uses from its newest usage snapshot and what its applied release allows.

/** The limit key of each mapped kind; the observation is keyed by the same names (commercial/usage-collector.ts). */
const LIMIT_KEY = { users: 'users.limit', storage: 'storage.limit_mb' } as const

const number = (value: unknown): number | undefined => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : undefined

/** The lines of one subscription, empty before its tenant has a fresh usage snapshot. */
export async function usageLinesOf(client: Queryable, subscriptionId: string, mapping: BillingSourceMapping): Promise<UsageLine[]> {
  const row = (await client.query(`SELECT s.snapshot->'lines' AS lines, u.metrics, r.entitlement->'features' AS features
    FROM billing_source_subscriptions s
    JOIN entitlement_state e ON e.control_tenant_id=s.control_tenant_id AND e.source='billing_source'
    LEFT JOIN entitlement_releases r ON r.id=e.applied_release_id
    LEFT JOIN LATERAL (SELECT metrics FROM usage_snapshots WHERE tenant_id=s.control_tenant_id AND freshness='fresh'
      ORDER BY observed_at DESC, id DESC LIMIT 1) u ON true
    WHERE s.subscription_id=$1`, [subscriptionId])).rows[0] as { lines: { product_code: string }[]; metrics: Record<string, unknown> | null; features: Record<string, unknown> | null } | undefined
  if (!row?.metrics) return []
  const lines: UsageLine[] = []
  for (const { product_code } of row.lines) {
    const product = Object.hasOwn(mapping.products, product_code) ? mapping.products[product_code]! : undefined
    if (product?.kind !== 'users' && product?.kind !== 'storage') continue
    const used = number(row.metrics[LIMIT_KEY[product.kind]])
    if (used === undefined) continue
    const limit = number(row.features?.[LIMIT_KEY[product.kind]])
    lines.push({ product_code, used, ...(limit === undefined ? {} : { limit }) })
  }
  return lines
}

/** Queues the usage of every subscription whose tenant this source feeds. Returns how many it looked at. */
export async function reportUsages(pool: Pool, mapping: BillingSourceMapping, options: { signal?: AbortSignal } = {}): Promise<number> {
  const rows = (await pool.query(`SELECT s.subscription_id::text AS id FROM billing_source_subscriptions s
    JOIN entitlement_state e ON e.control_tenant_id=s.control_tenant_id AND e.source='billing_source'
    WHERE s.status <> 'ended' ORDER BY s.subscription_id`)).rows as { id: string }[]
  for (const { id } of rows) {
    if (options.signal?.aborted) break
    const lines = await usageLinesOf(pool, id, mapping)
    if (lines.length) await reportUsage(pool, { subscriptionId: id, lines })
  }
  return rows.length
}
