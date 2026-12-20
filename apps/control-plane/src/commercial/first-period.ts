import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { addCadence, riyadhDate } from '@liwan/commercial-contracts'
import { freeDaysForReturn } from './customer-return.js'

/**
 * A first deal with no trial buys a whole period from the day it is paid, however long it waited; the invoice keeps the dates printed on it. A paid
 * renewal row holds that period, so its delivery and every later reader take it from one place. An order that pays again for what was delivered
 * (`delivered`) keeps the period it was delivered with. A deal refunded before its delivery and sold again on the same day leaves its period to the new one,
 * and so does the earlier life of a customer who returns.
 */
export async function startFirstPaidPeriod(client: Pick<PoolClient, 'query'>, order: { id: string; kind: string; subscription_id: string; target_revision_id: string; replaces_order_id: string | null }, { invoice_id, now, delivered }: { invoice_id: string; now: Date; delivered: boolean }): Promise<void> {
  const { rows: [sold] } = await client.query(`SELECT r.snapshot->'cadence' AS cadence,COALESCE((SELECT n.period_start::text FROM renewals n WHERE n.order_id=$2),r.snapshot->>'period_start') AS start
    FROM subscription_revisions r WHERE r.id=$1`, [order.target_revision_id, order.replaces_order_id])
  const start = delivered ? sold.start : riyadhDate(now)
  if (!delivered) await freeDaysForReturn(client, order, start)
  await client.query(`INSERT INTO renewals(id,subscription_id,period_start,period_end,status,order_id,invoice_id) VALUES($1,$2,$3,$4,'paid',$5,$6)
    ON CONFLICT(subscription_id,period_start,kind) WHERE status<>'superseded' DO UPDATE SET period_end=excluded.period_end,status='paid',order_id=excluded.order_id,invoice_id=excluded.invoice_id`,
    [randomUUID(), order.subscription_id, start, addCadence(start, sold.cadence, 1), order.id, invoice_id])
}

/**
 * Whether something created at that moment belongs to the life the subscription is in now. A customer who was cancelled and returned starts again: nothing it
 * had, paid or was given before counts. `subscription` is the alias of its row.
 */
export const inThisLifeSql = (createdAt: string, subscription: string) => `${createdAt}>=COALESCE(${subscription}.restarted_at,'-infinity')`

/**
 * A trial's first invoice is a renewal like any other: the first one of a subscription that had a trial. These predicates are the one place that
 * says so, so no order, invoice or state needs a mark of its own. `trial_ends_at` stays after the trial, which is what they read.
 */

/** Whether a subscription had a trial and has paid no period yet. `subscription` is the alias of its row. */
export const neverPaidTrialSql = (subscription: string) => `(${subscription}.trial_ends_at IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM renewals pr WHERE pr.subscription_id=${subscription}.id AND pr.status='paid' AND ${inThisLifeSql('pr.created_at', subscription)}))`

/** Whether the order collects the first period after a trial. The customer agreed to renewals, not to this one, so no saved card is charged for it. */
export const collectsFirstPeriodSql = (orderId: string) => `EXISTS (SELECT 1 FROM renewals fr JOIN subscriptions fs ON fs.id=fr.subscription_id
  WHERE fr.order_id=${orderId} AND fr.status<>'superseded' AND fs.trial_ends_at IS NOT NULL AND ${inThisLifeSql('fr.created_at', 'fs')}
    AND NOT EXISTS (SELECT 1 FROM renewals er WHERE er.subscription_id=fr.subscription_id AND er.status<>'superseded' AND er.period_start<fr.period_start AND ${inThisLifeSql('er.created_at', 'fs')}))`

/** The first invoice is issued this long before the trial ends, or at once for a shorter trial. */
export const FIRST_INVOICE_DAYS = 7
/** A first invoice issued after the trial's end falls due this long after it is issued. */
export const LATE_FIRST_INVOICE_DAYS = 3
/** A first invoice still unpaid this long after it fell due is voided and the subscription ends (a published promise). */
export const FIRST_INVOICE_VOID_DAYS = 30
