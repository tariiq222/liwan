import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import {
  addCadence, AGREEMENT_PAGE_SIZE, approvalReason, changeStartRefusal, endsTooEarly, guideAndFloorMinor, riyadhDate,
  type Agreement, type AgreementApproveRequest, type AgreementDiscardRequest, type AgreementDraft, type AgreementEdit, type AgreementIssueAnswer, type AgreementIssueRequest, type AgreementReturnRequest, type AgreementStatus, type AgreementTerms, type AgreementWithdrawRequest,
  type CatalogRelease, type CustomerAgreement, type CustomerAgreementAnswer, type EntitlementSnapshot, type Principal,
} from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { chargeOfAgreement, chargeOfChange, chargeOfTrial } from './agreement-charge.js'
import { agreementFlows, approvalReasonOf, customerFlow, withdrawRefusal } from './agreement-flow.js'
import {
  agreementRecord, agreementRecords, appliedAgreement, insertDraft, NOT_RETURNED, recordAgreementStep, replaceTerms, withdrawAgreement, type AgreementRecord,
} from './agreement-records.js'
import { asRefusal, compileLatest, compileTerms, targetOfAgreement } from './agreement-target.js'
import { getRelease } from './catalog-releases.js'
import { priceBook, type PriceBook } from './guide-prices.js'
import { CommercialHttpError } from './http-error.js'
import { digestOf } from './digest.js'
import { iso } from './date-only.js'
import { acceptOrderOn, assertOrderable, cancelOrder, hasReachableManager, orderView } from './orders.js'
import { closeReturned } from './paid-fulfillment-recovery.js'
import type { PaymentAdapter } from './payment-adapter.js'
import { currentPeriodOn } from './current-period.js'
import { restartSubscription } from './customer-return.js'
import { trialEndsAt } from './renewals.js'
import { lockCustomerDeletion } from './tenant-deletion.js'
import { assertCustomerNotRetiring, tenantDeletionOf } from './tenant-deletion-read.js'
import { assertDowngradeFitsUsage } from './usage.js'

/**
 * What sales does with an agreement: write a draft, have the owner approve what is under the floor, issue it, and withdraw one nobody paid. Every change
 * holds the customer first, the order every commercial writer locks in, so an edit, an approval, an issue, a payment and a withdrawal of one customer
 * follow each other.
 */
type Account = { account: number; principal: Principal }

const refusal = (code: string, status: number, field = 'body') => new CommercialHttpError(code, status, field)

/** The guide and the floor of these terms, or null when a price is missing or the prices are in another currency. */
function guideOf(terms: AgreementTerms, { items }: PriceBook): { guide_minor: number | null; floor_minor: number | null } {
  return items.some(p => p.currency !== terms.currency || p.exponent !== terms.exponent) ? { guide_minor: null, floor_minor: null } : guideAndFloorMinor(terms, items)
}
/** Whether the terms need the owner. Guide prices of another currency cannot judge them: `currency_mismatch`. */
function approvalNeeded(terms: AgreementTerms, book: PriceBook): boolean {
  try { return approvalReason(terms, book.items, book.ai_default_units) !== null } catch (error) { return asRefusal(error) }
}

type Q = Pick<PoolClient, 'query'>

/** The console's view of each record, in the order given. */
async function views(client: Q, records: AgreementRecord[], book: PriceBook, now = new Date()): Promise<Agreement[]> {
  const flows = await agreementFlows(client, records, book, now)
  return records.map((record, i) => {
    const { id, customer_id, version, origin, status, edit_revision, seller, terms, digest, approver, approved_at, approved_digest } = record
    return {
      id, customer_id, version, origin, status, edit_revision, seller, terms, digest, issued_at: iso(record.issued_at) as string | null, ...guideOf(terms, book),
      needs_approval: status === 'draft' && approvalReasonOf(terms, book) !== null,
      approval: approver && approved_digest === digest ? { by: approver, at: approved_at!.toISOString() } : null,
      // A transfer the customer reported or finance reviews settles first: the order is not cancelled under it.
      withdrawable: status === 'issued' && withdrawRefusal(record.order) === null && flows[i]!.next !== 'review_transfer',
      flow: flows[i]!, created_at: record.created_at.toISOString(),
    }
  })
}
const viewOf = async (client: Q, id: string, now?: Date) => (await views(client, [(await agreementRecord(client, id))!], await priceBook(client), now))[0]!

