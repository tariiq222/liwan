import { z } from 'zod'
import { ATTENTION_LIMIT, attentionKindSchema } from '../../commercial/attention.js'
import { platformInstantSchema } from './common.js'

export const platformAttentionInputSchema = z.strictObject({})
export type PlatformAttentionInput = z.infer<typeof platformAttentionInputSchema>

/** The attention kinds a technician sees. The billing kinds are left out, and a new kind of the vendor list is added here on purpose or not at all. */
export const platformAttentionKindSchema = attentionKindSchema.extract([
  'billing_blocked', 'free_base_blocked', 'renewal_failed', 'trial_end_overdue', 'suspension_undelivered', 'resume_undelivered', 'stalled_activation',
  'onboarding_needs_intervention', 'invitation_failed', 'notice_failed', 'alert_failed', 'operation_failed', 'shared_operation_failed', 'setup_required',
  'renewal_missed', 'renewal_soon', 'tenant_deletion_due', 'tenant_deletion_stuck', 'service_down',
])

/** One closed code (`step:code`, an operation type, a state or a count), never a message: no spaces, addresses or provider text. */
export const platformAttentionDetailSchema = z.string().max(128).regex(/^[A-Za-z0-9_]+(?:[.:][A-Za-z0-9_]+)?$/)

/** `name` is the customer or workspace name, or the component of a `service_down`; no invoice is ever named. */
export const platformAttentionItemSchema = z.strictObject({
  kind: platformAttentionKindSchema, name: z.string().min(1), customer_id: z.uuid().nullable(), workspace_id: z.uuid().nullable(),
  operation_id: z.uuid().nullable(), since: platformInstantSchema, detail: platformAttentionDetailSchema.nullable(),
})
export type PlatformAttentionItem = z.infer<typeof platformAttentionItemSchema>

/** Capped like the vendor list; `total` is the uncapped number of these items. The commercial counts are not part of the answer. */
export const platformAttentionSchema = z.strictObject({ items: z.array(platformAttentionItemSchema).max(ATTENTION_LIMIT), total: z.int().nonnegative() })
export type PlatformAttention = z.infer<typeof platformAttentionSchema>
