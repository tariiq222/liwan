import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { z } from 'zod'
import { nextOrderState, type OrderStateInput } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { CommercialHttpError } from './http-error.js'
import { iso } from './date-only.js'
import { PaymentError, assertReturnUrl, isDirectPayment, refundedAmount, toBytes, type AdapterHeaders, type PaymentAdapter, type ProviderEvent } from './payment-adapter.js'
import { confirmEvent } from './moyasar-adapter.js'
import { recordWebhookVerification } from './payment-webhook-verification.js'
import { enqueueOutbox } from './outbox.js'
import { SAVED_CARD_MISSING_MINUTES } from './notice-timings.js'
import { enqueueBillingNotice } from './billing-notices.js'
import { markTopupRefunded, queueAiPush, recordPaidTopup } from './ai-ledger.js'
import { isTopupOrder } from './topup-order.js'
import { BANK_TRANSFER_PROVIDER, recordFulfillmentFailure } from './settlements.js'
import { AI_BALANCE_LIMIT_EXCEEDED, closeReturned, isSubscriptionChange, releaseReturnedChange, scheduleFulfillmentRecovery } from './paid-fulfillment-recovery.js'
import type { ReturnOrigin } from './return-origin.js'
import { reopensSql } from './customer-return.js'
import { startFirstPaidPeriod } from './first-period.js'
import { deletionClockRunningSql } from './tenant-deletion-read.js'
import { endDunning, onRenewalPaid } from './renewals.js'
import { failSavedCardAttempt } from './saved-card-failure.js'
import { assertNotUnderReview, replacesHeldSql } from './invoice-due.js'
import { closeReturnForDeletion, isPaidFirstOrder, requireReachableManager } from './orders.js'
import { searchUnreportedFormPayment, FORM_SEARCH_MIN_AGE_MS } from './form-payment-search.js'
import { FORM_ATTEMPT_LIFETIME_MS, LIVE_ATTEMPT_STATUSES, lockSettlement, assertAutoRenewAllowed, callbackWithSecret, cancelIntentQuietly, closeUnpaidFormAttempt, formSession, intentMayHoldPayment,
  intentUsable, isPaymentHint, newCallbackSecret, readIntent, rejectFormPayment, resolveFormPayment, retireLiveFormAttempt } from './form-payments.js'
import { isAcceptedConsentTextVersion, type FormPaymentSession, type PaymentAttemptRequest } from '@liwan/commercial-contracts'
import { creditedMinorSql } from './refund-credit.js'
import { logCode } from '../log-text.js'

export function paymentAttemptView(row: any) {
  return { id: row.id, order_id: row.order_id, invoice_id: row.invoice_id, provider: row.provider, mode: row.mode,
    kind: row.kind, provider_ref: row.provider_ref, status: row.status, redirect_url: row.redirect_url,
    amount: { minor: Number(row.amount_minor), currency: row.currency, exponent: row.exponent },
    created_at: iso(row.created_at), updated_at: iso(row.updated_at) }
}
/** A return origin is one concrete origin (never a wildcard allowlist entry); `return-origin.ts` picks it per customer. */
export function assertReturnOrigin(allowedOrigin: string) {
  let origin: string
  if (allowedOrigin.includes('*')) throw new CommercialHttpError('return_url_forbidden', 422)
  try { origin = new URL(allowedOrigin).origin } catch { throw new CommercialHttpError('return_url_forbidden', 422) }
  if (allowedOrigin !== origin) throw new CommercialHttpError('return_url_forbidden', 422)
  // The same rules the provider adapter applies to the final URL (scheme, credentials, origin), so an
  // unusable origin fails before any order, invoice or renewal is written.
  try { assertReturnUrl(`${origin}/`, [origin]) } catch { throw new CommercialHttpError('return_url_forbidden', 422) }
  return origin
}
/** One URL serves success_url, back_url and callback_url; the attempt id is the only thing the browser or provider carries back. */
export function paymentReturnUrls(allowedOrigin: string, attemptId: string) {
  const origin = assertReturnOrigin(allowedOrigin)
  if (!z.uuid().safeParse(attemptId).success) throw new CommercialHttpError('return_url_forbidden', 422)
  return assertReturnUrl(`${origin}/api/commercial/payment-callback?attempt=${attemptId}`, [origin])
}
/** The attempt a provider reference names. A rejected bank transfer gave its reference up, so it is never the one an event means. */
const BY_PROVIDER_REF = "provider=$1 AND provider_ref=$2 AND review_state IS DISTINCT FROM 'rejected'"
const matches = (a: any, e: ProviderEvent) => a.provider === e.provider && a.provider_ref === e.provider_ref
  && (!e.attempt_id || e.attempt_id === a.id) && Number(a.amount_minor) === e.amount.minor
  && a.currency === e.amount.currency && a.exponent === e.amount.exponent && (a.mode === 'live') === e.live

/** Whether the order opens a cancelled subscription whose workspace its customer confirmed to delete: it takes no money. */
const returnIsDeleting = async (client: PoolClient, orderId: string): Promise<boolean> =>
  (await client.query(`SELECT 1 FROM orders o JOIN subscriptions s ON s.id=o.subscription_id WHERE o.id=$1 AND ${reopensSql('o', 's')} AND ${deletionClockRunningSql('s.customer_id')}`, [orderId])).rowCount === 1

