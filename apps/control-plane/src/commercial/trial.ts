import type { Pool } from 'pg'
import { riyadhDate } from '@liwan/commercial-contracts'
import { transaction } from '../db.js'
import { CommercialHttpError } from './http-error.js'
import { trialEndsAt } from './renewals.js'
import { lockCustomerOf } from './form-payments.js'
import { USED_PERIOD_UNPAID, usedPeriodUnpaidSql } from './invoice-due.js'
import { neverPaidTrialSql } from './first-period.js'
import { returnUnderWaySql } from './customer-return.js'
import { withdrawFirstInvoice } from './renewal-void.js'
import { recordStep } from './process-log.js'
import { reopenAgreement } from './agreement-records.js'

const TRIAL_STATES = ['trialing', 'suspended', 'cancelled']
/**
 * Vendor only: more trial time, for a running trial or for one that is over, read-only or cancelled, as long as no period was ever paid. It counts
 * from the trial's end, or from now when that has passed. The unpaid first invoice is taken back and the renewal run issues it again for the new end.
 * The workspace needs no new date; its status sync opens it when it was read-only. A vendor suspension stays until the vendor lifts it. A new agreement on its
 * way to a customer who returns is delivered or withdrawn first.
 */
export async function extendTrial(pool: Pool, input: { subscription_id: string; days: number; reason: string; actor: string; now?: Date }) {
  const now = input.now ?? new Date()
  return transaction(pool, async client => {
    await lockCustomerOf(client, input.subscription_id)
    const sub = (await client.query(`SELECT s.*,${neverPaidTrialSql('s')} AS never_paid,${usedPeriodUnpaidSql('s.id')} AS used_unpaid,${returnUnderWaySql('s')} AS returning FROM subscriptions s WHERE s.id=$1 FOR UPDATE OF s`, [input.subscription_id])).rows[0]
    if (sub?.never_paid && sub.used_unpaid) throw new CommercialHttpError(USED_PERIOD_UNPAID, 409)
    if (!sub || !sub.never_paid || !TRIAL_STATES.includes(sub.state)) throw new CommercialHttpError('trial_not_active', 409)
    if (sub.returning) throw new CommercialHttpError('subscription_change_pending', 409)
    const reopened = sub.state !== 'trialing'
    await withdrawFirstInvoice(client, sub.id)
    const until = new Date(trialEndsAt(input.days, new Date(Math.max(new Date(sub.trial_ends_at).getTime(), now.getTime()))))
    await client.query(`UPDATE subscriptions SET state='trialing',trial_ends_at=$2,renewal_at=$3,grace_ends_at=NULL,billing_blocked_at=NULL,revision=revision+1 WHERE id=$1`, [sub.id, until, riyadhDate(until)])
    await reopenAgreement(client, sub.id)
    await recordStep(client, { step: reopened ? 'trial.reopened' : 'trial.extended', actor: input.actor, customer_id: sub.customer_id, subject: sub.id, reason: 'vendor_decision',
      changes: { trial_ends_at: { from: new Date(sub.trial_ends_at).toISOString(), to: until.toISOString() }, ...(reopened ? { subscription_state: { from: sub.state, to: 'trialing' } } : {}) },
      metadata: { operator_reason: input.reason, days: input.days } })
    return { customer_id: sub.customer_id as string, trial_ends_at: until }
  })
}
