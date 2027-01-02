import { z } from 'zod'

import { CustomerLinkRefSchema } from '../customers'
import { CustomFieldValuesSchema, CustomFieldWithValueSchema } from '../common/customFields'
import { TrackingHistoryPageSchema } from '../common/trackingHistory'
import { CrmLeadReferenceSchema } from './reference'
import { CrmSalesRequestSchema } from './salesRequest'

const NAME_MAX = 200
const EMAIL_MAX = 254

const RefSchema = z.strictObject({ id: z.number().int(), name: z.string() })
const IsoDateTimeSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/)
const NameSchema = z.string().trim().min(1).max(NAME_MAX)
const EmailSchema = z.union([z.literal(''), z.string().trim().email().max(EMAIL_MAX)])

// The stable code of a refused write, in `details.reason` of the 422 on `phone` or `email`; the UI translates it.
export const CrmOpportunityWriteReasonSchema = z.enum(['invalid_phone', 'duplicate_phone', 'invalid_email'])

export const CrmOpportunityStatusSchema = z.enum(['pending', 'won', 'lost'])

export const CrmOpportunitySchema = z.strictObject({
  id: z.number().int(),
  contact_name: z.string(),
  // The opportunity's organization; empty when absent or copied from a customer the caller cannot see.
  company_name: z.string(),
  tags: z.array(RefSchema),
  phone: z.string(),
  email: z.string(),
  // The plain text of the opportunity's description (the import's Notes column); '' when empty.
  notes: z.string(),
  stage: RefSchema.nullable(),
  user: RefSchema.nullable(),
  source: RefSchema.nullable(),
  // The customer the opportunity is linked to; null when unlinked, when the caller cannot see it or may not pick a customer.
  customer: CustomerLinkRefSchema.nullable(),
  package: RefSchema.nullable(),
  lost_reason: RefSchema.nullable(),
  status: CrmOpportunityStatusSchema,
  // True while an order, not a package, wins opportunities (the Sales bridge, a tenant fact): the package form steps aside and
  // a package win is refused with 409 `crm_win_by_order`. `can_quote` is whether the caller may write what wins (a quotation);
  // it is false whenever `win_by_order` is.
  win_by_order: z.boolean(),
  can_quote: z.boolean(),
  list_price: z.number().min(0),
  discount_percent: z.number().min(0).max(100),
  final_price: z.number().min(0),
  expected_revenue: z.number().min(0),
  probability: z.number().min(0).max(100),
  attempt_count: z.number().int().min(0),
  next_call_at: IsoDateTimeSchema.nullable(),
  cycle: z.number().int().min(0),
  recycle_at: IsoDateTimeSchema.nullable(),
  needs_manager: z.boolean(),
  sales_hot: z.boolean(),
  sales_requests: z.array(CrmSalesRequestSchema),
  active: z.boolean(),
  created_at: IsoDateTimeSchema,
  // When the opportunity was won; null unless it is won.
  won_at: IsoDateTimeSchema.nullable(),
  // The company's custom fields, in its order, each with this opportunity's value.
  properties: z.array(CustomFieldWithValueSchema),
  // The external records integration keys attached to the opportunity, ordered by `kind`.
  references: z.array(CrmLeadReferenceSchema),
})

export const CrmOpportunityListSchema = z.strictObject({
  items: z.array(CrmOpportunitySchema),
  total: z.number().int().min(0),
})

// The stage and agent (`stage_id`, `user_id`) changes of one opportunity, newest first.
export const CrmOpportunityHistorySchema = TrackingHistoryPageSchema

// `user_id` absent: the creator takes it; an id or null (the pool) needs crm.leads.assign.
export const CrmOpportunityCreateSchema = z.strictObject({
  contact_name: NameSchema,
  phone: NameSchema,
  email: EmailSchema.nullable().optional(),
  source_id: z.number().int().positive().nullable().optional(),
  user_id: z.number().int().positive().nullable().optional(),
})

export const CrmOpportunityPatchSchema = z
  .strictObject({
    contact_name: NameSchema,
    phone: NameSchema,
    email: EmailSchema.nullable(),
    source_id: z.number().int().positive().nullable(),
    stage_id: z.number().int().positive(),
    probability: z.number().min(0).max(100),
    // Only the custom fields this edit changes, keyed by the company definition's keys; null clears one.
    properties: CustomFieldValuesSchema,
  })
  .partial()
  .refine((body) => Object.keys(body).length > 0, 'nothing to change')

// `open` is the server's default: pending opportunities only. Lost ones are archived, so `lost` and `all` reach them.
export const CrmOpportunityListStatusSchema = z.enum(['open', 'won', 'lost', 'all'])

export const CrmOpportunityFiltersSchema = z.strictObject({
  stage_id: z.number().int().positive().optional(),
  user_id: z.number().int().positive().optional(),
  source_id: z.number().int().positive().optional(),
  // The opportunities linked to this customer; none when the caller cannot see it or may not pick a customer.
  customer_id: z.number().int().positive().optional(),
  due: z.boolean().optional(),
  unassigned: z.boolean().optional(),
  needs_manager: z.boolean().optional(),
  status: CrmOpportunityListStatusSchema.optional(),
  q: z.string().max(NAME_MAX).optional(),
})

// What the caller may do beyond the capability list: whether they may create opportunities (manual distribution lets
// only the holders of crm.leads.assign create, since an unassigned opportunity is invisible to everyone else).
export const CrmAccessSchema = z.strictObject({
  can_create: z.boolean(),
})

export const CrmViewLogSchema = z.strictObject({
  id: z.number().int(),
  user: RefSchema,
  opportunity_id: z.number().int(),
  viewed_at: IsoDateTimeSchema,
})

export const CrmViewLogListSchema = z.strictObject({
  items: z.array(CrmViewLogSchema),
  total: z.number().int().min(0),
})

export type CrmOpportunityWriteReason = z.infer<typeof CrmOpportunityWriteReasonSchema>
export type CrmOpportunity = z.infer<typeof CrmOpportunitySchema>
export type CrmOpportunityList = z.infer<typeof CrmOpportunityListSchema>
export type CrmOpportunityCreate = z.infer<typeof CrmOpportunityCreateSchema>
export type CrmOpportunityPatch = z.infer<typeof CrmOpportunityPatchSchema>
export type CrmOpportunityFilters = z.infer<typeof CrmOpportunityFiltersSchema>
export type CrmAccess = z.infer<typeof CrmAccessSchema>
export type CrmViewLog = z.infer<typeof CrmViewLogSchema>
