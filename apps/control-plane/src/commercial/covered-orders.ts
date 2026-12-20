import type { Pool, PoolClient } from 'pg'
import { aiTopupRequestSchema, branchChangeRequestSchema, riyadhDate, type AppliedConfiguration, type Charge, type ChargeTarget, type Principal } from '@liwan/commercial-contracts'
import { sealEntitlement } from '@liwan/commercial-contracts/server'
import { transaction } from '../db.js'
import { resolveTopupAmount } from './ai-topup.js'
import { requireCapability } from './authorization.js'
import { assertBranchesChangeable, assertWithinPlaces, branchPlaces, deliveredPlaces, liveBranchesAfter } from './branches.js'
import { CommercialHttpError, digestOf } from './lifecycle.js'
import { acceptOrderOn, assertOrderable, findReplay, type OrderRequest } from './orders.js'
import { currentPeriodOn } from './current-period.js'
import { chargeOnApplied } from './stored-charge.js'

/**
 * The only orders a customer places itself: its branches inside the places its agreement gives, which cost nothing, and an AI balance. Both stand on the
 * applied configuration, read under the lock the order holds, so neither moves what was bought, the terms or any price. Who may place each is asked here,
 * before its body is read, so no route can leave it out.
 */
type Ground = { subscription: { id: string; customer_id: string; revision: number; applied_revision_id: string }; agreement_id: string; applied: AppliedConfiguration & Record<string, unknown>; period: { start: string; end: string }; effective: string }

async function placeOnApplied(pool: Pool, principal: Principal, input: { expected_subscription_revision: number; idempotency_key: string }, now: Date,
  build: (client: PoolClient, ground: Ground) => Promise<OrderRequest>) {
  // Placing the order moves the revision, so a call resent after a lost answer carries a newer one: its key names the decision, not the revision it was read at.
  const { expected_subscription_revision: _revision, ...decision } = input
  const digest = digestOf(decision), customerId = principal.customer_id!
  return transaction(pool, async client => {
    await client.query('SELECT id FROM customers WHERE id=$1 FOR UPDATE', [customerId])
    const placed = await findReplay(client, customerId, input, digest)
    if (placed) return placed
    const subscription = (await client.query('SELECT * FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [customerId])).rows[0]
    if (!subscription?.applied_revision_id) throw new CommercialHttpError('subscription_required', 409)
    assertOrderable(subscription, now)
    const { snapshot: applied, agreement_id } = (await client.query('SELECT snapshot,agreement_id FROM subscription_revisions WHERE id=$1', [subscription.applied_revision_id])).rows[0]
    const period = await currentPeriodOn(client, subscription, applied), today = riyadhDate(now)
    // A period that is paid but has not started (the first one, paid before the trial ends) starts first.
    const request = await build(client, { subscription, agreement_id, applied, period, effective: period.start > today ? period.start : today })
    return acceptOrderOn(client, input, digest, request, principal, now)
  })
}

/** The applied configuration as an order delivers it again: the period that runs now, and the places as the branch limit. The branches its own order changed are done. */
function targetOnApplied({ applied, period }: Ground): ChargeTarget {
  const { entitlement, apps, users, storage_mb, limits, extra_branch_count, included_extra_branches, currency, exponent, recurring_minor, extra_branches_minor, trial_days,
    cadence, term_start, term_end, sold_as, customer_id: _customer, tenant_id: _tenant, branch_archive_ids: _archived, branch_restore_ids: _restored, period_start: _start, period_end: _end, ...source } = applied
  const places = deliveredPlaces(applied)
  return {
    entitlement: entitlement.features['branches.extra_limit'] === places ? entitlement : sealEntitlement({ ...entitlement, features: { ...entitlement.features, 'branches.extra_limit': places } }),
    apps, users, storage_mb, limits, extra_branch_count, included_extra_branches, currency, exponent, recurring_minor, extra_branches_minor, trial_days,
    cadence, period_start: period.start, period_end: period.end, term_start, term_end, sold_as, source,
  }
}

/** Adds, archives or restores branches inside the places. Archiving down is always allowed, even for a tenant that is over them. */
export async function orderBranchChange(pool: Pool, principal: Principal, value: unknown, now = new Date()) {
  // It changes the branches and places an order on the subscription, so it needs the right to both.
  requireCapability(principal, 'branches.manage', 'subscription.manage')
  const input = branchChangeRequestSchema.parse(value), { add, archive, restore } = input
  if ([add, archive, restore].filter(list => list.length).length > 1) throw new CommercialHttpError('mixed_branch_change_unsupported', 422)
  return placeOnApplied(pool, principal, input, now, async (client, ground) => {
    const { subscription, applied, period: { end }, effective } = ground
    await assertBranchesChangeable(client, { subscription_id: subscription.id, archive, restore })
    if (!archive.length) assertWithinPlaces(branchPlaces(applied), await liveBranchesAfter(client, { subscription_id: subscription.id, add: add.length, archive, restore }))
    return {
      charge: chargeOnApplied({ subscription, applied, effective, end }), branches: { adds: add, archive, restore },
      topsUpOnly: async () => false, target: async () => targetOnApplied(ground), agreement: async () => ground.agreement_id,
    }
  })
}

/** Orders one of the AI balances the vendor offers, at today's rate. It is charged now and never renews. */
export async function orderTopup(pool: Pool, principal: Principal, value: unknown, now = new Date()) {
  requireCapability(principal, 'subscription.manage')
  const input = aiTopupRequestSchema.parse(value)
  return placeOnApplied(pool, principal, input, now, async (client, ground) => {
    const { subscription, applied, period: { end }, effective } = ground
    const { amount, units, usd_rate } = await resolveTopupAmount(client, subscription.customer_id, input.amount_minor, applied)
    const line: Charge['lines'][number] = { key: 'ai_topup', kind: 'ai_topup', description: 'AI balance top-up', quantity: 1, amount_minor: amount.minor,
      period_start: effective, period_end: end, source_id: subscription.applied_revision_id, ai_topup: { units, usd_rate } }
    return { charge: chargeOnApplied({ subscription, applied, effective, end, lines: [line] }), branches: null, topsUpOnly: async () => true, target: async () => targetOnApplied(ground),
      agreement: async () => ground.agreement_id }
  })
}
