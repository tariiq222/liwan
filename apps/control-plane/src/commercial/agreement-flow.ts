import type { PoolClient } from 'pg'
import {
  approvalReason, BUSINESS_TIME_ZONE, riyadhDate, type AgreementFlow, type AgreementLimit, type AgreementTerms, type CustomerAgreementFlow, type Money,
} from '@liwan/commercial-contracts'
import { agreementRecords, waitsForRenewalSql, type AgreementRecord } from './agreement-records.js'
import { neverPaidTrialSql } from './first-period.js'
import type { PriceBook } from './guide-prices.js'
import { invoiceDueSql, invoiceUnderReviewSql, transferRejectedSql } from './invoice-due.js'
import { RENEWAL_NOTICE_DAYS } from './notice-timings.js'
import { DOWNGRADE_REFUSED, USAGE_UNAVAILABLE } from './scheduled-agreement.js'
import { scheduledFit, type AboveUsage } from './scheduled-fit.js'
import { deletionClockRunningSql, tenantRetiringSql } from './tenant-deletion-read.js'
import { topupOrderSql } from './topup-order.js'
import { keptOpeningSql, OPENING_WARNING_HOURS, openingEndsSql, refundAtSql } from './opening-window.js'

/** Where each deal stands, worked out here alone: the console and the tenant render the answer. */

type Q = Pick<PoolClient, 'query'>
/** A paid order still queued or applying after this long is stalled. */
export const STALLED_HOURS = 24
/** Sales hears of a scheduled agreement the customer is above this many days before its day, as the customer does. */
const ABOVE_USAGE_DAYS = Math.max(...RENEWAL_NOTICE_DAYS)

/** Why the terms need the owner, or null. A price in another currency guides nothing. */
export const approvalReasonOf = (terms: AgreementTerms, { items, ai_default_units }: PriceBook) =>
  items.some(p => p.currency !== terms.currency || p.exponent !== terms.exponent) ? 'no_guide_price' : approvalReason(terms, items, ai_default_units)

/** The day the next renewal starts. One already invoiced, paid or not, is behind it. `s` is the alias of the subscription. */
const nextRenewalSql = (s: string) => `COALESCE((SELECT nr.period_end FROM renewals nr WHERE nr.subscription_id=${s}.id AND nr.kind='renewal' AND nr.status<>'superseded' AND nr.period_start=${s}.renewal_at),${s}.renewal_at)`

/** Whether the subscription of the customer ends at its period end, or its workspace is being deleted: no agreement starts, renews or is issued. `customer` is a qualified column. */
export const agreementsEndSql = (customer: string) => `(EXISTS (SELECT 1 FROM subscriptions es WHERE es.customer_id=${customer} AND es.cancel_requested_at IS NOT NULL)
  OR ${deletionClockRunningSql(customer)} OR ${tenantRetiringSql(customer)})`

/** A stored amount of a row, as the contract answers it. */
const moneySql = (alias: string, minor: string) => `jsonb_build_object('currency',${alias}.currency,'exponent',${alias}.exponent,'minor',${alias}.${minor})`

/**
 * The invoice money is under way for: the open one due first, and otherwise one whose transfer is claimed or under review. An issued agreement answers for its own,
 * and the active one for everything else the subscription owes. An AI balance is no agreement's money.
 */
const MONEY_SQL = `SELECT * FROM (SELECT mi.id AS invoice_id,mo.id AS order_id,mi.issued_at,${moneySql('mi','total_minor')} AS amount,(${invoiceDueSql('mi')} AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date::text AS due_on,
      LEAST((SELECT COALESCE(k.recorded_at,k.claimed_at) FROM bank_transfer_claims k WHERE k.invoice_id=mi.id AND (mi.status='issued' OR k.receipt_id IS NOT NULL)),
        (SELECT min(p.created_at) FROM payment_attempts p WHERE p.invoice_id=mi.id AND p.review_state='pending')) AS review_since,
      CASE WHEN ${transferRejectedSql('mi.id')} THEN GREATEST(mo.created_at,(SELECT x.created_at FROM invoice_due_extensions x WHERE x.invoice_id=mi.id)) END AS rejected_at
    FROM invoices mi JOIN orders mo ON mo.id=mi.order_id AND mo.subscription_id=s.id JOIN subscription_revisions mr ON mr.id=mo.target_revision_id JOIN agreements ma ON ma.id=mr.agreement_id
    WHERE mi.subscription_id=s.id AND NOT ${topupOrderSql('mo')} AND (mi.status='issued' OR (mi.status='paid' AND ${invoiceUnderReviewSql('mi.id')}))
      AND CASE a.status WHEN 'issued' THEN ma.id=a.id WHEN 'active' THEN ma.status<>'issued' ELSE false END) open_money
  ORDER BY review_since IS NOT NULL,due_on LIMIT 1`