async function apply(client: PoolClient, event: ProviderEvent, now = new Date()): Promise<'accepted' | 'ignored' | 'rejected'> {
  const found = (await client.query(`SELECT order_id FROM payment_attempts WHERE ${BY_PROVIDER_REF}`, [event.provider, event.provider_ref])).rows[0]
  if (!found) return 'rejected'
  // Order-first lock order matches attempt creation and serializes separate attempts.
  let order = (await client.query('SELECT * FROM orders WHERE id=$1 FOR UPDATE', [found.order_id])).rows[0]
  const attempt = (await client.query(`SELECT * FROM payment_attempts WHERE ${BY_PROVIDER_REF} FOR UPDATE`, [event.provider, event.provider_ref])).rows[0]
  if (!matches(attempt, event)) return 'rejected'
  // A provider cancel, expiry or decline closes the attempt and nothing else: nobody was charged, so the order stays `awaiting_payment`
  // and the customer can pay another way. A late decline of an attempt that already paid is not live and changes nothing.
  // A failed saved-card charge, however it was learned (a lookup, the reconciler, a webhook), ends through the one failure function: the decline
  // is classified, a hard one deactivates the card, the renewal goes back to invoiced and the customer is told once.
  if (event.status === 'failed' && attempt.kind === 'saved_card') return await failSavedCardAttempt(client, { attempt_id: attempt.id, message: event.decline_message, code: event.decline_code }) ? 'accepted' : 'ignored'
  if (event.status === 'canceled' || event.status === 'failed') {
    const closed = await client.query("UPDATE payment_attempts SET status=$2,updated_at=now() WHERE id=$1 AND status IN ('created','redirected','pending','unknown')",
      [attempt.id, event.status === 'failed' ? 'failed' : 'canceled'])
    return closed.rowCount ? 'accepted' : 'ignored'
  }
  // Only the attempt that paid the order may move it. A refund (or any other event) of a recorded duplicate
  // charge belongs to that attempt alone: audit it and leave the order, its fulfillment and its invoice untouched.
  // The duplicate's pending credit note is left for the operator action, which records the refund reference.
  if (order.paid_attempt_id && order.paid_attempt_id !== attempt.id && event.status === 'refunded') {
    const logged = await client.query("SELECT 1 FROM audit_events WHERE action='payment.duplicate_refunded' AND subject=$1 AND metadata->>'attempt_id'=$2", [order.id, attempt.id])
    if (!logged.rowCount) await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(),'system','payment.duplicate_refunded',order.id,'Duplicate payment refunded at the provider',JSON.stringify({ attempt_id: attempt.id, event_id: event.event_id, payment_id: event.payment_id })])
    return 'accepted'
  }
  // Two refunds move no order and still reach the operator. A part of an undelivered order's payment: the vendor keeps the rest, so the order stays
  // paid, its period stays billed and its delivery goes on. And a further refund of an order that is already refunded.
  const partOfUndelivered = event.status === 'refunded' && order.payment_state === 'paid' && order.fulfillment_state !== 'applied' && !await wholePaymentReturned(client, attempt, event)
  if (partOfUndelivered || (event.status === 'refunded' && order.paid_attempt_id === attempt.id && order.payment_state === 'refunded')) {
    await flagProviderRefundForCredit(client, order, attempt, event)
    await noticeRefund(client, order, attempt, event)
    return 'accepted'
  }
  if (event.status === 'succeeded' && order.payment_state === 'awaiting_payment' && !order.cancelled && await returnIsDeleting(client, order.id)) {
    // Money in the bank, or taken by the provider all the same, is recorded and goes back, as for any order closed before its money came. A transfer nobody confirmed yet is refused.
    if (attempt.provider === BANK_TRANSFER_PROVIDER && attempt.review_state === 'pending') throw new CommercialHttpError('deletion_pending', 409)
    order = await closeReturnForDeletion(client, order.id, now)
  }
  const type = event.status === 'succeeded' ? 'payment_succeeded' : event.status === 'refunded' ? 'payment_refunded' : 'payment_pending'
  const next = nextOrderState(order as OrderStateInput, { type })
  if (next.ignored) {
    // A confirmed charge for an attempt that did not pay an order that is already paid (or refund-bound, or reversed) is a
    // second charge: record it, and queue a credit note for the operator instead of silently ignoring money.
    if (event.status === 'succeeded' && attempt.status !== 'succeeded' && ['paid', 'refund_pending', 'refunded', 'reversed'].includes(order.payment_state)) {
      // A5: the duplicate is money that arrived now, so it gets the same immutable success time a first payment gets;
      // left NULL it would read as 1970 to the refund window and every duplicate would look long out of it.
      await client.query("UPDATE payment_attempts SET status='succeeded',succeeded_at=COALESCE(succeeded_at,now()),updated_at=now() WHERE id=$1", [attempt.id])
      const reason = 'Duplicate payment on an already paid order — manual refund'
      const inserted = await enqueueOutbox(client, { kind: 'reconcile.refund', aggregate_id: order.id, dedupe_key: event.event_id,
        payload: { order_id: order.id, attempt_id: attempt.id, payment_id: event.payment_id, event_id: event.event_id, duplicate: true } })
      if (inserted) await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
        [randomUUID(),'system','payment.duplicate_charge',order.id,reason,JSON.stringify({ attempt_id: attempt.id, event_id: event.event_id, payment_id: event.payment_id })])
      return 'accepted'
    }
    return 'ignored'
  }
  const delivered = next.payment_state === 'paid' && await alreadyDelivered(client, order)
  await client.query('UPDATE orders SET payment_state=$2,fulfillment_state=$3 WHERE id=$1', [order.id, next.payment_state, delivered ? 'applied' : next.fulfillment_state])
  if (event.status === 'succeeded') {
    // succeeded_at is the immutable moment the money arrived: the first value wins, and later updates never move the
    // refund window. A bank transfer arrives with it already set to its value date.
    await client.query("UPDATE payment_attempts SET status='succeeded',succeeded_at=COALESCE(succeeded_at,now()),updated_at=now() WHERE id=$1", [attempt.id])
    await client.query('UPDATE orders SET paid_attempt_id=$2 WHERE id=$1 AND paid_attempt_id IS NULL', [order.id, attempt.id])
    await client.query("UPDATE invoices SET status='paid',paid_at=COALESCE(paid_at,now()) WHERE id=$1 AND status='issued'", [attempt.invoice_id])
    if (next.reconcile) {
      await enqueueOutbox(client, { kind: 'reconcile.refund', aggregate_id: order.id, dedupe_key: event.event_id,
        payload: { order_id: order.id, attempt_id: attempt.id, payment_id: event.payment_id, event_id: event.event_id, automatic: order.automatic_refund === true } })
    } else {
      // An AI top-up joins the ledger in the same transaction that settles its payment, before fulfilment is queued.
      const topup = await recordPaidTopup(client, order)
      if (topup === 'over_cap') {
        // A transfer nobody confirmed is refused instead: there is no money to credit back.
        if (attempt.review_state === 'pending') throw new CommercialHttpError('order_not_payable', 409)
        // The purchase would take the customer past what an entitlement can carry. The webhook is still acknowledged: the
        // paid order is failed like any paid order that cannot be fulfilled, which credits the money back.
        const started = nextOrderState({ ...order, ...next } as OrderStateInput, { type: 'fulfillment_started' })
        await client.query('UPDATE orders SET fulfillment_state=$2 WHERE id=$1', [order.id, nextOrderState(started, { type: 'fulfillment_failed' }).fulfillment_state])
        await recordFulfillmentFailure(client, { order_id: order.id, reason: AI_BALANCE_LIMIT_EXCEEDED, actor: 'commercial-fulfillment' })
        // The refusal is permanent: recovery must release the order and queue the provider refund, never retry it into a delivery without the top-up.
        await scheduleFulfillmentRecovery(client, order, AI_BALANCE_LIMIT_EXCEEDED)
      } else {
        if (delivered) {
          if (topup === 'recorded') await queueAiPush(client, order.customer_id, `paid:${order.id}`)
        } else await enqueueOutbox(client, { kind: 'fulfillment.enqueue', aggregate_id: order.id, dedupe_key: order.target_revision_id,
          payload: { order_id: order.id, subscription_id: order.subscription_id, target_revision_id: order.target_revision_id } })
        // A subscription invoice is acknowledged; an AI top-up has its own receipt in the ledger and gets no billing notice.
        if (topup === 'none') await enqueueBillingNotice(client, `payment_received:${attempt.invoice_id}`, { type: 'payment_received', subscription_id: order.subscription_id,
          invoice_id: attempt.invoice_id, amount: { minor: Number(attempt.amount_minor), currency: attempt.currency, exponent: attempt.exponent } })
      }
      if (order.kind === 'renewal') await onRenewalPaid(client, order.id, now)
      else if (!isTopupOrder(order)) {
        if (order.kind === 'new') await startFirstPaidPeriod(client, order, { invoice_id: attempt.invoice_id, now, delivered })
        await endDunning(client, order.subscription_id, { now, actor: 'system:billing', reason: 'payment_received', invoice_id: attempt.invoice_id })
      }
    }
  } else if (event.status === 'refunded') {
    // A refund or chargeback of a top-up order takes the balance back, whole: a provider refund is not reported per purchase.
    await markTopupRefunded(client, order.id, 'system', 'payment refunded at the provider')
    await flagProviderRefundForCredit(client, order, attempt, event)
    await noticeRefund(client, order, attempt, event)
    // What was not delivered buys nothing, so the next renewal run bills the period, at the amount of the agreement in force. A first deal stays for sales to withdraw.
    if (order.fulfillment_state !== 'applied' && !order.cancelled) {
      if (order.kind === 'renewal') await closeReturned(client, order)
      else if (isSubscriptionChange(order)) await releaseReturnedChange(client, order)
    }
  }
  return 'accepted'
}