export async function listAgreements(pool: Pool, { customer_id = null, status = null, page = 1 }: { customer_id?: string | null; status?: AgreementStatus | null; page?: number }) {
  const where = '($1::uuid IS NULL OR a.customer_id=$1) AND ($2::text IS NULL OR a.status=$2)', params = [customer_id, status]
  const [records, count, book] = await Promise.all([
    agreementRecords(pool, where, [...params, AGREEMENT_PAGE_SIZE, (page - 1) * AGREEMENT_PAGE_SIZE], 'LIMIT $3 OFFSET $4'),
    pool.query(`SELECT count(*)::int AS total FROM agreements a WHERE ${where}`, params), priceBook(pool),
  ])
  return { items: await views(pool, records, book), total: count.rows[0].total as number }
}
/** The drafts that wait for the owner now. One sent back to sales does not. */
export async function draftsAwaitingApproval(db: Q): Promise<string[]> {
  const drafts = await agreementRecords(db, "a.status='draft'", [])
  if (!drafts.length) return []
  const book = await priceBook(db)
  return drafts.filter(draft => awaitsApproval(draft, book)).map(draft => draft.id)
}
/** Whether the draft cannot be issued before the owner approves it, and the owner did not answer yet. */
const awaitsApproval = (draft: AgreementRecord, book: PriceBook) => !draft.returned && draft.approved_digest !== draft.digest && approvalReasonOf(draft.terms, book) !== null
export async function getAgreement(pool: Pool, id: string): Promise<Agreement> {
  const record = await agreementRecord(pool, id)
  if (!record) throw refusal('not_found', 404)
  return (await views(pool, [record], await priceBook(pool)))[0]!
}

/** What the tenant reads of its own agreements: the one in force, and the one that has not taken effect. Nothing of the price behind it, who sold it or a draft. */
export async function customerAgreements(pool: Pool, customerId: string, now = new Date()): Promise<CustomerAgreementAnswer> {
  const records = await agreementRecords(pool, "a.customer_id=$1 AND a.status IN ('issued','active')", [customerId])
  const flows = await agreementFlows(pool, records, await priceBook(pool), now)
  const shown = (status: CustomerAgreement['status']): CustomerAgreement | null => {
    const at = records.findIndex(r => r.status === status), record = records[at]
    if (!record) return null
    const { catalog_release_id: _release, ...terms } = record.terms
    return { id: record.id, version: record.version, status, issued_at: record.issued_at!.toISOString(), flow: customerFlow(flows[at]!, now), ...terms }
  }
  return { active: shown('active'), pending: shown('issued') }
}

/** The subscription the terms change, and what it runs; null for a first deal, and for a customer who was cancelled, whose next deal is a first one again. */
async function runningOf(client: PoolClient, customerId: string, lock = false) {
  const subscription = (await client.query(`SELECT *,renewal_at::text AS renewal_on FROM subscriptions WHERE customer_id=$1${lock ? ' FOR UPDATE' : ''}`, [customerId])).rows[0] as Record<string, any> | undefined
  return { subscription, applied: subscription && subscription.state !== 'cancelled' ? await appliedAgreement(client, subscription.id) : null }
}

async function releaseOf(client: PoolClient, { catalog_release_id }: AgreementTerms): Promise<CatalogRelease> {
  try { return await getRelease(client, catalog_release_id) as unknown as CatalogRelease } catch (error) {
    throw error instanceof CommercialHttpError ? refusal(error.code, 422, 'catalog_release_id') : error
  }
}