/** What the record does not hold. The order is the one an issued agreement waits on. */
type Facts = {
  id: string; renews_on: string | null; trial_ends_at: Date | null; activated_at: Date | null; closed_at: Date | null
  paid_at: Date | null; returned_at: Date | null; stalled: boolean; opening: boolean; refund_at: Date | null; window_ends_at: Date | null
  order_amount: Money | null; order_invoice_id: string | null
  invoiced_at: Date | null; amount: Money | null; order_id: string | null; invoice_id: string | null; due_on: string | null; review_since: Date | null; rejected_at: Date | null
  deferred_at: Date | null; refusal: string | null; limit_key: string | null; limit_used: number | null; limit_agreed: number | null
  ending_since: Date | null; ends_on: string | null; retiring: boolean
}
const FACTS_SQL = `SELECT a.id,${nextRenewalSql('s')}::text AS renews_on,CASE WHEN s.state IN ('trialing','suspended') AND ${neverPaidTrialSql('s')} THEN s.trial_ends_at END AS trial_ends_at,
    (SELECT min(e.applied_at) FROM fulfillment_effects e JOIN orders eo ON eo.id=e.order_id JOIN subscription_revisions er ON er.id=eo.target_revision_id WHERE er.agreement_id=a.id) AS activated_at,
    CASE a.status WHEN 'superseded' THEN (SELECT min(e.created_at) FROM audit_events e WHERE e.customer_id=a.customer_id AND e.step='agreement.activated' AND (e.changes#>>'{agreement_version,to}')::int>a.version)
      ELSE (SELECT max(e.created_at) FROM audit_events e WHERE e.customer_id=a.customer_id AND e.subject=a.id::text AND e.step IN ('agreement.withdrawn','agreement.discarded','agreement.ended')) END AS closed_at,
    COALESCE(i.paid_at,o.created_at) AS paid_at,CASE WHEN o.id IS NOT NULL THEN ${moneySql('o','due_now_minor')} END AS order_amount,i.id AS order_invoice_id,
    (SELECT max(n.created_at) FROM invoice_adjustments n WHERE n.invoice_id=i.id AND n.kind='credit_note' AND n.status<>'void') AS returned_at,
    COALESCE(o.fulfillment_state IN ('failed','needs_intervention') OR COALESCE(i.paid_at,o.created_at) < now() - make_interval(hours => $3::int),false) AS stalled,
    COALESCE(${keptOpeningSql('o')},false) AS opening,${refundAtSql('o')} AS refund_at,${openingEndsSql('o')} AS window_ends_at,
    money.issued_at AS invoiced_at,money.amount,money.order_id,money.invoice_id,money.due_on,money.review_since,money.rejected_at,
    d.created_at AS deferred_at,d.metadata->>'refusal' AS refusal,d.changes#>>'{limit_key,to}' AS limit_key,(d.changes#>>'{limit_used,to}')::int AS limit_used,(d.changes#>>'{limit_agreed,to}')::int AS limit_agreed,
    LEAST(s.cancel_requested_at,gone.confirmed_at) AS ending_since,
    LEAST(CASE WHEN s.cancel_requested_at IS NOT NULL THEN s.renewal_at-1 END,((COALESCE(gone.deleting_at,gone.hold_until,gone.due_at)-interval '1 microsecond') AT TIME ZONE '${BUSINESS_TIME_ZONE}')::date)::text AS ends_on,
    ${tenantRetiringSql('a.customer_id')} AS retiring
  FROM unnest($1::uuid[],$2::uuid[]) asked(id,order_id) JOIN agreements a ON a.id=asked.id LEFT JOIN subscriptions s ON s.customer_id=a.customer_id
  LEFT JOIN orders o ON o.id=asked.order_id LEFT JOIN invoices i ON i.order_id=o.id
  LEFT JOIN LATERAL (${MONEY_SQL}) money ON true
  LEFT JOIN LATERAL (SELECT q.confirmed_at,q.due_at,q.hold_until,q.deleting_at FROM tenant_deletion_requests q WHERE q.customer_id=a.customer_id AND q.state IN ('confirmed','due','deleting','deleted')
    ORDER BY q.requested_at DESC LIMIT 1) gone ON true
  LEFT JOIN LATERAL (SELECT e.created_at,e.changes,e.metadata FROM audit_events e WHERE a.status='issued' AND e.customer_id=a.customer_id AND e.step='agreement.deferred' AND e.subject=a.id::text
    ORDER BY e.created_at DESC LIMIT 1) d ON true`

