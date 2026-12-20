import { z } from 'zod'

/** The vendor "today" list: concrete things that need the vendor's action, most urgent first. */
export const ATTENTION_LIMIT = 20
export const attentionKinds = ['past_due', 'refund_rejected', 'refund_not_sent', 'refund_unrecorded', 'refund_partial', 'bank_transfer_claimed', 'transfer_review_pending', 'billing_blocked', 'renewal_failed', 'agreement_approval', 'agreement_returned', 'agreement_above_usage', 'agreement_deferred', 'agreement_ending', 'trial_end_overdue', 'suspension_undelivered', 'resume_undelivered', 'stalled_activation', 'setup_delayed', 'onboarding_needs_intervention', 'invitation_failed', 'notice_failed', 'alert_failed', 'operation_failed', 'shared_operation_failed', 'setup_required', 'renewal_missed', 'renewal_soon', 'tenant_deletion_due', 'tenant_deletion_stuck', 'form_payment_review', 'service_down'] as const
export const attentionKindSchema = z.enum(attentionKinds)

/** For `setup_delayed` (a deal paid to open a workspace that its setup has not reached) `detail` is the instant its money goes back by itself, null once that passed with a setup that may have written. `detail` is the machine reason (or number of failed status deliveries; for `service_down` the state, `stale` or `unavailable`, and `name` is the component; for `agreement_above_usage` and `agreement_deferred` the limit a scheduled agreement no longer fits, as `<limit key> <used>/<agreed>`, or for a deferred one the workspace's refusal when no limit is known; for `agreement_ending` the agreed end, a date); `agreement_id` is the agreement of the `agreement_*` kinds: the draft that waits (only a caller who may approve it gets the item), the one the owner sent back (only a caller who may make a deal), the scheduled one the customer is above before its day or that did not start on it, or the one near or past its end (only a caller who may make a deal gets the item); `since` starts the condition. */
export const attentionItemSchema = z.strictObject({
  kind: attentionKindSchema,
  customer_id: z.uuid().nullable(),
  tenant_id: z.uuid().nullable(),
  operation_id: z.uuid().nullable(),
  invoice_id: z.uuid().nullable(),
  agreement_id: z.uuid().nullable(),
  name: z.string().min(1),
  since: z.iso.datetime(),
  detail: z.string().nullable(),
})

/** Commercial counts for the status strip (queue and workspace counts come from the overview endpoint); `past_due` counts customers with an overdue invoice, as the `past_due` items do, and is null for callers without billing access; `renewals` counts the `renewal_missed` and `renewal_soon` subjects; `items` is capped at ATTENTION_LIMIT, `total` is the uncapped number of items the caller may see. */
export const attentionCountsSchema = z.strictObject({
  subscriptions_active: z.number().int().min(0),
  subscriptions_pending: z.number().int().min(0),
  past_due: z.number().int().min(0).nullable(),
  stalled: z.number().int().min(0),
  setup_required: z.number().int().min(0),
  renewals: z.number().int().min(0),
})
export const attentionSchema = z.strictObject({
  items: z.array(attentionItemSchema).max(ATTENTION_LIMIT),
  total: z.number().int().min(0),
  counts: attentionCountsSchema,
})

export type AttentionKind = z.infer<typeof attentionKindSchema>
export type AttentionItem = z.infer<typeof attentionItemSchema>
export type AttentionCounts = z.infer<typeof attentionCountsSchema>
export type Attention = z.infer<typeof attentionSchema>
