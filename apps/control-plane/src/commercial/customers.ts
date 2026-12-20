import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import type { Pool, PoolClient } from 'pg'
import { CommercialHttpError } from './lifecycle.js'
import { cancelledFirstOrderSql, getSubscription, latestUnresolvedOrderSql, subscriptionView, subscriptionViewColumnsSql, subscriptionViewJoinsSql } from './subscriptions.js'

// Match subscriptionDisplayState, using the same latest unresolved order as
// getSubscription. Filter/count in SQL before slicing; hydrate only this page.
const statesSql = `WITH customer_states AS (
  SELECT c.*, CASE
    WHEN c.commercial_setup_required OR s.id IS NULL THEN 'setup_required'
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

export type NewCustomer = { name: string; tenant_id?: string | null; admin_name?: string | null; admin_login?: string | null; creation_request_id?: string | null; creation_digest?: string | null }

/** The one insert of a customer row. A repeated `creation_request_id` creates nothing and returns null: the caller reads the original. */
export async function createCustomer(client: Pool | PoolClient, fields: NewCustomer): Promise<Record<string, any> | null> {
  const r = await client.query('INSERT INTO customers(id,name,tenant_id,admin_name,admin_login,creation_request_id,creation_digest) VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT (creation_request_id) DO NOTHING RETURNING *',
    [randomUUID(), fields.name, fields.tenant_id ?? null, fields.admin_name ?? null, fields.admin_login ?? null, fields.creation_request_id ?? null, fields.creation_digest ?? null])
  return r.rows[0] ?? null
}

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
  // Only a customer created by public sign-up has a claim row, so only it has an acceptance (the client address stays here).
  const accepted = (await pool.query<{ terms_version: string; accepted_at: Date }>(
    'SELECT terms_version,terms_accepted_at AS accepted_at FROM public_signup_trials WHERE customer_id=$1 AND terms_version IS NOT NULL', [customer.id])).rows[0]
  const signup_acceptance = accepted ? { terms_version: accepted.terms_version, accepted_at: accepted.accepted_at.toISOString() } : null
  return { ...customer, subscription, signup_acceptance }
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
    SELECT counts.total, to_jsonb(p) AS customer, signup.terms_version, signup.terms_accepted_at,
      ${subscriptionViewColumnsSql}
    FROM (SELECT count(*)::int AS total FROM filtered) counts
    LEFT JOIN page p ON true
    LEFT JOIN public_signup_trials signup ON signup.customer_id=p.id AND signup.terms_version IS NOT NULL
    LEFT JOIN subscriptions s ON s.customer_id=p.id
    ${subscriptionViewJoinsSql}
    ORDER BY p.created_at DESC,p.id`, [q, state, tenantId, limit, offset])
  const items = rows.filter(row => row.customer !== null).map(row => ({
    ...row.customer,
    subscription: row.id === null ? null : subscriptionView(row),
    signup_acceptance: row.terms_version === null ? null : { terms_version: row.terms_version, accepted_at: row.terms_accepted_at.toISOString() },
  }))
  return { items, total: rows[0].total as number }
}
