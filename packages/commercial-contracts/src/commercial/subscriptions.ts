import { z } from 'zod'
import { cadenceSchema, entitlementSnapshotSchema, revisionIdSchema } from './schemas.js'
import { orderSchema, type Order } from './orders.js'
import { tenantDeletionSchema } from './tenant-deletion.js'

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

/** Commercial state; fulfillment lives on the Order, never here. */
export const subscriptionStateSchema = z.enum(['pending', 'trialing', 'active', 'past_due', 'suspended', 'cancelled'])

export const subscriptionRevisionSchema = z.strictObject({
  id: revisionIdSchema, subscription_id: z.string().min(1), revision: z.number().int().positive(),
  customer_id: z.string().min(1), tenant_id: z.string().min(1),
  /** The agreement this revision runs; the order that targets the revision reaches its agreement through it. */
  agreement_id: z.uuid(),
  plan_revision_id: revisionIdSchema, bundle_revision_ids: z.array(revisionIdSchema),
  terms_revision_id: revisionIdSchema.nullable(), policy_revision_id: revisionIdSchema,
  cadence: cadenceSchema, term_start: isoDate, term_end: isoDate, period_start: isoDate, period_end: isoDate,
  included_extra_branches: z.number().int().min(0), extra_branch_count: z.number().int().min(0),
  entitlement: entitlementSnapshotSchema, charge_id: z.string().min(1), created_at: z.string(),
})
/** A cancellation at the period end: renewals stop, the paid period stays, and the subscription ends (read-only, with export) on `effective_on` (its renewal date). */
export const subscriptionCancellationSchema = z.strictObject({
  requested_at: z.string(), requested_by: z.enum(['customer', 'vendor']), effective_on: isoDate,
})
export const paymentMethodStatusSchema = z.enum(['active', 'inactive', 'removed'])
/** A saved card as the customer sees it: display facts only. The provider's token never leaves the control plane. */
export const paymentMethodViewSchema = z.strictObject({
  id: z.string().min(1), brand: z.string().min(1), last_four: z.string().regex(/^\d{4}$/),
  exp_month: z.number().int().min(1).max(12), exp_year: z.number().int(),
  status: paymentMethodStatusSchema, is_default: z.boolean(),
})
export const subscriptionViewSchema = z.strictObject({
  id: z.string().min(1), customer_id: z.string().min(1), tenant_id: z.string().nullable(),
  state: subscriptionStateSchema,
  // The vendor stopped the workspace. It stands beside `state`, which goes on and is what the account returns to when it is lifted.
  vendor_suspended: z.boolean().optional(),
  // The period it runs in now: `applied` goes on naming the one it started with, which an ordinary renewal leaves as it is. Null before the first delivery.
  current_period: z.strictObject({ start: isoDate, end: isoDate }).nullable(),
  applied: subscriptionRevisionSchema.nullable(), target: subscriptionRevisionSchema.nullable(),
  pending_order: orderSchema.nullable(),
  /** A never-applied subscription whose order was cancelled: nothing is owed and nothing will be activated. */
  order_cancelled: z.boolean(),
  revision: z.number().int().min(0), // aggregate version used for optimistic locking
  renewal_at: isoDate.nullable(),
  auto_renew: z.strictObject({ enabled: z.boolean(), consent_at: z.string().nullable(), payment_method: paymentMethodViewSchema.nullable() }),
  // When the trial ends or ended. It stays after the trial as a fact; `state` alone says whether a trial runs.
  trial_ends_at: z.string().nullable(), grace_ends_at: z.string().nullable(),
  // Whether the vendor can give this account trial time again: it had a trial, never paid a period, and the trial is over.
  trial_reopenable: z.boolean().optional(),
  // Whether it owes money for a period it already used: only paying it, or the vendor ending the subscription, settles that.
  used_period_unpaid: z.boolean().optional(),
  // The Riyadh day the unpaid first invoice is voided and the subscription ends; null when nothing would do so as things stand.
  first_invoice_void_on: isoDate.nullable().optional(),
  // Set while the subscription is cancelled at the period end and has not yet ended; null otherwise.
  cancellation: subscriptionCancellationSchema.nullable().optional(),
  // Whether the subscription can be cancelled at the period end now (active, paid, nothing in flight); false once it is cancelled.
  cancellable: z.boolean().optional(),
  // The tenant's own open deletion request (asked, confirmed or due), for the countdown; null when none.
  deletion: tenantDeletionSchema.nullable().optional(),
})

export type SubscriptionState = z.infer<typeof subscriptionStateSchema>
export type SubscriptionRevision = z.infer<typeof subscriptionRevisionSchema>
export type PaymentMethodView = z.infer<typeof paymentMethodViewSchema>
export type SubscriptionView = z.infer<typeof subscriptionViewSchema>
export type SubscriptionCancellation = z.infer<typeof subscriptionCancellationSchema>

/** UI label keys → بانتظار الدفع / جارٍ التفعيل / مفعّل / تعذر التنفيذ. `inactive` = suspended (by the vendor or for non-payment) or cancelled. */
export type SubscriptionDisplayState = 'awaiting_payment' | 'activating' | 'active' | 'failed' | 'inactive'
export const SUBSCRIPTION_DISPLAY_LABELS_AR: Record<SubscriptionDisplayState, string> = {
  awaiting_payment: 'بانتظار الدفع', activating: 'جارٍ التفعيل', active: 'مفعّل', failed: 'تعذر التنفيذ', inactive: 'متوقف',
}

type DisplayInput = Pick<SubscriptionView, 'state' | 'applied' | 'pending_order'> & Partial<Pick<SubscriptionView, 'order_cancelled' | 'vendor_suspended'>>

/** Never 'active' because payment succeeded or a job was queued: applied needs a receipt-verified applied revision. */
export function subscriptionDisplayState(view: DisplayInput): SubscriptionDisplayState {
  const o: Order | null = view.pending_order
  if (o) {
    if (o.fulfillment_state === 'failed' || o.fulfillment_state === 'needs_intervention') return 'failed'
    if (o.payment_state === 'awaiting_payment') return 'awaiting_payment'
    if (o.payment_state === 'refund_pending' || o.payment_state === 'refunded') return 'failed'
    // paid / not_required but fulfillment not confirmed (incl. 'applied' not yet reflected in applied revision)
    return 'activating'
  }
  if (view.vendor_suspended) return 'inactive'
  switch (view.state) {
    case 'suspended': case 'cancelled': return 'inactive'
    case 'pending': return view.applied ? 'activating' : view.order_cancelled ? 'inactive' : 'awaiting_payment'
    default: return view.applied ? 'active' : 'activating'
  }
}

export const renewalInvoiceKinds = ['initial', 'change', 'renewal', 'adjustment'] as const
/** Idempotency key for one renewal per period: subscription_id + period_start + invoice kind. */
export function renewalKey(subscription_id: string, period_start: string, kind: (typeof renewalInvoiceKinds)[number] | string): string {
  return `${subscription_id}:${period_start}:${kind}`
}
