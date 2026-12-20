import { z } from 'zod'
import { cadenceSchema, entitlementSnapshotSchema, moneySchema, quoteSchema, revisionIdSchema } from './schemas.js'
import { orderSchema, type Order } from './orders.js'
import { tenantDeletionSchema } from './tenant-deletion.js'

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

/** Commercial state; fulfillment lives on the Order, never here. */
export const subscriptionStateSchema = z.enum(['pending', 'trialing', 'active', 'past_due', 'suspended', 'cancelled'])

export const subscriptionRevisionSchema = z.strictObject({
  id: revisionIdSchema, subscription_id: z.string().min(1), revision: z.number().int().positive(),
  customer_id: z.string().min(1), tenant_id: z.string().min(1),
  plan_revision_id: revisionIdSchema, bundle_revision_ids: z.array(revisionIdSchema),
  terms_revision_id: revisionIdSchema.nullable(), policy_revision_id: revisionIdSchema,
  cadence: cadenceSchema, term_start: isoDate, term_end: isoDate, period_start: isoDate, period_end: isoDate,
  included_extra_branches: z.number().int().min(0), extra_branch_count: z.number().int().min(0),
  entitlement: entitlementSnapshotSchema, quote_id: z.string().min(1), created_at: z.string(),
})
export const trialOutcomeSchema = z.enum(['converted', 'kept_subset', 'free_base'])
/** Why a subscription is being dropped to the free base: its trial ended, its first post-trial invoice went unpaid, its first payment was refunded, or it was cancelled and its paid period ended. */
export const freeBaseLockCauseSchema = z.enum(['trial_end', 'first_invoice_unpaid', 'refund', 'cancelled'])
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
  applied: subscriptionRevisionSchema.nullable(), target: subscriptionRevisionSchema.nullable(),
  pending_order: orderSchema.nullable(),
  /** A never-applied subscription whose order was cancelled: nothing is owed and nothing will be activated. */
  order_cancelled: z.boolean(),
  revision: z.number().int().min(0), // aggregate version used for optimistic locking
  renewal_at: isoDate.nullable(),
  auto_renew: z.strictObject({ enabled: z.boolean(), consent_at: z.string().nullable(), payment_method: paymentMethodViewSchema.nullable() }),
  trial_ends_at: z.string().nullable(), grace_ends_at: z.string().nullable(),
  trial_outcome: trialOutcomeSchema.nullable().optional(),
  // True when the applied configuration owes nothing per period (no paid app, user, storage or branch, and a free plan): the free base.
  // Computed from the applied pricing, so it turns false once the customer buys something and is right for a customer who never had a trial.
  on_free_base: z.boolean(),
  trial_reopenable: z.boolean().optional(),
  // The cause of a free-base lock whose settlement (pending or ordered) has not finished; null when none is armed. After a
  // trial end, trial_ends_at is already cleared while it runs.
  pending_free_base_lock: freeBaseLockCauseSchema.nullable().optional(),
  // Set while the subscription is cancelled at the period end and has not yet dropped; null otherwise.
  cancellation: subscriptionCancellationSchema.nullable().optional(),
  // Whether the subscription can be cancelled at the period end now (active, paid, nothing in flight); false once it is cancelled.
  cancellable: z.boolean().optional(),
  // The tenant's own open deletion request (asked, confirmed or due), for the countdown; null when none.
  deletion: tenantDeletionSchema.nullable().optional(),
})

const quantity = z.number().int().nonnegative()
export const trialEndPreviewSchema = z.strictObject({
  status: z.enum(['trialing', 'trial_ending', 'lock_pending', 'settled']),
  trial_ends_at: z.string(),
  outcome: trialOutcomeSchema.nullable(),
  kept: z.strictObject({ bundle_revision_ids: z.array(revisionIdSchema), paid_users: quantity, paid_storage_gb: quantity, paid_extra_branches: quantity }),
  locked_bundle_revision_ids: z.array(revisionIdSchema),
  limits: z.strictObject({ users: quantity, storage_mb: quantity, extra_branches: quantity }),
  excess: z.strictObject({
    users: quantity.nullable(), storage_bytes: quantity.nullable(), extra_branches: quantity.nullable(),
    sampled_at: z.string().nullable(), source: z.enum(['usage_snapshot','unavailable']),
    item_details: z.literal('unavailable'),
  }),
  first_invoice: quoteSchema.nullable(),
  // The recurring charge per cadence for the configuration the customer chose, as it would renew after the trial; null when that is zero.
  price_after_trial: moneySchema.nullable(),
  next_attempt_at: z.string().nullable(),
})
export type TrialEndPreview = z.infer<typeof trialEndPreviewSchema>

export type SubscriptionState = z.infer<typeof subscriptionStateSchema>
export type SubscriptionRevision = z.infer<typeof subscriptionRevisionSchema>
export type PaymentMethodView = z.infer<typeof paymentMethodViewSchema>
export type SubscriptionView = z.infer<typeof subscriptionViewSchema>
export type SubscriptionCancellation = z.infer<typeof subscriptionCancellationSchema>
export type FreeBaseLockCause = z.infer<typeof freeBaseLockCauseSchema>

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