/** Whether these terms can be sold to this customer at all, asked when they are written. */
async function assertSellable(client: PoolClient, customerId: string, terms: AgreementTerms, book: PriceBook, now: Date) {
  compileTerms(await releaseOf(client, terms), terms)
  await assertTerms(client, customerId, terms, book, now)
}
/** The day the first paid cycle of these terms starts. */
function billingStartsOn(terms: AgreementTerms, running: Record<string, any> | null, now: Date): string {
  if (terms.starts === 'renewal') return running!.renewal_on
  const trialEnd = running ? running.state === 'trialing' ? running.trial_ends_at : null : terms.trial_days ? trialEndsAt(terms.trial_days, now) : null
  return riyadhDate(trialEnd ? new Date(trialEnd) : now)
}
/** What a subscription may not take, asked again when they are issued: what it runs, or the prices, may have moved since. */
async function assertTerms(client: PoolClient, customerId: string, terms: AgreementTerms, book: PriceBook, now: Date) {
  const { subscription, applied } = await runningOf(client, customerId)
  if (applied && (applied.terms.currency !== terms.currency || applied.terms.exponent !== terms.exponent)) throw refusal('currency_mismatch', 422, 'currency')
  approvalNeeded(terms, book)
  // A first deal, and a change inside a trial, have no paid period whose end they could wait for.
  if (terms.starts === 'renewal' && (!applied || subscription!.state === 'trialing')) throw refusal('invalid', 422, 'starts')
  if (endsTooEarly(terms, billingStartsOn(terms, applied ? subscription! : null, now))) throw refusal('agreement_end_too_early', 422, 'end_date')
}
/** The same applications always make the same digest, in whatever order the form sent them. */
const ordered = (terms: AgreementTerms): AgreementTerms => ({ ...terms, apps: [...terms.apps].sort() })

/** Holds the customer of an agreement, then reads the agreement as it stands. */
async function locked(client: PoolClient, id: string): Promise<AgreementRecord> {
  await client.query('SELECT id FROM customers WHERE id=(SELECT customer_id FROM agreements WHERE id=$1) FOR UPDATE', [id])
  const record = await agreementRecord(client, id)
  if (!record) throw refusal('not_found', 404)
  return record
}
function assertDraft(record: AgreementRecord, editRevision: number) {
  if (record.status !== 'draft') throw refusal('agreement_not_draft', 409)
  if (record.edit_revision !== editRevision) throw refusal('revision_conflict', 409)
}

export async function createDraft(pool: Pool, { customer_id, terms: value }: AgreementDraft, { account, principal }: Account, now = new Date()): Promise<Agreement> {
  const terms = ordered(value)
  return transaction(pool, async client => {
    if (!(await client.query('SELECT 1 FROM customers WHERE id=$1 FOR UPDATE', [customer_id])).rowCount) throw refusal('not_found', 404)
    await assertCustomerNotRetiring(client, customer_id)
    if ((await agreementRecords(client, "a.customer_id=$1 AND a.status IN ('draft','issued')", [customer_id])).length) throw refusal('agreement_open', 409)
    const book = await priceBook(client)
    await assertSellable(client, customer_id, terms, book, now)
    const id = await insertDraft(client, { customer_id, seller: account, terms })
    await recordAgreementStep(client, 'agreement.created', (await agreementRecord(client, id))!, null, { actor: principal.actor_id, reason: 'vendor_decision' })
    return viewOf(client, id)
  })
}

export async function editDraft(pool: Pool, id: string, { edit_revision, terms: value }: AgreementEdit, now = new Date()): Promise<Agreement> {
  const terms = ordered(value)
  return transaction(pool, async client => {
    const record = await locked(client, id)
    await assertCustomerNotRetiring(client, record.customer_id)
    assertDraft(record, edit_revision)
    const book = await priceBook(client)
    await assertSellable(client, record.customer_id, terms, book, now)
    await replaceTerms(client, id, terms, awaitsApproval(record, book) && approvalReasonOf(terms, book) !== null)
    return viewOf(client, id)
  })
}