type Turn = Pick<AgreementFlow, 'turn' | 'next' | 'reason'> & { since: Date } & Partial<Pick<AgreementFlow, 'limit' | 'returned' | 'on' | 'amount' | 'order_id' | 'invoice_id'>>
const limitOf = ({ key, used, agreed, observed_at }: Omit<AboveUsage, 'fit'>): AgreementLimit => ({ key, used, agreed, observed_at: observed_at.toISOString() })

function draftTurn(record: AgreementRecord, why: ReturnType<typeof approvalReasonOf>): Turn {
  const { returned, approved_at, approved_digest, digest, terms_at } = record
  if (returned) return { turn: 'seller', next: 'revise', reason: 'returned', since: returned.at, returned: { ...returned, at: returned.at.toISOString() } }
  if (approved_digest === digest) return { turn: 'seller', next: 'issue', reason: 'approved', since: approved_at! }
  return why ? { turn: 'owner', next: 'approve', reason: why, since: terms_at } : { turn: 'seller', next: 'issue', reason: null, since: terms_at }
}

/** Money under way comes before anything else: finance looks at a transfer, and an open invoice waits for the customer, again after a rejection. Null when there is none. */
function moneyTurn({ invoiced_at, amount, order_id, invoice_id, due_on, review_since, rejected_at }: Facts, reason: 'trial' | null): Turn | null {
  if (!invoiced_at) return null
  const asked = { amount, order_id, invoice_id }
  if (review_since) return { turn: 'finance', next: 'review_transfer', reason: 'transfer_under_review', since: review_since, on: null, ...asked }
  return { turn: 'customer', next: 'pay', on: due_on, ...asked, ...(rejected_at ? { reason: 'transfer_rejected', since: rejected_at } : { reason, since: invoiced_at }) }
}

/** The last day of service of an agreement whose subscription ends or whose workspace is deleted. Nothing comes next, so nobody has a turn. Null when it goes on. */
function endingTurn({ created_at }: AgreementRecord, { ending_since, ends_on }: Facts): Turn | null {
  return ending_since && { turn: 'none', next: 'none', reason: 'ending', since: ending_since > created_at ? ending_since : created_at, on: ends_on }
}

function orderTurn(record: AgreementRecord, facts: Facts, now: Date): Turn {
  const paid = facts.paid_at ?? record.issued_at!, asked = { amount: facts.order_amount, order_id: record.order?.id ?? null, invoice_id: facts.order_invoice_id }
  if (record.order && !['paid', 'not_required'].includes(record.order.payment_state))
    return { turn: 'seller', next: withdrawRefusal(record.order) === null ? 'withdraw' : 'repair_delivery', reason: 'refunded', since: facts.returned_at ?? paid, ...asked }
  if (!facts.stalled) return { turn: 'system', next: 'deliver', reason: null, since: paid, ...asked }
  if (facts.opening) {
    // A deal paid to open a workspace is kept for its window. Its money goes back by itself only when nothing stands in the way, and only then is a day named.
    if (facts.refund_at) return { turn: 'seller', next: 'repair_delivery', reason: 'setup_delayed', since: paid, on: riyadhDate(facts.refund_at), ...asked }
    const overdue = facts.window_ends_at !== null && facts.window_ends_at <= now
    return { turn: 'seller', next: 'repair_delivery', reason: overdue ? 'setup_overdue' : 'setup_delayed', since: overdue ? facts.window_ends_at! : paid, ...asked }
  }
  return { turn: 'seller', next: 'repair_delivery', reason: 'delivery_stalled', since: paid, ...asked }
}

