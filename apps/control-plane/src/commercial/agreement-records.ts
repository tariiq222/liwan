import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import type { AgreementStatus, AgreementTerms, ChargeTarget, ProcessChanges, ProcessReason, ProcessStep } from '@liwan/commercial-contracts'
import { digestOf } from './lifecycle.js'
import { recordStep } from './process-log.js'

/** The agreement rows and the one way their state moves. Writing a draft, approving and issuing it are in `agreements.ts`; the orders, the receipts and the end of a subscription move it here. */
type Q = Pick<PoolClient, 'query'>

/** An agreement as it is stored, with its applications and the names its console view shows. */
export type AgreementRecord = {
  id: string; customer_id: string; version: number; origin: 'deal' | 'conversion'; status: AgreementStatus; edit_revision: number; digest: string
  seller: { id: number; display_name: string } | null; approver: { id: number; display_name: string } | null
  approved_at: Date | null; approved_digest: string | null; issued_at: Date | null; issue_key: string | null; created_at: Date
  /** The order an issued agreement waits on; null while it waits for the renewal day, and once it was delivered. */
  order: { id: string; payment_state: string; fulfillment_state: string; subscription_id: string } | null
  terms: AgreementTerms
}

const account = (alias: string) => `CASE WHEN ${alias}.id IS NOT NULL THEN jsonb_build_object('id',${alias}.id,'display_name',${alias}.display_name) END`
const RECORD_SQL = `SELECT a.*,a.end_date::text AS end_on,${account('seller')} AS seller,${account('approver')} AS approver,
    ARRAY(SELECT app_id FROM agreement_applications p WHERE p.agreement_id=a.id ORDER BY app_id) AS apps,
    CASE WHEN a.status='issued' THEN (SELECT jsonb_build_object('id',o.id,'payment_state',o.payment_state,'fulfillment_state',o.fulfillment_state,'subscription_id',o.subscription_id)
      FROM orders o JOIN subscription_revisions r ON r.id=o.target_revision_id WHERE r.agreement_id=a.id AND NOT o.cancelled ORDER BY o.created_at DESC LIMIT 1) END AS live_order
  FROM agreements a LEFT JOIN vendor_accounts seller ON seller.id=a.seller_account_id LEFT JOIN vendor_accounts approver ON approver.id=a.approver_account_id`

const recordOf = (row: Record<string, any>): AgreementRecord => ({
  id: row.id, customer_id: row.customer_id, version: row.version, origin: row.origin, status: row.status, edit_revision: row.edit_revision, digest: row.digest,
  seller: row.seller, approver: row.approver, approved_at: row.approved_at, approved_digest: row.approved_digest, issued_at: row.issued_at, issue_key: row.issue_key, created_at: row.created_at, order: row.live_order,
  terms: {
    catalog_release_id: row.catalog_release_id, apps: row.apps, users: row.users, storage_mb: row.storage_mb, extra_branches: row.extra_branches,
    ai_allowance_units: row.ai_allowance_units === null ? null : Number(row.ai_allowance_units), trial_days: row.trial_days,
    cadence: { unit: row.cadence_unit, count: row.cadence_count }, term_months: row.term_months, end_date: row.end_on,
    recurring_minor: Number(row.recurring_minor), setup_fee_minor: Number(row.setup_fee_minor), currency: row.currency, exponent: row.exponent, starts: row.starts,
  },
})

/** Agreements by a condition on `a`, newest first. `suffix` pages or locks them. */
export async function agreementRecords(client: Q, where: string, params: unknown[], suffix = ''): Promise<AgreementRecord[]> {
  return (await client.query(`${RECORD_SQL} WHERE ${where} ORDER BY a.created_at DESC,a.version DESC,a.id ${suffix}`, params)).rows.map(recordOf)
}
export const agreementRecord = async (client: Q, id: string): Promise<AgreementRecord | null> => (await agreementRecords(client, 'a.id=$1', [id]))[0] ?? null

/** The agreement a subscription runs on, or null before its first delivery. It stays the one it ran on once the subscription ended. */
export const appliedAgreement = async (client: Q, subscriptionId: string): Promise<AgreementRecord | null> =>
  (await agreementRecords(client, 'a.id=(SELECT r.agreement_id FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1)', [subscriptionId]))[0] ?? null

/** Whether an issued agreement waits for a renewal day: none of its orders stands. One the workspace refused was cancelled, so the agreement waits again. `agreement` is its alias. */
export const waitsForRenewalSql = (agreement: string) => `(${agreement}.status='issued' AND ${agreement}.starts='renewal'
  AND NOT EXISTS (SELECT 1 FROM subscription_revisions wr JOIN orders wo ON wo.target_revision_id=wr.id WHERE wr.agreement_id=${agreement}.id AND NOT wo.cancelled))`