/** The draft an owner decides on, as it was shown: one edited since has another digest. */
async function lockedForOwner(client: PoolClient, id: string, { edit_revision, digest }: Pick<AgreementApproveRequest, 'edit_revision' | 'digest'>): Promise<AgreementRecord> {
  const record = await locked(client, id)
  await assertCustomerNotRetiring(client, record.customer_id)
  assertDraft(record, edit_revision)
  if (record.digest !== digest) throw refusal('revision_conflict', 409)
  return record
}

/** The owner approves the terms it was shown. Approving them again changes nothing. */
export async function approveAgreement(pool: Pool, id: string, { edit_revision, digest, reason }: AgreementApproveRequest, { account, principal }: Account): Promise<Agreement> {
  return transaction(pool, async client => {
    const record = await lockedForOwner(client, id, { edit_revision, digest })
    if (record.approved_digest !== digest) {
      await client.query(`UPDATE agreements SET approver_account_id=$2,approved_at=now(),approved_digest=digest,${NOT_RETURNED} WHERE id=$1`, [id, account])
      await recordAgreementStep(client, 'agreement.approved', record, record.status, { actor: principal.actor_id, reason: 'vendor_decision', metadata: { operator_reason: reason } })
    }
    return viewOf(client, id)
  })
}

/** The owner sends a draft that waits for approval back to sales with a reason. The next edit, or an approval, ends that; sending it back again changes nothing. */
export async function returnAgreement(pool: Pool, id: string, { edit_revision, digest, reason }: AgreementReturnRequest, { account, principal }: Account): Promise<Agreement> {
  return transaction(pool, async client => {
    const record = await lockedForOwner(client, id, { edit_revision, digest })
    if (!record.returned) {
      if (!awaitsApproval(record, await priceBook(client))) throw refusal('approval_not_required', 409)
      await client.query('UPDATE agreements SET returned_by_account_id=$2,returned_at=now(),return_reason=$3 WHERE id=$1', [id, account, reason])
      await recordAgreementStep(client, 'agreement.returned', record, record.status, { actor: principal.actor_id, reason: 'vendor_decision', metadata: { operator_reason: reason } })
    }
    return viewOf(client, id)
  })
}

/** Sales gives a draft up, which frees the customer for another deal. The customer never saw it. */
export async function discardDraft(pool: Pool, id: string, { edit_revision }: AgreementDiscardRequest, principal: Principal): Promise<Agreement> {
  return transaction(pool, async client => {
    const record = await locked(client, id)
    assertDraft(record, edit_revision)
    await client.query(`UPDATE agreements SET status='withdrawn',${NOT_RETURNED} WHERE id=$1`, [id])
    await recordAgreementStep(client, 'agreement.discarded', { ...record, status: 'withdrawn' }, 'draft', { actor: principal.actor_id, reason: 'vendor_decision' })
    return viewOf(client, id)
  })
}

type Issue = { record: AgreementRecord; key: string; editRevision: number; principal: Principal; now: Date }
type Running = { subscription: Record<string, any> | undefined; applied: AgreementRecord | null; snapshot: Record<string, any> | null }

/** Which trial of the customer this one is: the orders that started one, whatever came of it. */
const trialNumber = async (client: PoolClient, customerId: string): Promise<number> => (await client.query(`SELECT count(*)::int AS n FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id
  WHERE o.customer_id=$1 AND o.kind='new' AND o.payment_state='not_required' AND (r.snapshot->>'trial_days')::int>0`, [customerId])).rows[0].n