async function scheduledTurn(db: Q, record: AgreementRecord, facts: Facts, now: Date): Promise<Turn> {
  const { deferred_at, refusal, limit_key, limit_used, limit_agreed } = facts
  const fit = await scheduledFit(db, record, now), since = deferred_at ?? record.issued_at!, reason = deferred_at ? 'deferred' : null
  if (fit.fit === 'above') return { turn: 'customer', next: 'fit_usage', reason: reason ?? 'above_usage', since, limit: limitOf(fit) }
  // The workspace refused it for something that is not the customer's use, so waiting does not help.
  if (deferred_at && refusal !== DOWNGRADE_REFUSED && refusal !== USAGE_UNAVAILABLE) return { turn: 'seller', next: 'withdraw', reason: 'deferred', since }
  if (deferred_at && refusal === DOWNGRADE_REFUSED && fit.fit === 'unknown') return { turn: 'customer', next: 'fit_usage', reason: 'deferred', since,
    limit: limit_key === null ? null : limitOf({ key: limit_key, used: limit_used!, agreed: limit_agreed!, observed_at: deferred_at }) }
  return { turn: 'system', next: 'start_at_renewal', reason: reason ?? (fit.fit === 'unknown' ? 'usage_unknown' : null), since }
}

function activeTurn({ terms, issued_at }: AgreementRecord, facts: Facts): Turn {
  const since = facts.activated_at ?? issued_at!
  if (!facts.trial_ends_at) return { turn: 'system', next: 'none', reason: null, since }
  return { turn: 'system', next: terms.recurring_minor + terms.setup_fee_minor > 0 ? 'first_invoice' : 'none', reason: 'trial', since }
}

async function flowOf(db: Q, record: AgreementRecord, facts: Facts, book: PriceBook, now: Date): Promise<AgreementFlow> {
  const { status, terms } = record
  const answer = (stage: AgreementFlow['stage'], { since, limit = null, returned = null, on = null, amount = null, order_id = null, invoice_id = null, ...turn }: Turn): AgreementFlow =>
    ({ stage, ...turn, since: since.toISOString(), on, amount, order_id, invoice_id, limit, returned })
  const ending = endingTurn(record, facts)
  if (status === 'draft') {
    const turn = draftTurn(record, approvalReasonOf(terms, book))
    return answer(turn.turn === 'owner' ? 'awaiting_approval' : 'draft', ending ?? turn)
  }
  if (status !== 'issued' && status !== 'active') return answer(status, { turn: 'none', next: 'none', reason: null, since: facts.closed_at ?? record.issued_at ?? record.created_at })
  const scheduled = status === 'issued' && terms.starts === 'renewal', stage = scheduled ? 'scheduled' : status
  // Once the deletion runs the server takes no payment either, and none for a return from the moment the customer confirms it.
  const unpaidReturn = status === 'issued' && record.order?.kind === 'new' && record.order.payment_state === 'awaiting_payment'
  const first = (facts.retiring || unpaidReturn ? ending : null) ?? moneyTurn(facts, status === 'active' && facts.trial_ends_at ? 'trial' : null)
  if (first) return answer(stage, first)
  const on = status === 'active' && facts.trial_ends_at ? riyadhDate(facts.trial_ends_at) : facts.renews_on
  if (status === 'issued' && (record.order || !scheduled)) return answer(stage, { on: scheduled ? on : null, ...orderTurn(record, facts, now) })
  return answer(stage, ending ?? { on, ...(scheduled ? await scheduledTurn(db, record, facts, now) : activeTurn(record, facts)) })
}