/** The id of the issued agreement that waits for the renewal day, or null. `subscription` is the alias of the subscription. */
export const scheduledAgreementSql = (subscription: string) => `(SELECT w.id FROM agreements w WHERE w.customer_id=${subscription}.customer_id AND ${waitsForRenewalSql('w')})`
export const scheduledAgreement = async (client: Q, subscriptionId: string): Promise<AgreementRecord | null> =>
  (await agreementRecords(client, `a.id=(SELECT ${scheduledAgreementSql('s')} FROM subscriptions s WHERE s.id=$1)`, [subscriptionId]))[0] ?? null

export type Mover = { actor: string; reason: ProcessReason; metadata?: Record<string, unknown> }
/** One step of an agreement in the customer's log. `from` is the state it left, null for a new one; `more` is what this step alone says. */
export function recordAgreementStep(client: Q, step: ProcessStep, agreement: AgreementRecord, from: AgreementStatus | null, { actor, reason, metadata }: Mover, more: ProcessChanges = {}) {
  const { terms } = agreement, said = (to: string | number | null) => ({ from: null, to })
  const changes: ProcessChanges = {
    agreement_id: said(agreement.id), agreement_version: said(agreement.version), agreement_status: { from, to: agreement.status },
    recurring_minor: said(terms.recurring_minor), setup_fee_minor: said(terms.setup_fee_minor), users: said(terms.users), storage_mb: said(terms.storage_mb),
    extra_branches: said(terms.extra_branches), app_count: said(terms.apps.length), ai_allowance_units: said(terms.ai_allowance_units), trial_days: said(terms.trial_days), ...more,
  }
  return recordStep(client, { step, actor, customer_id: agreement.customer_id, subject: agreement.id, reason, changes, metadata })
}

const MOVED = { active: 'agreement.activated', withdrawn: 'agreement.withdrawn', ended: 'agreement.ended' } as const
/** Moves an agreement and writes its step. The caller holds the customer or the subscription. */
async function move(client: Q, agreement: AgreementRecord, to: keyof typeof MOVED, by: Mover): Promise<void> {
  await client.query('UPDATE agreements SET status=$2 WHERE id=$1', [agreement.id, to])
  await recordAgreementStep(client, MOVED[to], { ...agreement, status: to }, agreement.status, by)
}

/** Whether an order that still stands asked for the setup fee of this agreement: each agreement bills its own once. */
export const setupFeeBilled = async (client: Q, agreementId: string): Promise<boolean> => Boolean((await client.query(`SELECT 1 FROM orders o JOIN charges c ON c.id=o.charge_id
  WHERE NOT o.cancelled AND o.customer_id=(SELECT customer_id FROM agreements WHERE id=$1)
    AND c.payload->'lines' @> jsonb_build_array(jsonb_build_object('kind','onboarding','source_id',$1::text)) LIMIT 1`, [agreementId])).rowCount)
/** Whether the first period after a trial costs something: the agreed amount, or the setup fee billed with it. `revision` is the alias of the applied revision. */
export const firstPeriodOwesSql = (revision: string) => `(SELECT oa.recurring_minor+oa.setup_fee_minor>0 FROM agreements oa WHERE oa.id=${revision}.agreement_id)`

/** The agreement of a delivered revision takes effect and replaces the one before it. A revision that keeps its agreement changes nothing. Returns whether the AI allowance changed with it. */
export async function activateAgreement(client: Q, agreementId: string, reason: ProcessReason): Promise<boolean> {
  const agreement = (await agreementRecord(client, agreementId))!
  if (agreement.status !== 'issued') return false
  const [previous] = await agreementRecords(client, "a.customer_id=$1 AND a.status='active'", [agreement.customer_id])
  if (previous) await client.query("UPDATE agreements SET status='superseded' WHERE id=$1", [previous.id])
  await move(client, agreement, 'active', { actor: 'system:billing', reason })
  return (previous?.terms.ai_allowance_units ?? null) !== agreement.terms.ai_allowance_units
}

/** The agreement of a revision that will not be delivered is no longer offered. One already in force stays. */
export async function withdrawAgreementOf(client: Q, revisionId: string, by: Mover): Promise<void> {
  const [agreement] = await agreementRecords(client, "a.status='issued' AND a.id=(SELECT agreement_id FROM subscription_revisions WHERE id=$1)", [revisionId])
  if (agreement) await move(client, agreement, 'withdrawn', by)
}
export const withdrawAgreement = (client: Q, agreement: AgreementRecord, by: Mover) => move(client, agreement, 'withdrawn', by)

