import type { Pool } from 'pg'
import { subscriptionViewSchema, subscriptionRevisionSchema, subscriptionDisplayState } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './lifecycle.js'
import { canUseTrialReopenSource, trialReopenSourceSql } from './trial-reopen.js'
import { dateOnly } from './date-only.js'
import { orderView } from './orders.js'
import { cancellationBlockersSql, cancelRefusalFromFacts } from './cancellation-rules.js'
import { DEFAULT_PAYMENT_METHOD_WHERE, paymentMethodView } from './payment-methods.js'
import { OPEN_DELETION_STATES, tenantDeletionView } from './tenant-deletion-read.js'
import { owesAtRenewal } from './quote-sources.js'

const asDate = (value: Date | string | null): Date | null => value === null ? null : new Date(value)
const iso = (value: Date | string | null): string | null => asDate(value)?.toISOString() ?? null

export const latestUnresolvedOrderSql = (subscriptionId: string) => `SELECT * FROM orders
  WHERE subscription_id=${subscriptionId} AND NOT cancelled AND fulfillment_state<>'applied'
  ORDER BY created_at DESC,id DESC LIMIT 1`

export const cancelledFirstOrderSql = (subscription: string) => `(${subscription}.applied_revision_id IS NULL
  AND EXISTS (SELECT 1 FROM orders WHERE subscription_id=${subscription}.id AND cancelled))`

// Both detail and customer pages use the same projection for the subscription aliased as s.
export const subscriptionViewColumnsSql = `s.*, s.renewal_at::text AS renewal_on,
  to_jsonb(applied) AS applied_row, to_jsonb(target) AS target_row, to_jsonb(pending) AS pending_order,
  ${cancelledFirstOrderSql('s')} AS order_cancelled, to_jsonb(card) AS payment_method,
  EXISTS (${trialReopenSourceSql('s.id', 's.applied_revision_id')}) AS trial_source,
  fb.cause AS pending_lock, to_jsonb(deletion) AS deletion_row, ${cancellationBlockersSql('s.id')}`

export const subscriptionViewJoinsSql = `
  LEFT JOIN subscription_revisions applied ON applied.id=s.applied_revision_id
  LEFT JOIN subscription_revisions target ON target.id=s.target_revision_id
  LEFT JOIN LATERAL (${latestUnresolvedOrderSql('s.id')}) pending ON true
  LEFT JOIN LATERAL (SELECT id,brand,last_four,exp_month,exp_year,status,is_default FROM payment_methods
    WHERE customer_id=s.customer_id AND ${DEFAULT_PAYMENT_METHOD_WHERE}) card ON true
  LEFT JOIN free_base_locks fb ON fb.subscription_id=s.id AND fb.state IN ('pending','ordered')
  LEFT JOIN LATERAL (SELECT state,requested_at,code_expires_at,confirmed_at,due_at,hold_until FROM tenant_deletion_requests
    WHERE customer_id=s.customer_id AND state IN (${OPEN_DELETION_STATES.map(state => `'${state}'`).join(',')})) deletion ON true`

/** The applied snapshot is the only source of effective customer entitlements. */
export function subscriptionView(row: Record<string, any>) {
  const revision = (r: Record<string, any> | null) => {
    if (!r) return null
    const { pricing: _pricing, trial_end: _trialEnd, branch_archive_ids: _archives, branch_restore_ids: _restores, ...snapshot } = r.snapshot
    return subscriptionRevisionSchema.parse({ ...snapshot, id: r.id, subscription_id: r.subscription_id, revision: r.revision, quote_id: r.quote_id, created_at: iso(r.created_at) })
  }
  const pending = row.pending_order
  const deletion = row.deletion_row
  const pricing = row.applied_row?.snapshot.pricing
  // The applied pricing baseline is the one record of what a period costs (renewals read it the same way): the free base is exactly a
  // configuration that owes nothing at renewal. Nothing applied yet, or no baseline, is never the free base.
  const onFreeBase = Boolean(pricing) && !owesAtRenewal(pricing)
  const view = subscriptionViewSchema.parse({
    id: row.id, customer_id: row.customer_id, tenant_id: row.tenant_id, state: row.state, vendor_suspended: row.manual_suspension,
    applied: revision(row.applied_row), target: revision(row.target_row), order_cancelled: row.order_cancelled,
    pending_order: pending ? orderView({ ...pending, effective_at: asDate(pending.effective_at), created_at: asDate(pending.created_at) }) : null,
    revision: row.revision, renewal_at: row.renewal_at === null ? null : dateOnly(row.renewal_at),
    auto_renew: { enabled: row.auto_renew_enabled, consent_at: iso(row.auto_renew_consent_at), payment_method: paymentMethodView(row.payment_method) },
    trial_reopenable: canUseTrialReopenSource({ trial_outcome: row.trial_outcome, target_revision_id: row.target_revision_id,
      manual_suspension: row.manual_suspension, state: row.state }) && row.trial_source,
    pending_free_base_lock: row.pending_lock,
    deletion: tenantDeletionView(deletion && { ...deletion, requested_at: asDate(deletion.requested_at), code_expires_at: asDate(deletion.code_expires_at),
      confirmed_at: asDate(deletion.confirmed_at), due_at: asDate(deletion.due_at), hold_until: asDate(deletion.hold_until) }),
    cancellable: !row.cancel_requested_at && cancelRefusalFromFacts(row, {
      lock_pending: row.pending_lock !== null, change_pending: row.change_pending, paid_renewal: row.paid_renewal, pricing,
    }) === null,
    cancellation: row.cancel_requested_at ? { requested_at: iso(row.cancel_requested_at), requested_by: row.cancel_requested_by, effective_on: row.renewal_on } : null,
    on_free_base: onFreeBase, trial_outcome: row.trial_outcome, trial_ends_at: iso(row.trial_ends_at), grace_ends_at: iso(row.grace_ends_at),
  })
  // Consumers derive the display state without confusing paid with applied.
  subscriptionDisplayState(view)
  return view
}

export async function getSubscription(pool: Pool, customerId: string) {
  const { rows: [row] } = await pool.query(`SELECT ${subscriptionViewColumnsSql}
    FROM subscriptions s ${subscriptionViewJoinsSql} WHERE s.customer_id=$1`, [customerId])
  if (!row) throw new CommercialHttpError('not_found', 404)
  return subscriptionView(row)
}
