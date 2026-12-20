import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import type { Pool } from 'pg'
import { customerCreateSchema, type CustomerCreate } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { parseBody } from './http.js'
import { CommercialHttpError } from './http-error.js'
import { digestOf } from './digest.js'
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
    WHEN s.state IN ('suspended','cancelled') OR s.manual_suspension THEN 'inactive'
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

/** A customer row for a reader: the accepted terms as one field, without the address they were accepted from or the administrator's mobile. */
function customerRow({ terms_version, terms_accepted_at, terms_accepted_ip: _ip, admin_mobile: _mobile, ...customer }: Record<string, any>): any {
  return { ...customer, signup_acceptance: terms_version === null ? null : { terms_version: terms_version as string, accepted_at: new Date(terms_accepted_at).toISOString() } }
}

export async function customerView(pool: Pool, customer: Record<string, any>) {
  const subscription = await getSubscription(pool, customer.id).catch(e => {
    if (e instanceof CommercialHttpError && e.status === 404) return null
    throw e
  })
  return { ...customerRow(customer), subscription }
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
    ...customerRow(row.customer),
    subscription: row.id === null ? null : subscriptionView(row),
  }))
  return { items, total: rows[0].total as number }
}

/** The body of a new customer. A bad workspace address keeps its own code, which the deal form shows beside the field. */
export function parseCustomerCreate(raw: string): CustomerCreate {
  const body = parseBody(raw, z.unknown()), result = customerCreateSchema.safeParse(body)
  if (result.success) return result.data
  const { path, message } = result.error.issues[0]!, field = String(path[0] ?? 'body')
  const malformed = field === 'slug' && typeof (body as { slug?: unknown }).slug === 'string' && message !== 'workspace_slug_with_tenant'
  throw new CommercialHttpError(malformed ? message === 'workspace_slug_reserved' ? message : 'workspace_slug_invalid' : 'invalid', 422, field)
}

/**
 * Creates a customer, and reserves the workspace address it chose in the same transaction. A creation sent again with its `request_id` (double submit,
 * lost response) answers the customer it made; the same id with another body is an idempotency conflict, as for orders.
 */
export async function createCustomer(pool: Pool, { request_id, ...fields }: CustomerCreate): Promise<{ customer: Record<string, any>; replay: boolean }> {
  const digest = request_id ? digestOf(fields) : null
  return transaction(pool, async client => {
    const { rows: [customer] } = await client.query(`INSERT INTO customers(id,name,tenant_id,admin_name,admin_login,creation_request_id,creation_digest) VALUES($1,$2,$3,$4,$5,$6,$7)
      ON CONFLICT (creation_request_id) DO NOTHING RETURNING *`, [randomUUID(), fields.name, fields.tenant_id ?? null, fields.admin_name ?? null, fields.admin_login ?? null, request_id ?? null, digest])
    if (!customer) {
      const existing = (await client.query('SELECT * FROM customers WHERE creation_request_id=$1', [request_id])).rows[0]
      if (existing.creation_digest !== digest) throw new CommercialHttpError('idempotency_conflict', 409)
      return { customer: existing, replay: true }
    }
    if (fields.slug && !(await client.query("INSERT INTO workspace_slugs(slug,customer_id,state) VALUES($1,$2,'active') ON CONFLICT(slug) DO NOTHING", [fields.slug, customer.id])).rowCount)
      throw new CommercialHttpError('workspace_slug_unavailable', 409, 'slug')
    return { customer, replay: false }
  })
}
