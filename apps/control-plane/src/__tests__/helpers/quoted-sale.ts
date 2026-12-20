import { randomUUID } from 'node:crypto'
import type { Pool } from 'pg'
import { money, monthly, seedRelease } from '../commercial-helpers.js'

/** The seeded plan every release since schema_025 has. */
const SEEDED_PLAN = '00000000-0000-4000-8000-0000000000b1'
/** What an order on schema_099 or older was sold on: its quote, stored, and the snapshot of the revision it made, on the newest seeded plan. `total` is due now and recurs; `quoted` and `sold` change what each of the two holds. */
export async function seedQuotedSale(db: Pick<Pool, 'query'>, sale: { customer: string; subscription: string; total: number; quoted?: object; sold?: Record<string, unknown> }) {
  const id = randomUUID(), digest = 'd'.repeat(64), start = '2026-12-01', end = '2027-01-01'
  const line = { key: 'base', kind: 'base', timing: 'now', description: 'Plan', quantity: 1, amount: money(sale.total), period_start: start, period_end: end, source_revision_id: id }
  await db.query("INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,now()+interval '1 hour')", [id, sale.customer, JSON.stringify({
    id, customer_id: sale.customer, subscription_id: sale.subscription, expected_subscription_revision: 1, lines: [line], due_now: money(sale.total), next_renewal: money(sale.total),
    next_renewal_at: end, effective_date: start, digest, ...sale.quoted }), digest])
  const plan = (await db.query('SELECT id FROM plan_revisions WHERE plan_id=$1 AND available', [SEEDED_PLAN])).rows[0].id
  return { quote: id, snapshot: { quote_id: id, plan_revision_id: plan, bundle_revision_ids: [], terms_revision_id: null, extra_branch_count: 0, included_extra_branches: 0, cadence: monthly,
    period_start: start, period_end: end, term_start: start, term_end: '2027-12-01', pricing: { plan_revision_id: plan, bundle_revision_ids: [], base_minor: sale.total, bundle_minor: {}, paid_extra_branches: 0, branch_unit_minor: 0 },
    entitlement: { catalog_release_id: await seedRelease(db), modules: ['liwan_core'], features: { 'users.limit': 3 }, digest: 'b'.repeat(64), compiler_version: 1 }, ...sale.sold } }
}
