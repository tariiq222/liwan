import { z } from 'zod'
import type { Pool } from 'pg'
import { CommercialHttpError } from './lifecycle.js'
import { cancelledFirstOrderSql, getSubscription, latestUnresolvedOrderSql, subscriptionView, subscriptionViewColumnsSql, subscriptionViewJoinsSql } from './subscriptions.js'

/** The customer still has to be set up in billing, over the customer alias and the subscription alias of its left join: it is flagged, or has no
 * subscription. Never a customer whose workspace another source feeds (the Liwan instance or the team): billing has nothing to set up there. */
export const needsSetupSql = (customer: string, subscription: string) => `((${customer}.commercial_setup_required OR ${subscription}.id IS NULL)
  AND NOT EXISTS (SELECT 1 FROM entitlement_state fed WHERE fed.control_tenant_id=${customer}.tenant_id AND fed.source<>'billing'))`

// Match subscriptionDisplayState, using the same latest unresolved order as
// getSubscription; a customer another source feeds without a subscription here has no state. Filter/count in SQL before slicing; hydrate only this page.
const statesSql = `WITH customer_states AS (
  SELECT c.*, CASE
    WHEN ${needsSetupSql('c', 's')} THEN 'setup_required'
    WHEN s.id IS NULL THEN NULL
    WHEN o.fulfillment_state IN ('failed','needs_intervention') THEN 'failed'
    WHEN o.payment_state='awaiting_payment' THEN 'awaiting_payment'
    WHEN o.payment_state IN ('refund_pending','refunded') THEN 'failed'
    WHEN o.id IS NOT NULL THEN 'activating'
    WHEN s.state IN ('suspended','cancelled') THEN 'inactive'
    WHEN s.state='pending' AND ${cancelledFirstOrderSql('s')} THEN 'inactive'
    WHEN s.state='pending' AND s.applied_revision_id IS NULL THEN 'awaiting_payment'
    WHEN s.state='pending' OR s.applied_revision_id IS NULL THEN 'activating'
    ELSE 'active' END AS display_state
  FROM customers c
  LEFT JOIN subscriptions s ON s.customer_id=c.id
  LEFT JOIN LATERAL (${latestUnresolvedOrderSql('s.id')}) o ON true
  WHERE ($1='' OR strpos(lower(c.name),lower($1))>0)
    AND ($3::uuid IS NULL OR c.tenant_id=$3::uuid)
), filtered AS (SELECT * FROM customer_states WHERE ($2::text IS NULL OR display_state=$2))`

function integer(url: URL, field: string, fallback: number, min: number, max: number): number {
  const raw = url.searchParams.get(field)
  if (raw === null) return fallback
  if (!/^\d+$/.test(raw) || !Number.isSafeInteger(Number(raw)) || Number(raw) < min || Number(raw) > max)
    throw new CommercialHttpError('invalid', 422, field)
  return Number(raw)
}

export async function customerView(pool: Pool, customer: Record<string, any>) {
  const subscription = await getSubscription(pool, customer.id).catch(e => {
    if (e instanceof CommercialHttpError && e.status === 404) return null
    throw e
  })
  return { ...customer, subscription }
}

export async function listCustomers(pool: Pool, url: URL) {
  const limit = integer(url, 'limit', 200, 1, 200)
  const offset = integer(url, 'offset', 0, 0, Number.MAX_SAFE_INTEGER)
  const q = (url.searchParams.get('q') ?? '').trim()
  if (q.length > 200) throw new CommercialHttpError('invalid', 422, 'q')
  const state = url.searchParams.get('state')
  if (state !== null && !['awaiting_payment','activating','active','failed','inactive','setup_required'].includes(state))
    throw new CommercialHttpError('invalid', 422, 'state')
  const tenantId = url.searchParams.get('tenant_id')
  if (tenantId !== null && !z.uuid().safeParse(tenantId).success) throw new CommercialHttpError('invalid', 422, 'tenant_id')
  // Count and page share one statement/snapshot; an empty page still has a total.
  const { rows } = await pool.query(`${statesSql},
    page AS (SELECT * FROM filtered ORDER BY created_at DESC,id LIMIT $4 OFFSET $5)
    SELECT counts.total, to_jsonb(p) AS customer,
      ${subscriptionViewColumnsSql}
    FROM (SELECT count(*)::int AS total FROM filtered) counts
    LEFT JOIN page p ON true
    LEFT JOIN subscriptions s ON s.customer_id=p.id
    ${subscriptionViewJoinsSql}
    ORDER BY p.created_at DESC,p.id`, [q, state, tenantId, limit, offset])
  const items = rows.filter(row => row.customer !== null).map(row => ({
    ...row.customer,
    subscription: row.id === null ? null : subscriptionView(row),
  }))
  return { items, total: rows[0].total as number }
}
