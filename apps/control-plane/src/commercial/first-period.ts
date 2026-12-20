/**
 * A trial's first invoice is a renewal like any other: the first one of a subscription that had a trial. These predicates are the one place that
 * says so, so no order, invoice or state needs a mark of its own. `trial_ends_at` stays after the trial, which is what they read.
 */

/**
 * Whether a subscription had a trial and has paid no period yet. `subscription` is the alias of its row. It is also the mark a delivery to the workspace
 * carries (`trial`): the applications such a subscription holds are a trial's, whatever the order that carries them costs, and the workspace keeps one
 * readable after it closes only once a delivery that says otherwise has included it.
 */
export const neverPaidTrialSql = (subscription: string) => `(${subscription}.trial_ends_at IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM renewals pr WHERE pr.subscription_id=${subscription}.id AND pr.status='paid'))`

/** Whether the order collects the first period after a trial. The customer agreed to renewals, not to this one, so no saved card is charged for it. */
export const collectsFirstPeriodSql = (orderId: string) => `EXISTS (SELECT 1 FROM renewals fr JOIN subscriptions fs ON fs.id=fr.subscription_id
  WHERE fr.order_id=${orderId} AND fr.status<>'superseded' AND fs.trial_ends_at IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM renewals er WHERE er.subscription_id=fr.subscription_id AND er.status<>'superseded' AND er.period_start<fr.period_start))`

/** The first invoice is issued this long before the trial ends, or at once for a shorter trial. */
export const FIRST_INVOICE_DAYS = 7
/** A first invoice issued after the trial's end falls due this long after it is issued. */
export const LATE_FIRST_INVOICE_DAYS = 3
/** A first invoice still unpaid this long after it fell due is voided and the subscription ends (a published promise). */
export const FIRST_INVOICE_VOID_DAYS = 30