/** The subscription ended: what it ran on has ended, and what was issued for it is withdrawn, unless it is on its way to the workspace now. A delivery that failed is not tried again. A draft stays. */
export async function endAgreements(client: Q, subscription: { id: string; customer_id: string }, by: Mover): Promise<void> {
  const open = await agreementRecords(client, `a.customer_id=$1 AND (a.status='active' OR (a.status='issued'
    AND NOT EXISTS (SELECT 1 FROM subscriptions s JOIN subscription_revisions r ON r.id=s.target_revision_id JOIN orders o ON o.target_revision_id=r.id
      WHERE s.id=$2 AND r.agreement_id=a.id AND NOT o.cancelled AND o.fulfillment_state IN ('queued','applying','needs_intervention'))))`, [subscription.customer_id, subscription.id])
  for (const agreement of open) await move(client, agreement, agreement.status === 'active' ? 'ended' : 'withdrawn', by)
}

/** A trial given more time after it ended runs on the agreement it had. Its own step says it was reopened. */
export const reopenAgreement = (client: Q, subscriptionId: string) =>
  client.query("UPDATE agreements a SET status='active' FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id WHERE s.id=$1 AND a.id=r.agreement_id AND a.status='ended'", [subscriptionId])

const TERM_COLUMNS = 'catalog_release_id,users,storage_mb,extra_branches,ai_allowance_units,trial_days,cadence_unit,cadence_count,term_months,end_date,recurring_minor,setup_fee_minor,currency,exponent,starts'
const termValues = (t: AgreementTerms) => [t.catalog_release_id, t.users, t.storage_mb, t.extra_branches, t.ai_allowance_units, t.trial_days, t.cadence.unit, t.cadence.count, t.term_months, t.end_date,
  t.recurring_minor, t.setup_fee_minor, t.currency, t.exponent, t.starts]
const storeApplications = (client: Q, id: string, apps: string[]) => client.query('INSERT INTO agreement_applications(agreement_id,app_id) SELECT $1,unnest($2::text[])', [id, apps])

/** Writes a new draft with the customer's next version. The caller holds the customer. */
export async function insertDraft(client: Q, { customer_id, seller, terms }: { customer_id: string; seller: number | null; terms: AgreementTerms }): Promise<string> {
  const id = randomUUID()
  await client.query(`INSERT INTO agreements(id,customer_id,version,origin,seller_account_id,digest,${TERM_COLUMNS})
    VALUES($1,$2,(SELECT COALESCE(max(version),0)+1 FROM agreements WHERE customer_id=$2),$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20)`,
  [id, customer_id, seller === null ? 'conversion' : 'deal', seller, digestOf(terms), ...termValues(terms)])
  await storeApplications(client, id, terms.apps)
  return id
}

/** Replaces the terms of a draft. Whatever was approved were the old ones, so the approval goes. */
export async function replaceTerms(client: Q, id: string, terms: AgreementTerms): Promise<void> {
  await client.query(`UPDATE agreements SET edit_revision=edit_revision+1,approver_account_id=NULL,approved_at=NULL,approved_digest=NULL,digest=$2,
    (${TERM_COLUMNS})=ROW($3::uuid,$4::int,$5::int,$6::int,$7::bigint,$8::int,$9::text,$10::int,$11::int,$12::date,$13::bigint,$14::bigint,$15::text,$16::int,$17::text) WHERE id=$1`, [id, digestOf(terms), ...termValues(terms)])
  await client.query('DELETE FROM agreement_applications WHERE agreement_id=$1', [id])
  await storeApplications(client, id, terms.apps)
}

/** What a quote sold, kept as an agreement nobody negotiated. It leaves with the quotes (F2-3). */
export async function recordConversion(client: Q, customerId: string, target: ChargeTarget): Promise<string> {
  const id = await insertDraft(client, { customer_id: customerId, seller: null, terms: {
    catalog_release_id: target.entitlement.catalog_release_id, apps: target.apps, users: target.users, storage_mb: target.storage_mb,
    extra_branches: Math.max(target.extra_branch_count, target.included_extra_branches), ai_allowance_units: null, trial_days: target.trial_days, cadence: target.cadence,
    term_months: null, end_date: target.term_end, recurring_minor: target.recurring_minor, setup_fee_minor: 0, currency: target.currency, exponent: target.exponent, starts: 'now' } })
  await client.query("UPDATE agreements SET status='issued',issued_at=now() WHERE id=$1", [id])
  return id
}