/**
 * Whether the whole payment of the attempt is back. The provider's figure is cumulative and the invoice's credits are that same money (see
 * `creditProviderRefund`), so the larger of the two counts. A refund with no figure, or in another currency, proves nothing: the refund worker rejects it visibly.
 */
async function wholePaymentReturned(client: PoolClient, attempt: any, event: ProviderEvent): Promise<boolean> {
  const refunded = refundedAmount(event)
  const reported = refunded && refunded.currency === attempt.currency && refunded.exponent === attempt.exponent ? refunded.minor : 0
  const credited = Number((await client.query(`SELECT ${creditedMinorSql('$1')} AS amount`, [attempt.invoice_id])).rows[0].amount)
  return Math.max(reported, credited) >= Number(attempt.amount_minor)
}

/** Whether paying the order leaves nothing to fulfil: it collects the money of one the customer still has, or it is a top-up. */
const alreadyDelivered = async (client: PoolClient, order: any): Promise<boolean> =>
  isTopupOrder(order) || Boolean(order.replaces_order_id) && (await client.query(`SELECT 1 FROM orders o WHERE o.id=$1 AND ${replacesHeldSql('o')}`, [order.id])).rowCount === 1

/**
 * Tells the customer a refund of the payment that paid their order was recorded: one notice per cumulative refunded figure, like the operator's
 * credit note. A refund with no figure sends nothing (the operator path still queues it).
 */
async function noticeRefund(client: PoolClient, order: any, attempt: any, event: ProviderEvent) {
  const refunded = refundedAmount(event)
  if (!refunded) return
  await enqueueBillingNotice(client, `payment_refunded:${attempt.id}:${refunded.minor}`, { type: 'payment_refunded', subscription_id: order.subscription_id,
    invoice_id: attempt.invoice_id, amount: refunded })
}

/**
 * The provider refunded the payment of a paid invoice, delivered or not: the money is gone, so the invoice is flagged for crediting. One outbox row per distinct cumulative refunded figure (a replay of the same state adds nothing, a further
 * partial refund adds one); the refund worker turns it into a pending credit note for the part no note covers yet.
 */
async function flagProviderRefundForCredit(client: PoolClient, order: any, attempt: any, event: ProviderEvent) {
  const refunded = refundedAmount(event)
  const reason = 'Payment refunded by the provider — manual review'
  // A refund the provider gave no figure for is still queued, so the refund worker rejects it visibly (`refund_amount_missing`).
  const inserted = await enqueueOutbox(client, { kind: 'payment.intervention', aggregate_id: order.id,
    dedupe_key: `${attempt.id}:${refunded?.minor ?? 'unknown'}`, payload: { order_id: order.id, attempt_id: attempt.id, reason, refunded } })
  if (inserted) await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
    [randomUUID(),'system','payment.intervention',order.id,reason,JSON.stringify({ attempt_id: attempt.id, event_id: event.event_id, refunded_minor: refunded?.minor ?? null })])
}

/** Only authoritative adapter-fetched events may enter this settlement boundary. */
export async function applyConfirmedEvent(pool: Pool, event: ProviderEvent) {
  return transaction(pool, async client => { await lockSettlementOf(client, event); return apply(client, event) })
}

/** The customer and the subscription of the event's order are locked before the order, as every other writer takes them (see `lockSettlement`). */
async function lockSettlementOf(client: PoolClient, event: Pick<ProviderEvent, 'provider' | 'provider_ref'>) {
  const found = (await client.query(`SELECT order_id FROM payment_attempts WHERE ${BY_PROVIDER_REF}`, [event.provider, event.provider_ref])).rows[0]
  if (found) await lockSettlement(client, found.order_id)
}

/**
 * The same settlement, inside a transaction the caller already owns (A3). A writer that must record money and settle it
 * atomically — the vendor recording a bank transfer — joins this instead of starting a transaction of its own.
 */
export async function settleAttemptIn(client: PoolClient, event: ProviderEvent) {
  return apply(client, event)
}

/** Closes every other still-open attempt of a paid order, through the adapter that owns them (after the commit). */
export async function closeOtherAttempts(pool: Pool, adapter: PaymentAdapter, paid: ProviderEvent) {
  return closeSiblingAttempts(pool, adapter, paid)
}