/** The flow of each agreement, in the order given. */
export async function agreementFlows(db: Q, records: AgreementRecord[], book: PriceBook, now: Date): Promise<AgreementFlow[]> {
  if (!records.length) return []
  const facts = new Map((await db.query(FACTS_SQL, [records.map(r => r.id), records.map(r => r.order?.id ?? null), STALLED_HOURS])).rows.map(row => [row.id, row as Facts]))
  const flows: AgreementFlow[] = []
  for (const record of records) flows.push(await flowOf(db, record, facts.get(record.id)!, book, now))
  return flows
}

/** What the tenant is told of the same turn: what it has to do, or that it waits. Nothing of who holds the deal on the vendor's side. */
export function customerFlow({ turn, next, reason, since, on, amount, order_id, invoice_id, limit }: AgreementFlow, now: Date): CustomerAgreementFlow {
  const told = { since, on, amount, order_id, invoice_id, limit }
  // The customer is told the day the money goes back only once the setup has taken a day.
  if (reason === 'setup_overdue') return { turn: 'vendor', next: 'wait', reason, ...told }
  if (reason === 'setup_delayed') return { turn: 'vendor', next: 'wait', reason, ...told, on: now.getTime() - Date.parse(since) >= OPENING_WARNING_HOURS * 3_600_000 ? on : null }
  if (next === 'pay') return { turn: 'customer', next: 'pay', reason: null, ...told }
  if (next === 'review_transfer') return { turn: 'vendor', next: 'wait', reason: 'under_review', ...told }
  if (next === 'fit_usage') return { turn: 'customer', next, reason: reason === 'deferred' ? 'deferred' : 'above_usage', ...told }
  if (next === 'start_at_renewal') return { turn: 'none', next: 'wait', reason: reason === 'deferred' ? 'deferred' : null, ...told }
  if (next === 'deliver' || turn === 'seller') return { turn: 'vendor', next: 'wait', reason: reason === 'deferred' || reason === 'refunded' ? reason : null, ...told }
  return { turn: 'none', next: 'none', reason: reason === 'ending' ? 'ending' : null, ...told }
}

/**
 * Why an issued agreement cannot be withdrawn, from the state of its order, or null when it can. Paid is paid: what was bought is delivered or refunded, never
 * withdrawn, until its money went back undelivered. One that owes nothing is on its way.
 */
export function withdrawRefusal(order: AgreementRecord['order']): 'subscription_change_pending' | 'agreement_paid' | null {
  if (!order || order.payment_state === 'awaiting_payment') return null
  if (order.payment_state === 'not_required') return 'subscription_change_pending'
  if (order.payment_state !== 'refunded') return 'agreement_paid'
  return ['applying', 'applied'].includes(order.fulfillment_state) ? 'subscription_change_pending' : null
}

/** The scheduled agreements whose customer is above them in the days before they start: from the first renewal notice until the renewal day, which decides. `since` is when those days began. */
export async function agreementsAboveUsage(db: Q, now: Date): Promise<{ id: string; detail: string; since: string }[]> {
  const days = (await db.query(`SELECT * FROM (SELECT a.id,${nextRenewalSql('s')} AS day FROM agreements a JOIN subscriptions s ON s.customer_id=a.customer_id
      WHERE ${waitsForRenewalSql('a')} AND s.state IN ('active','past_due') AND NOT ${agreementsEndSql('s.customer_id')}) w
    CROSS JOIN LATERAL (SELECT ((w.day-$2::int)::timestamp AT TIME ZONE '${BUSINESS_TIME_ZONE}') AS since) window_start WHERE w.day>$1::date AND w.day<=$1::date+$2::int`, [riyadhDate(now), ABOVE_USAGE_DAYS])).rows
  const since = new Map<string, Date>(days.map(row => [row.id, row.since]))
  const found: { id: string; detail: string; since: string }[] = []
  for (const record of since.size ? await agreementRecords(db, 'a.id=ANY($1::uuid[])', [[...since.keys()]]) : []) {
    const fit = await scheduledFit(db, record, now)
    if (fit.fit === 'above') found.push({ id: record.id, detail: `${fit.key} ${fit.used}/${fit.agreed}`, since: since.get(record.id)!.toISOString() })
  }
  return found
}