/** Places the one order of an agreement that starts now: a first deal, a trial, a change of what runs, or the return of a cancelled customer. */
async function placeOrder(client: PoolClient, { record, key, editRevision, principal, now }: Issue, { subscription, applied, snapshot }: Running, entitlement: EntitlementSnapshot) {
  const { terms } = record, today = riyadhDate(now), returning = subscription?.state === 'cancelled', trialEnd = !applied && terms.trial_days ? trialEndsAt(terms.trial_days, now) : null
  const at = subscription ? { id: subscription.id as string, revision: subscription.revision as number } : null
  const period = applied ? await currentPeriodOn(client, subscription as Parameters<typeof currentPeriodOn>[1], snapshot!)
    : { start: today, end: trialEnd ? riyadhDate(new Date(trialEnd)) : addCadence(today, terms.cadence, 1) }
  const charge = applied ? chargeOfChange(record, at!, { from: applied.terms, today, period, in_trial: subscription!.state === 'trialing' })
    : trialEnd ? chargeOfTrial(record, at, period) : chargeOfAgreement(record, at, { period, setup: true })
  const { order } = await acceptOrderOn(client, { expected_subscription_revision: charge.expected_subscription_revision, idempotency_key: key }, digestOf({ agreement_id: record.id, edit_revision: editRevision }), {
    charge, branches: null, topsUpOnly: async () => false, target: async () => targetOfAgreement(record.terms, entitlement, period, today), agreement_id: record.id, returning,
  }, principal, now)
  if (trialEnd) {
    if (returning) await restartSubscription(client, order, { to: 'trialing', today, trial_ends_at: trialEnd, renewal_at: period.end, actor: principal.actor_id, reason: 'vendor_decision' })
    else await client.query("UPDATE subscriptions SET state='trialing',trial_ends_at=$2,revision=revision+1 WHERE customer_id=$1", [record.customer_id, trialEnd])
    await client.query('INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,$2,$3,$4,$5,$6)',
      [randomUUID(), principal.actor_id, 'trial.started', record.customer_id, `Trial started by ${principal.kind}`, JSON.stringify({ agreement_id: record.id, trial_days: terms.trial_days })])
  }
  return order
}

/** An agreement that waits for the renewal day has no order yet; what would stop it is refused now all the same. */
async function assertSchedulable(client: PoolClient, { subscription, snapshot }: Running, entitlement: EntitlementSnapshot, now: Date) {
  if (subscription!.target_revision_id) throw refusal('subscription_change_pending', 409)
  await assertDowngradeFitsUsage(client, { tenant_id: subscription!.tenant_id, subscription_id: subscription!.id, previous: snapshot!.entitlement.features, target: entitlement.features, now })
}

/** The answer an issue already gave for this key, or null. A key names one agreement at one revision; using it for anything else is a conflict. */
async function issuedBefore(client: PoolClient, { record, key, editRevision }: Issue): Promise<AgreementIssueAnswer | null> {
  const order = (await client.query('SELECT * FROM orders WHERE customer_id=$1 AND idempotency_key=$2', [record.customer_id, key])).rows[0]
  if (record.issue_key !== key) {
    const used = order || (await client.query('SELECT 1 FROM agreements WHERE customer_id=$1 AND issue_key=$2', [record.customer_id, key])).rowCount
    if (used) throw refusal('idempotency_conflict', 409)
    return null
  }
  if (record.edit_revision !== editRevision) throw refusal('idempotency_conflict', 409)
  return { agreement: await viewOf(client, record.id), order: order ? orderView(order) : null, replay: true }
}

/** What a customer asked to delete does not open again: the request is withdrawn first. Asking for one takes the lock this issue holds, so the two follow each other. */
async function assertNoDeletionAsked(client: PoolClient, customerId: string) {
  if (await tenantDeletionOf(client, customerId)) throw refusal('deletion_pending', 409)
}

/**
 * Issues a draft, with its charge, its order and its invoice, in one transaction that holds the customer. For a cancelled customer it is the way back, which only
 * this route opens.
 */
