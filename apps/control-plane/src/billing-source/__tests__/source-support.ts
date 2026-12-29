import type { Pool } from 'pg'
import { vi } from 'vitest'
import { SourceError, type SourceClient } from '../client.js'
import { snapshotOf } from './support.js'

/** A subscription row as the snapshot store leaves it, bound to the tenant when one is given. */
export async function seedSubscription(pool: Pool, input: { id: number; tenantId?: string; status?: 'founding' | 'active' | 'suspended' | 'ended'; lines?: { product_code: string; quantity: number; free_until: string | null; options?: string[]; limits?: Record<string, number> }[]; deliveryState?: 'pending' | 'delivered' | 'failed' }): Promise<void> {
  const snapshot = snapshotOf({ id: input.id, status: input.status ?? 'active', delivery_state: input.deliveryState ?? 'pending', ...(input.lines ? { lines: input.lines } : {}) })
  await pool.query(`INSERT INTO billing_source_subscriptions(subscription_id,revision,snapshot,origin,control_tenant_id,bound_at)
    VALUES($1,$2,$3::jsonb,'event',$4,CASE WHEN $4::uuid IS NULL THEN NULL ELSE now() END)`, [input.id, snapshot.revision, JSON.stringify(snapshot), input.tenantId ?? null])
}

/** A source client whose calls the test controls; they answer empty pages, `applied: true` and no logo until told otherwise. */
export function stubClient() {
  const client = {
    foundingExecution: vi.fn<SourceClient['foundingExecution']>(async () => { throw new SourceError('http_404') }),
    pullPage: vi.fn<SourceClient['pullPage']>(async () => ({ items: [], total: 0 })),
    pullPaidInvoices: vi.fn<SourceClient['pullPaidInvoices']>(async () => ({ items: [], total: 0 })),
    putDelivery: vi.fn<SourceClient['putDelivery']>(async () => true),
    putUsage: vi.fn<SourceClient['putUsage']>(async () => true),
    getLogo: vi.fn<SourceClient['getLogo']>(async () => { throw new SourceError('http_404') }),
    getFoundingRetryEligibility: vi.fn<SourceClient['getFoundingRetryEligibility']>(async () => { throw new SourceError('http_404') }),
  }
  return client satisfies SourceClient
}
