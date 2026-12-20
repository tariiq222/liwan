import { createHash, randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { acceptQuoteRequestSchema, canonicalJson, quoteRequestSchema, quoteSchema, riyadhDate, type Principal, type Quote } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { CommercialHttpError, digestOf } from './lifecycle.js'
import { orderView, requireReachableManager } from './orders.js'
import { acceptQuoteOn } from './quote-orders.js'
import { buildQuoteOn } from './quotes.js'
import { trialEndsAt } from './renewals.js'
import { getSubscription } from './subscriptions.js'
import { lockCustomerOf } from './form-payments.js'
import { USED_PERIOD_UNPAID, usedPeriodUnpaidSql } from './invoice-due.js'
import { neverPaidTrialSql } from './first-period.js'
import { withdrawFirstInvoice } from './renewal-void.js'
import { recordStep } from './process-log.js'

/** A customer has one trial, so its order key is fixed per customer (RFC 9562 version 8): a resent start replays it. */
function trialOrderKey(customerId: string) {
  const h = createHash('sha256').update(`trial:${customerId}`).digest('hex')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-8${h.slice(13, 16)}-${((parseInt(h[16]!, 16) & 3) | 8).toString(16)}${h.slice(17, 20)}-${h.slice(20, 32)}`
}

type TrialInput = { customer_id: string; request: unknown; principal: Principal; now?: Date }

export async function startTrial(pool: Pool, input: TrialInput) {
  const result = await transaction(pool, client => startTrialOn(client, input))
  return { ...result, subscription: await getSubscription(pool, input.customer_id) }
}

/** The trial is a zero-due order. Callers may enroll the customer in this same transaction. */
export async function startTrialOn(client: PoolClient, input: TrialInput) {
  const now = input.now ?? new Date()
  const request = quoteRequestSchema.omit({ subscription_id: true }).parse(input.request)
  const key = trialOrderKey(input.customer_id)
  const digest = digestOf(request)
  const customer = (await client.query('SELECT * FROM customers WHERE id=$1 FOR UPDATE', [input.customer_id])).rows[0]
  if (!customer) throw new CommercialHttpError('not_found', 404)
  // Replay before quoting, including after a tenant or subscription has been provisioned.
  const started = (await client.query('SELECT * FROM orders WHERE customer_id=$1 AND idempotency_key=$2', [input.customer_id, key])).rows[0]
  if (started?.request_digest === digest) return { order: orderView(started), replay: true }
  if (customer.trial_used_at) throw new CommercialHttpError('trial_already_used', 409)
  const existing = (await client.query('SELECT * FROM subscriptions WHERE customer_id=$1 FOR UPDATE', [input.customer_id])).rows[0]
  if (existing?.applied_revision_id) throw new CommercialHttpError('trial_not_available', 409)
  // The trial's order provisions the workspace and invites its manager, as a paid first order does.
  await requireReachableManager(client, customer, existing)
  const plan = (await client.query('SELECT trial_days FROM plan_revisions WHERE id=$1 FOR SHARE', [request.plan_revision_id])).rows[0]
  if (!plan) throw new CommercialHttpError('plan_missing', 404)
  if (!plan.trial_days) throw new CommercialHttpError('trial_disabled', 422)
  const built = await buildQuoteOn(client, { customer_id: input.customer_id, request: { ...request, effective_date: riyadhDate(now) } }, now)
  const endsAt = trialEndsAt(plan.trial_days, now)
  const trialQuote = redigest({ ...built, due_now: { ...built.due_now, minor: 0 }, next_renewal_at: riyadhDate(new Date(endsAt)) })
  const acceptInput = acceptQuoteRequestSchema.parse({ quote_id: trialQuote.id, expected_subscription_revision: trialQuote.expected_subscription_revision, idempotency_key: key })
  await client.query('INSERT INTO commercial_quotes(id,customer_id,payload,digest,expires_at) VALUES($1,$2,$3,$4,$5)', [trialQuote.id, input.customer_id, JSON.stringify(quoteSchema.parse(trialQuote)), trialQuote.digest, trialQuote.expires_at])
  await client.query('UPDATE customers SET trial_used_at=now() WHERE id=$1', [input.customer_id])
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(), input.principal.actor_id, 'trial.started', input.customer_id, `Trial started by ${input.principal.kind}`, JSON.stringify({ plan_revision_id: request.plan_revision_id, trial_days: plan.trial_days })])
  const accepted = await acceptQuoteOn(client, acceptInput, digest, trialQuote, input.principal, now)
  await client.query("UPDATE subscriptions SET state='trialing',trial_ends_at=$2,revision=revision+1 WHERE customer_id=$1", [input.customer_id, endsAt])
  return accepted
}

const TRIAL_STATES = ['trialing', 'suspended', 'cancelled']
/**
 * Vendor only: more trial time, for a running trial or for one that is over, read-only or cancelled, as long as no period was ever paid. It counts
 * from the trial's end, or from now when that has passed. The unpaid first invoice is taken back and the renewal run issues it again for the new end.
 * The workspace needs no new date; its status sync opens it when it was read-only. A vendor suspension stays until the vendor lifts it.
 */
export async function extendTrial(pool: Pool, input: { subscription_id: string; days: number; reason: string; actor: string; now?: Date }) {
  const now = input.now ?? new Date()
  return transaction(pool, async client => {
    await lockCustomerOf(client, input.subscription_id)
    const sub = (await client.query(`SELECT s.*,${neverPaidTrialSql('s')} AS never_paid,${usedPeriodUnpaidSql('s.id')} AS used_unpaid FROM subscriptions s WHERE s.id=$1 FOR UPDATE OF s`, [input.subscription_id])).rows[0]
    if (sub?.never_paid && sub.used_unpaid) throw new CommercialHttpError(USED_PERIOD_UNPAID, 409)
    if (!sub || !sub.never_paid || !TRIAL_STATES.includes(sub.state)) throw new CommercialHttpError('trial_not_active', 409)
    const reopened = sub.state !== 'trialing'
    await withdrawFirstInvoice(client, sub.id)
    const until = new Date(trialEndsAt(input.days, new Date(Math.max(new Date(sub.trial_ends_at).getTime(), now.getTime()))))
    await client.query(`UPDATE subscriptions SET state='trialing',trial_ends_at=$2,renewal_at=$3,grace_ends_at=NULL,billing_blocked_at=NULL,revision=revision+1 WHERE id=$1`, [sub.id, until, riyadhDate(until)])
    await recordStep(client, { step: reopened ? 'trial.reopened' : 'trial.extended', actor: input.actor, customer_id: sub.customer_id, subject: sub.id, reason: 'vendor_decision',
      changes: { trial_ends_at: { from: new Date(sub.trial_ends_at).toISOString(), to: until.toISOString() }, ...(reopened ? { subscription_state: { from: sub.state, to: 'trialing' } } : {}) },
      metadata: { operator_reason: input.reason, days: input.days } })
    return { customer_id: sub.customer_id as string, trial_ends_at: until }
  })
}

/** Recompute the digest after changing only the trial amount and the first renewal date. */
function redigest(quote: Quote): Quote {
  const { id: _id, digest: _digest, ...body } = quote
  return { ...quote, digest: createHash('sha256').update(canonicalJson({ kind: 'new', ...body })).digest('hex') }
}