export async function handleProviderEvent(pool: Pool, input: { provider: string; rawBody: Uint8Array | string; headers: AdapterHeaders; adapter: PaymentAdapter; now?: Date }) {
  // The provider's registration code is not a payment event: it is answered with success and goes to the operator, and nothing else changes.
  try {
    const verification = input.provider === input.adapter.provider ? input.adapter.webhookVerification(toBytes(input.rawBody), input.headers) : null
    if (verification) {
      if (await recordWebhookVerification(pool, verification) === 'throttled') return { status: 429, outcome: 'throttled' as const }
      return { status: 200, outcome: 'verification' as const }
    }
  } catch (error) { if (error instanceof PaymentError) return { status: 401, outcome: 'rejected' as const }; throw error }
  let event: ProviderEvent
  try {
    event = input.adapter.verifyEvent(toBytes(input.rawBody), input.headers)
    if (input.provider !== input.adapter.provider || event.provider !== input.provider || !event.event_id
      || !['pending','succeeded','failed','refunded','canceled'].includes(event.status)
      || !Number.isSafeInteger(event.amount.minor) || event.amount.minor < 0) throw new Error('invalid_event')
  } catch { return { status: 401, outcome: 'rejected' as const } }
  // A redelivery of an event already recorded answers at once, without asking the provider again.
  if ((await pool.query('SELECT 1 FROM payment_events WHERE provider=$1 AND provider_event_id=$2', [event.provider, event.event_id])).rowCount)
    return { status: 200, outcome: 'duplicate' as const }
  // The provider is asked before any transaction opens: a slow answer must not hold a pooled connection or a row lock.
  // A transient failure throws here with nothing recorded, so the provider's redelivery is handled from scratch.
  const known = (await pool.query('SELECT kind,status FROM payment_attempts WHERE provider=$1 AND provider_ref=$2', [event.provider, event.provider_ref])).rows[0]
  // A payment no attempt has claimed yet, named by its description, may be a card form payment: it is fetched and judged in full, and
  // the webhook body decides nothing. A payment that matches no attempt is not recorded as a final event, so the provider's retry finds it later.
  // Only an unclaimed payment that names a form attempt (or no attempt at all) goes to the form resolver: a hosted invoice's payment that
  // arrives before its reference is saved keeps the hosted path.
  const owner = !known && event.attempt_id && z.uuid().safeParse(event.attempt_id).success
    ? (await pool.query('SELECT kind FROM payment_attempts WHERE id=$1', [event.attempt_id])).rows[0] : undefined
  if (!known && event.attempt_id && z.uuid().safeParse(event.attempt_id).success && (!owner || owner.kind === 'form')) {
    const resolved = await resolveFormPayment(pool, input.adapter, { payment_id: event.payment_id ?? event.provider_ref, source: 'webhook', event_id: event.event_id,
      abandoned: event.raw_type === 'payment_abandoned', settle: (db, payment) => apply(db, payment, input.now) })
    if (resolved.outcome === 'rejected') return { status: 409, outcome: 'unmatched' as const }
    if (resolved.outcome === 'not_paid' || resolved.outcome === 'declined') return { status: 200, outcome: 'ignored' as const }
    if (resolved.outcome === 'settled') await closeSiblingAttempts(pool, input.adapter, event)
    await pool.query(`INSERT INTO payment_events(id,provider,provider_event_id,attempt_id,status,amount_minor,currency,exponent,verified,confirmed,outcome)
      VALUES($1,$2,$3,(SELECT id FROM payment_attempts WHERE provider=$2 AND provider_ref=$7),$4,$5,$6,$8,true,true,'accepted') ON CONFLICT DO NOTHING`,
    [randomUUID(), event.provider, event.event_id, event.status, event.amount.minor, event.amount.currency, event.provider_ref, event.amount.exponent])
    return { status: 200, outcome: resolved.outcome === 'settled' ? 'accepted' as const : 'ignored' as const }
  }
  const attemptKind = known?.kind
  const confirmed = await confirmEvent(input.adapter, event, { direct: attemptKind !== undefined && isDirectPayment(attemptKind) }).catch((e: unknown) => {
    if ((e as { code?: string }).code !== 'event_mismatch') throw e
    return null
  })
  // The unique (provider, provider_event_id) key makes the recording idempotent: of two concurrent deliveries one inserts,
  // the other waits on that row and reads 'duplicate' once it commits (or inserts itself if the first rolled back).
  const result = await transaction(pool, async client => {
    const id = randomUUID()
    const inserted = await client.query(`INSERT INTO payment_events(id,provider,provider_event_id,status,amount_minor,currency,exponent,verified,confirmed,outcome,reason)
      VALUES($1,$2,$3,$4,$5,$6,$7,true,$8,$9,$10) ON CONFLICT DO NOTHING RETURNING id`,
    [id,event.provider,event.event_id,event.status,event.amount.minor,event.amount.currency,event.amount.exponent,confirmed !== null,confirmed ? 'accepted' : 'rejected',confirmed ? null : 'event_mismatch'])
    if (!inserted.rowCount) return { status: 200, outcome: 'duplicate' as const }
    if (!confirmed) return { status: 200, outcome: 'rejected' as const }
    // apply() re-reads and locks the order and the attempt, so what it applies is judged against their state now.
    await lockSettlementOf(client, confirmed)
    const outcome = await apply(client, { ...confirmed, event_id: event.event_id }, input.now)
    await client.query(`UPDATE payment_events SET outcome=$2,reason=$3,
      attempt_id=(SELECT id FROM payment_attempts WHERE provider=$4 AND provider_ref=$5) WHERE id=$1`,
    [id,outcome === 'rejected' ? 'rejected' : 'accepted',outcome === 'rejected' ? 'attempt_mismatch' : null,event.provider,event.provider_ref])
    return { status: 200, outcome, paid: outcome === 'accepted' && confirmed.status === 'succeeded' ? confirmed : null }
  })
  if ('paid' in result && result.paid) await closeSiblingAttempts(pool, input.adapter, result.paid)
  return { status: result.status, outcome: result.outcome }
}

/**
 * Once an attempt paid its order, any other attempt of that order must not stay payable. The provider call runs
 * after the settlement commit; one that fails is left for the reconciler, and a later success on it is recorded
 * as a duplicate charge (never ignored).
 */
async function closeSiblingAttempts(pool: Pool, adapter: PaymentAdapter, paid: Pick<ProviderEvent, 'provider' | 'provider_ref'>) {
  const siblings = (await pool.query(`SELECT s.* FROM payment_attempts a JOIN payment_attempts s ON s.order_id=a.order_id AND s.id<>a.id
    WHERE a.provider=$1 AND a.provider_ref=$2 AND a.status='succeeded' AND s.status IN ('created','redirected','pending','unknown')`,
  [paid.provider, paid.provider_ref])).rows
  await closeAttempts(pool, adapter, siblings, 'order_paid')
}

/**
 * Sales recorded a transfer that waits for finance: the card forms and hosted links still open for the order are closed, so the customer does not
 * pay twice. One that cannot be closed stays live for the reconciler, and a payment that still arrives settles the order beside the review.
 */
export async function closeAttemptsForReview(pool: Pool, adapter: PaymentAdapter, orderId: string) {
  const open = (await pool.query("SELECT * FROM payment_attempts WHERE order_id=$1 AND kind IN ('form','hosted_invoice') AND status = ANY($2::text[])", [orderId, LIVE_ATTEMPT_STATUSES])).rows
  await closeAttempts(pool, adapter, open, 'method_changed')
}

/**
 * The customer confirmed the deletion of its workspace: the card forms and links still open for its return are closed. One that cannot be closed, or is paid
 * meanwhile, opens nothing: its settlement sends the money back.
 */
export async function closeAttemptsForDeletion(pool: Pool, adapter: PaymentAdapter, customerId: string) {
  const open = (await pool.query(`SELECT a.* FROM payment_attempts a JOIN orders o ON o.id=a.order_id JOIN subscriptions s ON s.id=o.subscription_id
    WHERE s.customer_id=$1 AND ${reopensSql('o', 's')} AND a.kind IN ('form','hosted_invoice') AND a.status = ANY($2::text[])`, [customerId, LIVE_ATTEMPT_STATUSES])).rows
  await closeAttempts(pool, adapter, open, 'workspace_deletion')
}