export async function issueAgreement(pool: Pool, id: string, { edit_revision: editRevision, idempotency_key: key }: AgreementIssueRequest, principal: Principal, now = new Date()): Promise<AgreementIssueAnswer> {
  return transaction(pool, async client => {
    const owner = (await client.query('SELECT customer_id FROM agreements WHERE id=$1', [id])).rows[0]
    if (owner) await lockCustomerDeletion(client, owner.customer_id)
    const record = await locked(client, id), { customer_id, terms } = record
    const issue: Issue = { record, key, editRevision, principal, now }
    const before = await issuedBefore(client, issue)
    if (before) return before
    assertDraft(record, editRevision)
    await assertCustomerNotRetiring(client, customer_id)
    const book = await priceBook(client)
    await assertTerms(client, customer_id, terms, book, now)
    if (record.approved_digest !== record.digest && approvalNeeded(terms, book)) throw refusal('approval_required', 409)
    const { subscription, applied } = await runningOf(client, customer_id, true)
    const returning = subscription?.state === 'cancelled'
    if (returning) await assertNoDeletionAsked(client, customer_id)
    if (subscription) assertOrderable(subscription, now, returning)
    const snapshot = applied ? (await client.query('SELECT snapshot FROM subscription_revisions WHERE id=$1', [subscription!.applied_revision_id])).rows[0].snapshot : null
    const running: Running = { subscription, applied, snapshot }
    // The first delivery makes the workspace and invites its manager, whether a trial or a payment opens it.
    if (!applied && !await hasReachableManager(client, (await client.query('SELECT * FROM customers WHERE id=$1', [customer_id])).rows[0], subscription as { tenant_id?: string | null } | undefined)) throw refusal('admin_login_required', 422)
    const early = applied && changeStartRefusal({ from: applied.terms, to: terms, in_trial: subscription!.state === 'trialing' })
    if (early) throw refusal(early, 422, 'starts')
    const entitlement = await compileLatest(client, terms), scheduled = terms.starts === 'renewal'
    await client.query(`UPDATE agreements SET status='issued',issued_at=now(),issue_key=$2,${NOT_RETURNED} WHERE id=$1`, [id, key])
    if (scheduled) await assertSchedulable(client, running, entitlement, now)
    const order = scheduled ? null : await placeOrder(client, issue, running, entitlement)
    const trials = order && !applied && terms.trial_days ? await trialNumber(client, customer_id) : 1
    await recordAgreementStep(client, scheduled ? 'agreement.scheduled' : 'agreement.issued', { ...record, status: 'issued' }, 'draft', { actor: principal.actor_id, reason: 'vendor_decision' },
      { ...(scheduled ? { starts_on: { from: null, to: subscription!.renewal_on } } : {}), ...(trials > 1 ? { trial_number: { from: null, to: trials } } : {}) })
    return { agreement: await viewOf(client, id, now), order, replay: false }
  })
}

function assertWithdrawable(order: AgreementRecord['order']) {
  const code = withdrawRefusal(order)
  if (code) throw refusal(code, 409)
}

/** Closes the order of a deal whose money the provider gave back before anything was delivered. The caller holds the customer. */
async function releaseReturned(client: PoolClient, { id, subscription_id }: NonNullable<AgreementRecord['order']>) {
  await client.query('SELECT 1 FROM subscriptions WHERE id=$1 FOR UPDATE', [subscription_id])
  const order = (await client.query('SELECT * FROM orders WHERE id=$1 FOR UPDATE', [id])).rows[0]
  assertWithdrawable(order)
  await closeReturned(client, order)
}

/** Takes back an issued agreement nobody paid, or whose money went back undelivered, through the cancellation of its order when it has one, which voids the invoice. */
export async function withdrawIssued(pool: Pool, id: string, { edit_revision, reason }: AgreementWithdrawRequest, principal: Principal, adapter?: PaymentAdapter): Promise<Agreement> {
  const order = await transaction(pool, async client => {
    const record = await locked(client, id)
    if (record.status !== 'issued') throw refusal('agreement_not_issued', 409)
    if (record.edit_revision !== edit_revision) throw refusal('revision_conflict', 409)
    assertWithdrawable(record.order)
    if (record.order?.payment_state === 'awaiting_payment') return record.order
    if (record.order) await releaseReturned(client, record.order)
    await withdrawAgreement(client, record, { actor: principal.actor_id, reason: 'vendor_decision', metadata: { operator_reason: reason } })
    return null
  })
  if (order) try { await cancelOrder(pool, { order_id: order.id, principal, reason, adapter }) } catch (error) {
    // Paid between the two: say so, rather than that its order cannot be cancelled.
    if (error instanceof CommercialHttpError && error.code === 'order_not_cancellable') assertWithdrawable((await agreementRecord(pool, id))!.order)
    throw error
  }
  return getAgreement(pool, id)
}
