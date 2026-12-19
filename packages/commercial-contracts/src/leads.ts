import { z } from 'zod'

// Wire shapes of the vendor leads inbox (/v1/leads*): the website's contact requests, worked by the sales team.
// The control plane builds every response through these schemas and the vendor-admin BFF parses with the same ones.

export const LEAD_STATUSES = ['new', 'contacted', 'qualified', 'won', 'lost'] as const
export const leadStatusSchema = z.enum(LEAD_STATUSES)
export type LeadStatus = z.infer<typeof leadStatusSchema>

export const LEAD_PAGE_SIZE = 25
const instant = z.iso.datetime()
const accountId = z.number().int().positive()

/** An assignee as sales sees it: the display name only, never the account's e-mail. */
export const leadAssigneeSchema = z.strictObject({ id: accountId, display_name: z.string() })

export const leadListQuerySchema = z.strictObject({
  status: leadStatusSchema.optional(),
  /** An account id, or `unassigned`. */
  assignee: z.union([z.literal('unassigned'), z.string().regex(/^[1-9][0-9]{0,15}$/)]).optional(),
  q: z.string().trim().min(1).max(200).optional(),
  page: z.string().regex(/^\d{1,5}$/).transform(Number).pipe(z.number().int().min(1).max(10000)).optional(),
})
export type LeadListQuery = z.infer<typeof leadListQuerySchema>

export const leadListItemSchema = z.strictObject({
  id: z.uuid(), created_at: instant, updated_at: instant,
  name: z.string(), company: z.string().nullable(), users: z.number().int().nullable(),
  status: leadStatusSchema, assignee: leadAssigneeSchema.nullable(),
})
export const leadListSchema = z.strictObject({ items: z.array(leadListItemSchema), total: z.number().int().nonnegative() })
export type LeadListItem = z.infer<typeof leadListItemSchema>
export type LeadList = z.infer<typeof leadListSchema>

export const leadDetailSchema = leadListItemSchema.extend({
  email: z.string(), mobile: z.string().nullable(), message: z.string(), lang: z.enum(['ar', 'en']),
  utm: z.record(z.string(), z.string()),
  /** The edit revision a change must quote; a stale one is refused with 409. */
  revision: z.number().int().positive(),
})
export type LeadDetail = z.infer<typeof leadDetailSchema>

/** `assignee_id: null` unassigns; an absent field is left as it is. At least one of the two changes. */
export const leadUpdateBodySchema = z.strictObject({
  revision: z.number().int().positive(),
  status: leadStatusSchema.optional(),
  assignee_id: accountId.nullable().optional(),
}).refine(body => body.status !== undefined || body.assignee_id !== undefined, { path: ['status'], message: 'Nothing to change' })
export type LeadUpdateBody = z.infer<typeof leadUpdateBodySchema>

/** `assign` (default): the active accounts that can take leads. `filter`: those, plus anyone who still holds a lead but can no longer work leads or is disabled. */
export const leadAssigneeQuerySchema = z.strictObject({ for: z.enum(['assign', 'filter']).optional() })
export type LeadAssigneeQuery = z.infer<typeof leadAssigneeQuerySchema>

/** Display names only, never an e-mail. */
export const leadAssigneeListSchema = z.strictObject({ items: z.array(leadAssigneeSchema) })
export type LeadAssigneeList = z.infer<typeof leadAssigneeListSchema>