async function closeAttempts(pool: Pool, adapter: PaymentAdapter, attempts: any[], reason: 'order_paid' | 'method_changed' | 'workspace_deletion') {
  for (const attempt of attempts) {
    if (attempt.kind === 'form') { await closeUnpaidFormAttempt(pool, adapter, attempt, reason); continue }
    if (!attempt.provider_ref || attempt.provider !== adapter.provider || attempt.mode !== adapter.mode || !adapter.cancelAttempt) continue
    try {
      await adapter.cancelAttempt(attempt.provider_ref)
      await pool.query("UPDATE payment_attempts SET status='canceled',updated_at=now() WHERE id=$1 AND status IN ('created','redirected','pending','unknown')", [attempt.id])
    } catch (error) {
      // The invoice stays payable until it expires; a payment on it later is recorded by the duplicate-charge path,
      // and the reconciler cancels it once it looks the attempt up again.
      console.error('[payments] could not cancel open attempt %s (%s)', attempt.id, logCode(error))
    }
  }
}

/**
 * The search for the payment of a form attempt that never reported back: the page puts the attempt id in the payment's metadata, the provider
 * lists payments by it, and every candidate is verified in full before it settles anything. A payment that settles closes the order's other
 * attempts like any paid payment. The search is bounded per attempt (see `form-payment-search.ts`) and runs only from the reconciler and at
 * the end of an attempt's lifetime, never in a request.
 */
const searchForFormPayment = (pool: Pool, adapter: PaymentAdapter, options: { ignoreGap?: boolean } = {}) => async (row: any) => {
  const outcome = await searchUnreportedFormPayment(pool, adapter, row, apply, options)
  if (outcome === 'settled') {
    const settled = (await pool.query('SELECT provider_ref FROM payment_attempts WHERE id=$1', [row.id])).rows[0]
    if (settled?.provider_ref) await closeSiblingAttempts(pool, adapter, { provider: adapter.provider, provider_ref: settled.provider_ref })
  }
  return outcome
}

/** `search` is for the reconciler only: a lookup that a customer's request triggers never asks the provider for a payment list. */
export async function lookup(pool: Pool, adapter: PaymentAdapter, row: any, options: { search?: boolean } = {}) {
  if (row.provider !== adapter.provider || row.mode !== adapter.mode) throw new CommercialHttpError('provider_mismatch', 409)
  if (row.kind === 'form' && !row.provider_ref) {
    // A payment carries no intent id, so its id normally arrives by the callback or a webhook. When neither came, the reconciler (and the end
    // of the attempt's lifetime) searches the provider's list by the attempt id in the metadata; what is found is verified like any other payment.
    const age = Date.now() - new Date(row.created_at).getTime()
    if (age >= FORM_ATTEMPT_LIFETIME_MS) await closeUnpaidFormAttempt(pool, adapter, row, 'expired', options.search ? searchForFormPayment(pool, adapter, { ignoreGap: true }) : undefined)
    else if (options.search && age >= FORM_SEARCH_MIN_AGE_MS && intentMayHoldPayment(row, await readIntent(adapter, row.provider_intent_ref))) await searchForFormPayment(pool, adapter)(row)
    return 'ignored' as const
  }
  // A direct payment has a payment id, not an invoice: the invoice endpoint would answer 404 for it.
  let event: ProviderEvent | null | undefined
  try {
    event = isDirectPayment(row.kind) ? (row.provider_ref ? await adapter.lookupPayment?.(row.provider_ref) : null)
      : row.provider_ref ? await adapter.lookupAttempt(row.provider_ref) : await adapter.lookupByAttemptId?.(row.id)
  } catch (error) {
    if (isDirectPayment(row.kind) && (error as { code?: string }).code === 'not_found' && await closeMissingDirectPayment(pool, row)) return 'ignored' as const
    throw error
  }
  if (!event) throw new CommercialHttpError('payment_unknown', 503)
  if (event.provider !== adapter.provider || event.merchant_account !== adapter.merchantAccount || event.live !== (adapter.mode === 'live')
    || (event.attempt_id && event.attempt_id !== row.id) || (row.provider_ref && event.provider_ref !== row.provider_ref)
    || Number(row.amount_minor) !== event.amount.minor || row.currency !== event.amount.currency || row.exponent !== event.amount.exponent)
    throw new CommercialHttpError('payment_mismatch', 409)
  // Timeout may have lost only the create response, not the provider-side attempt.
  await pool.query('UPDATE payment_attempts SET provider_ref=COALESCE(provider_ref,$2),updated_at=now() WHERE id=$1', [row.id,event.provider_ref])
  const outcome = await applyConfirmedEvent(pool, event)
  if (outcome === 'accepted' && event.status === 'succeeded') await closeSiblingAttempts(pool, adapter, event)
  // A pending answer changes nothing in the order, so it would leave an attempt parked as `unknown`
  // (a cancel that crashed before reaching the provider) unable to be paid or cancelled again.
  if (event.status === 'pending' && row.status === 'unknown')
    await pool.query("UPDATE payment_attempts SET status='pending',updated_at=now() WHERE id=$1 AND status='unknown'", [row.id])
  // A hosted invoice that is still payable while another attempt already paid the order must not stay payable.
  if (event.status === 'pending' && !isDirectPayment(row.kind) && row.provider_ref && adapter.cancelAttempt
    && (await pool.query('SELECT 1 FROM orders WHERE id=$1 AND paid_attempt_id IS NOT NULL AND paid_attempt_id<>$2', [row.order_id, row.id])).rowCount) {
    try {
      await adapter.cancelAttempt(row.provider_ref)
      await pool.query("UPDATE payment_attempts SET status='canceled',updated_at=now() WHERE id=$1 AND status IN ('created','redirected','pending','unknown')", [row.id])
    } catch (error) { console.error('[payments] could not cancel attempt %s of a paid order (%s)', row.id, logCode(error)) }
  }
  return outcome
}

/**
 * A direct payment the provider says does not exist never charged anyone, so it no longer blocks a new attempt. A saved-card charge is
 * created at the provider while the call is made, so it is declared missing a short while after it was last sent; a form payment has
 * more ways to be late and keeps the longer grace.
 */
const MISSING_CHARGE_GRACE_MS = 60 * 60_000
async function closeMissingDirectPayment(pool: Pool, row: any): Promise<boolean> {
  // Before the charge response arrived the reference is only our own attempt id, which proves nothing by itself:
  // wait out a grace period (the response may simply have been lost) before declaring it missing.
  const unproven = !row.provider_ref || row.provider_ref === row.id
  const sentAt = new Date(row.kind === 'saved_card' ? row.charge_sent_at ?? row.created_at : row.created_at).getTime()
  const grace = row.kind === 'saved_card' ? SAVED_CARD_MISSING_MINUTES * 60_000 : MISSING_CHARGE_GRACE_MS
  if (unproven && Date.now() - sentAt < grace) return false
  return transaction(pool, async client => {
    const closed = await client.query("UPDATE payment_attempts SET status='failed',updated_at=now() WHERE id=$1 AND status IN ('created','redirected','pending','unknown') RETURNING id", [row.id])
    if (!closed.rowCount) return false
    if (row.kind === 'saved_card') await client.query("UPDATE renewals SET status='invoiced' WHERE order_id=$1 AND status='charging'", [row.order_id])
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(),'system','payment.direct_payment_missing',row.order_id,'The provider has no such payment; the attempt was closed',JSON.stringify({ attempt_id: row.id, provider_ref: row.provider_ref })])
    return true
  })
}

/** A hosted invoice is created with this lifetime; past it, a live attempt may already be unpayable at the provider. */
const HOSTED_ATTEMPT_LIFETIME_MS = 30 * 60_000

/** What a new attempt row is: a hosted invoice, or a card form payment with what the customer asked and consented to. */
type NewAttempt = { kind: 'hosted_invoice' } | { kind: 'form'; save_card: boolean; consent_text_version: string | null; actor: string }
/** `actor` is the customer actor id of the person a card form is opened for: it is the consenting person when the form keeps the card. */
type AttemptInput = { order_id: string; customer_id: string; adapter: PaymentAdapter; returnOrigin: ReturnOrigin; actor?: string; now?: Date }

/** Locks the order, checks it can be paid and returns its live attempt, or reserves a new one of the given kind. */
function reserveAttempt(pool: Pool, input: AttemptInput, attemptId: string, spec: NewAttempt) {
  return transaction(pool, async client => {
    const order = (await client.query('SELECT * FROM orders WHERE id=$1 AND customer_id=$2 FOR UPDATE', [input.order_id,input.customer_id])).rows[0]
    if (!order) throw new CommercialHttpError('not_found', 404)
    if (order.payment_state !== 'awaiting_payment' || order.cancelled) throw new CommercialHttpError('payment_not_awaiting', 409)
    // Paying a return opens the workspace again, which a deletion under way would then take: the customer withdraws it first.
    if (await returnIsDeleting(client, order.id)) throw new CommercialHttpError('deletion_pending', 409)
    await assertNotUnderReview(client, { order_id: order.id })
    // A4/A7: never open a charge for a paid first order whose workspace could never invite anyone — the same predicate
    // fulfilment uses, with the subscription it will fulfil.
    if (isPaidFirstOrder({ kind: order.kind }, Number(order.due_now_minor), order.expected_applied_revision_id)) {
      const customer = (await client.query('SELECT * FROM customers WHERE id=$1', [input.customer_id])).rows[0]
      const subscription = (await client.query('SELECT id,tenant_id FROM subscriptions WHERE id=$1', [order.subscription_id])).rows[0]
      await requireReachableManager(client, customer, subscription)
    }
    if (spec.kind === 'form' && spec.save_card) await assertAutoRenewAllowed(client)
    const live = (await client.query('SELECT * FROM payment_attempts WHERE order_id=$1 AND status = ANY($2::text[])', [order.id, LIVE_ATTEMPT_STATUSES])).rows[0]
    if (live) return { row: live, fresh: false }
    const invoice = (await client.query("SELECT * FROM invoices WHERE order_id=$1 AND status='issued' ORDER BY created_at LIMIT 1 FOR UPDATE", [order.id])).rows[0]
    if (!invoice || Number(invoice.total_minor) <= 0) throw new CommercialHttpError('issued_invoice_required', 409)
    const form = spec.kind === 'form' ? spec : null
    const row = (await client.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,merchant_ref,amount_minor,currency,exponent,kind,save_card,consent_at,consent_text_version,opened_by)
      VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,CASE WHEN $11 THEN now() END,$12,$13) RETURNING *`,
    [attemptId,order.id,invoice.id,input.adapter.provider,input.adapter.mode,order.id,invoice.total_minor,invoice.currency,invoice.exponent,spec.kind,form?.save_card ?? false,form?.consent_text_version ?? null,form?.actor ?? null])).rows[0]
    return { row, fresh: true }
  })
}

type AttemptRequest = PaymentAttemptRequest
export async function createPaymentAttempt(pool: Pool, input: AttemptInput & { actor: string; request: AttemptRequest & { method: 'form' } }): Promise<FormPaymentSession>
export async function createPaymentAttempt(pool: Pool, input: AttemptInput & { request?: AttemptRequest & { method: 'hosted_invoice' } }): Promise<ReturnType<typeof paymentAttemptView>>
export async function createPaymentAttempt(pool: Pool, input: AttemptInput & { request?: AttemptRequest }): Promise<ReturnType<typeof paymentAttemptView> | FormPaymentSession> {
  if (input.request?.method === 'form') return createFormAttempt(pool, input, input.request)
  return createHostedAttempt(pool, input)
}

async function createHostedAttempt(pool: Pool, input: AttemptInput) {
  // The id is fixed before the reservation so an unusable origin fails before any write.
  const attemptId = randomUUID()
  const url = paymentReturnUrls(await input.returnOrigin(input.customer_id), attemptId)
  const reserve = () => reserveAttempt(pool, input, attemptId, { kind: 'hosted_invoice' })
  let reservation = await reserve()
  // An open card form must be closed before an invoice can be offered: only when no payment can exist for it.
  if (!reservation.fresh && reservation.row.kind === 'form') {
    await retireLiveFormAttempt(pool, input.adapter, reservation.row)
    reservation = await reserve()
  }
  // An invoice older than its lifetime may have expired unseen: ask the provider first, so an expired one is
  // closed (the order stays payable) and this call starts a fresh attempt instead of handing back a dead link.
  // At most one provider lookup per 5 seconds per attempt (the claim), and a failed lookup never blocks the
  // customer: the existing attempt is returned and the reconciler retries.
  if (!reservation.fresh && reservation.row.status !== 'unknown' && Date.now() - new Date(reservation.row.created_at).getTime() >= HOSTED_ATTEMPT_LIFETIME_MS) {
    const claimed = (await pool.query("UPDATE payment_attempts SET updated_at=now() WHERE id=$1 AND status IN ('created','redirected','pending') AND updated_at < now() - interval '5 seconds' RETURNING *", [reservation.row.id])).rows[0]
    if (claimed) {
      let looked = true
      try { await lookup(pool, input.adapter, claimed) } catch { looked = false /* the existing attempt is returned below */ }
      if (looked) reservation = await reserve()
    }
  }
  if (!reservation.fresh && reservation.row.status === 'unknown') {
    await lookup(pool, input.adapter, reservation.row)
    reservation = await reserve() // a closed attempt (missing token charge) no longer blocks a new one
  }
  if (!reservation.fresh) {
    return paymentAttemptView((await pool.query('SELECT * FROM payment_attempts WHERE id=$1', [reservation.row.id])).rows[0])
  }
  const row = reservation.row
  let opened
  try {
    const created = await input.adapter.createAttempt({ attempt_id: row.id,order_id: row.order_id,
      amount: { minor: Number(row.amount_minor),currency: row.currency,exponent: row.exponent }, description: `LiwanOS order ${row.order_id}`,
      success_url: url, back_url: url, callback_url: url, expires_at: new Date(Date.now()+HOSTED_ATTEMPT_LIFETIME_MS).toISOString() })
    opened = (await pool.query(`UPDATE payment_attempts SET provider_ref=$2,redirect_url=$3,
      status=CASE WHEN status='created' THEN 'redirected' ELSE status END,updated_at=now() WHERE id=$1 RETURNING *`, [row.id,created.provider_ref,created.redirect_url])).rows[0]
  } catch {
    await pool.query("UPDATE payment_attempts SET status='unknown',updated_at=now() WHERE id=$1 AND status='created'", [row.id])
    throw new CommercialHttpError('payment_unknown', 503)
  }
  // A transfer recorded while the link was being made found nothing to close at the provider.
  try { await assertNotUnderReview(pool, { order_id: row.order_id }) } catch (error) {
    await closeAttemptsForReview(pool, input.adapter, row.order_id)
    throw error
  }
  return paymentAttemptView(opened)
}

/**
 * Opens the card form for an order: one attempt row, one provider intent. A repeated request returns the open form again (the intent is
 * read back, or replaced on the same row when it was consumed, cancelled or is about to expire), and a live hosted invoice is closed
 * first, only when no payment can be on it. The browser gets the intent and the publishable key; the amount is the server's.
 */
async function createFormAttempt(pool: Pool, input: AttemptInput, request: AttemptRequest): Promise<FormPaymentSession> {
  const { adapter } = input
  if (!adapter.publishableKey) throw new CommercialHttpError('card_form_unavailable', 409)
  if (request.save_card && !request.consent_text_version) throw new CommercialHttpError('consent_required', 422)
  if (request.save_card && !isAcceptedConsentTextVersion(request.consent_text_version)) throw new CommercialHttpError('consent_version_unknown', 422)
  if (!input.actor) throw new Error('form_actor_required')
  const spec: Extract<NewAttempt, { kind: 'form' }> = { kind: 'form', save_card: request.save_card, consent_text_version: request.save_card ? request.consent_text_version ?? null : null, actor: input.actor }
  const callbackFor = async (attemptId: string) => paymentReturnUrls(await input.returnOrigin(input.customer_id), attemptId)
  for (let round = 0; round < 3; round++) {
    const attemptId = randomUUID()
    await callbackFor(attemptId) // an unusable origin fails before any write
    const reservation = await reserveAttempt(pool, input, attemptId, spec)
    if (reservation.fresh) {
      const session = await openFormIntent(pool, input, reservation.row, await callbackFor(attemptId), null)
      if (session) return session
      continue
    }
    const live = reservation.row
    if (live.kind === 'hosted_invoice') { await retireLiveHostedAttempt(pool, adapter, live); continue }
    if (live.kind !== 'form') throw new CommercialHttpError('payment_in_progress', 409)
    const session = await reenterFormAttempt(pool, input, live, spec, await callbackFor(live.id))
    if (session) return session
  }
  throw new CommercialHttpError('payment_unknown', 503)
}

/**
 * Creates the intent for an attempt row and stores its id and its callback secret, once and only while the attempt is still open: a
 * request that lost a race to another one (or to the attempt's expiry) cancels its own intent. It returns the winner's form, or null
 * when the attempt was closed meanwhile and the caller starts again. Every intent has a secret of its own, in the callback URL the
 * provider locks into it; opening a new intent clears the decline of the one before.
 */
async function openFormIntent(pool: Pool, input: AttemptInput, row: any, attemptUrl: string, previousRef: string | null): Promise<FormPaymentSession | null> {
  const secret = newCallbackSecret()
  let intent
  try {
    intent = await input.adapter.createIntent({ attempt_id: row.id, amount: { minor: Number(row.amount_minor), currency: row.currency, exponent: row.exponent }, callback_url: callbackWithSecret(attemptUrl, secret) })
  } catch { throw new CommercialHttpError('payment_unknown', 503) }
  const stored = (await pool.query(`UPDATE payment_attempts SET provider_intent_ref=$2,callback_secret=$4,declined_payment_ref=NULL,
      status=CASE WHEN status='created' THEN 'pending' ELSE status END,updated_at=now()
    WHERE id=$1 AND provider_ref IS NULL AND status = ANY($5::text[]) AND provider_intent_ref IS NOT DISTINCT FROM $3 RETURNING *`, [row.id, intent.id, previousRef, secret, LIVE_ATTEMPT_STATUSES])).rows[0]
  if (stored) return formSession(input.adapter, stored, intent)
  await cancelIntentQuietly(input.adapter, intent.id)
  const current = (await pool.query('SELECT * FROM payment_attempts WHERE id=$1', [row.id])).rows[0]
  if (!current || !LIVE_ATTEMPT_STATUSES.includes(current.status)) return null
  const winner = await readIntent(input.adapter, current.provider_intent_ref)
  if (!winner || !intentUsable(winner)) throw new CommercialHttpError('payment_unknown', 503)
  return formSession(input.adapter, current, winner)
}

/**
 * What the person asked for and consented to is recorded on the attempt, and only while no payment can be on it: while the intent is
 * still `created` or is known to hold none. A different person never gets another person's live client secret: the unused intent is
 * cancelled and a fresh one is opened for them with their own choice. An intent that may hold a payment is left alone and the call is refused.
 */
async function recordFormChoice(pool: Pool, live: any, spec: Extract<NewAttempt, { kind: 'form' }>): Promise<any | null> {
  if (live.opened_by === spec.actor && live.save_card === spec.save_card && live.consent_text_version === spec.consent_text_version) return live
  return (await pool.query(`UPDATE payment_attempts SET opened_by=$2,save_card=$3,consent_at=CASE WHEN $3 THEN now() END,consent_text_version=$4,updated_at=now()
    WHERE id=$1 AND provider_ref IS NULL RETURNING *`, [live.id, spec.actor, spec.save_card, spec.consent_text_version])).rows[0] ?? null
}

/**
 * The form for an attempt that is already open, or null when the attempt had to be closed and the caller starts again. An intent that
 * was fulfilled may hold a payment nobody has seen, so it is replaced only when its payment is known to have been declined; otherwise
 * the customer is told a payment is in progress, and the callback or webhook settles it.
 */
async function reenterFormAttempt(pool: Pool, input: AttemptInput, live: any, spec: Extract<NewAttempt, { kind: 'form' }>, callbackUrl: string): Promise<FormPaymentSession | null> {
  if (Date.now() - new Date(live.created_at).getTime() >= FORM_ATTEMPT_LIFETIME_MS) {
    await closeUnpaidFormAttempt(pool, input.adapter, live, 'expired')
    return null
  }
  if (live.provider_ref) {
    // A payment is already tied to this attempt: let the lookup settle it (the order is then no longer payable).
    await lookup(pool, input.adapter, live)
    return null
  }
  const intent = await readIntent(input.adapter, live.provider_intent_ref)
  // The same person with a form still open: the choice may change and the same form is handed back.
  if (live.opened_by === spec.actor && intent && intentUsable(intent)) {
    const row = await recordFormChoice(pool, live, spec)
    return row ? formSession(input.adapter, row, intent) : null
  }
  if (intentMayHoldPayment(live, intent)) throw new CommercialHttpError('payment_in_progress', 409)
  if (intent?.status === 'created') {
    const cancelled = await cancelIntentQuietly(input.adapter, intent.id)
    if (cancelled === 'not_cancelable') throw new CommercialHttpError('payment_in_progress', 409)
    if (cancelled === 'failed') throw new CommercialHttpError('payment_unknown', 503)
  }
  const row = await recordFormChoice(pool, live, spec)
  return row ? openFormIntent(pool, input, row, callbackUrl, live.provider_intent_ref) : null
}

/**
 * A card form is requested while a hosted invoice is open: look the invoice up first (a paid one settles and the order stops being payable),
 * then cancel it at the provider. An invoice that cannot be cancelled, or one whose provider reference is not known, may be paid, so it stays.
 */
async function retireLiveHostedAttempt(pool: Pool, adapter: PaymentAdapter, live: any) {
  try { await lookup(pool, adapter, live) } catch { throw new CommercialHttpError('payment_in_progress', 409) }
  const row = (await pool.query('SELECT * FROM payment_attempts WHERE id=$1', [live.id])).rows[0]
  if (!LIVE_ATTEMPT_STATUSES.includes(row.status)) return
  if (!row.provider_ref || !adapter.cancelAttempt) throw new CommercialHttpError('payment_in_progress', 409)
  try { await adapter.cancelAttempt(row.provider_ref) } catch { throw new CommercialHttpError('payment_in_progress', 409) }
  await pool.query("UPDATE payment_attempts SET status='canceled',updated_at=now() WHERE id=$1 AND status = ANY($2::text[])", [row.id, LIVE_ATTEMPT_STATUSES])
}

/**
 * A browser or provider return is a lookup hint, never evidence of payment: the provider lookup is the only
 * evidence, and settlement goes through the existing state machine. The claim throttles repeated returns
 * (and a flood from one attempt) to one provider lookup per 5 seconds; the reconciler retries a failed lookup.
 * A card form return may carry the payment id the provider put in the callback (`payment_hint`): it only names a payment to fetch.
 */
export async function verifyReturnedAttempt(pool: Pool, input: { attempt_id: string; customer_id: string; adapter: PaymentAdapter; payment_hint?: string }) {
  const owned = await pool.query('SELECT 1 FROM payment_attempts a JOIN orders o ON o.id=a.order_id WHERE a.id=$1 AND o.customer_id=$2', [input.attempt_id, input.customer_id])
  if (!owned.rowCount) throw new CommercialHttpError('not_found', 404)
  // A card form attempt that was closed unpaid may still be paid (the payer was in the middle of 3-D Secure): its return is looked at too.
  const claimed = (await pool.query(`UPDATE payment_attempts SET updated_at=now() WHERE id=$1
    AND (status IN ('redirected','pending','unknown') OR (kind='form' AND status='canceled' AND provider_ref IS NULL))
    AND updated_at < now() - interval '5 seconds' RETURNING *`, [input.attempt_id])).rows[0]
  if (claimed) {
    try {
      if (input.payment_hint !== undefined && claimed.kind === 'form' && !claimed.provider_ref) await settleReturnedFormPayment(pool, input.adapter, claimed, input.payment_hint)
      else await lookup(pool, input.adapter, claimed)
    } catch { /* the reconciler retries an unresolved lookup */ }
  }
  const order = (await pool.query('SELECT o.id,o.payment_state,o.fulfillment_state,a.status AS attempt_status FROM orders o JOIN payment_attempts a ON a.order_id=o.id WHERE a.id=$1', [input.attempt_id])).rows[0]
  return { order_id: order.id as string, payment_state: order.payment_state as string, fulfillment_state: order.fulfillment_state as string, attempt_status: order.attempt_status as string }
}

async function settleReturnedFormPayment(pool: Pool, adapter: PaymentAdapter, attempt: any, hint: string) {
  if (!isPaymentHint(hint)) { await rejectFormPayment(pool, 'hint', 'bad_shape', { attempt_id: attempt.id, order_id: attempt.order_id }); return }
  const resolved = await resolveFormPayment(pool, adapter, { payment_id: hint, source: 'hint', expect: attempt, settle: apply })
  if (resolved.outcome === 'settled') await closeSiblingAttempts(pool, adapter, { provider: adapter.provider, provider_ref: hint })
}

export type ReconciliationOutcome = 'accepted' | 'ignored' | 'rejected' | 'unknown' | 'mismatch' | 'provider_unavailable' | 'provider_error' | 'lookup_failed'

/** Lookup only: unresolved provider state never authorizes a replacement charge. */
export async function reconcileUnknownAttempts(pool: Pool, adapter: PaymentAdapter,
  options: { clock?: () => number; limit?: number } = {}) {
  const now = new Date((options.clock ?? Date.now)())
  const limit = Number.isFinite(options.limit) ? Math.max(1, Math.min(100, Math.floor(options.limit!))) : 20
  // Rotate even failed lookups before leaving the database, so one unreachable
  // invoice cannot monopolize every bounded batch. Recent reservations may still
  // be in flight at the provider; only inspect created rows after a crash grace.
  const rows = (await pool.query(`WITH candidates AS (
    SELECT id FROM payment_attempts
    WHERE status IN ('created','unknown','redirected','pending') AND provider=$1 AND mode=$2
      AND (status<>'created' OR created_at<=$3::timestamptz - interval '5 minutes')
    ORDER BY updated_at,created_at,id LIMIT $4 FOR UPDATE SKIP LOCKED
  ) UPDATE payment_attempts AS attempt SET updated_at=$3
    FROM candidates WHERE attempt.id=candidates.id RETURNING attempt.*`,
  [adapter.provider, adapter.mode, now, limit])).rows
  const results: { id: string; outcome: ReconciliationOutcome }[] = []
  for (const row of rows) {
    try { results.push({ id: row.id, outcome: await lookup(pool, adapter, row, { search: true }) }) }
    catch (error) {
      const code = (error as { code?: string } | null)?.code
      const outcome: ReconciliationOutcome = code === 'payment_unknown' || code === 'not_found' ? 'unknown'
        : code === 'payment_mismatch' || code === 'provider_mismatch' || code === 'event_mismatch' ? 'mismatch'
          : code === 'timeout' || code === 'provider_unreachable' ? 'provider_unavailable'
            : code === 'provider_error' || code === 'provider_not_configured' || code === 'key_mode_mismatch' ? 'provider_error'
              : 'lookup_failed'
      results.push({ id: row.id, outcome })
    }
  }
  return results
}
