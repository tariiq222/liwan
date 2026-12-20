import { z } from 'zod'
import { FinanceAnalyticDistributionInputSchema, FinanceAnalyticShareSchema } from './analytic'
import { day, FinanceRefSchema, id, list, money, PATCH_MESSAGE, requirePatchField, text } from './shared'

export const FinanceAutoPostSchema = z.enum(['no', 'at_date', 'monthly', 'quarterly', 'yearly'])
export const FinanceScheduleFilterSchema = z.enum(['scheduled', 'held'])
export const FinanceHoldReasonSchema = z.enum([
  'period_locked', 'approval_required', 'approval_stale', 'approved_invoice_too_old', 'poster_required',
  'author_unauthorized', 'invoice_date_past', 'zatca_not_onboarded', 'supplier_invoice_required',
  'feature_not_included', 'module_disabled', 'posting_failed', 'missing_exchange_rate', 'withholding_invalid', 'withholding_required',
])

export const FinanceScheduleSchema = z.object({
  auto_post: FinanceAutoPostSchema,
  until: day.nullable(),
  origin_id: id.nullable(),
  author: FinanceRefSchema.nullable(),
  held: z.object({ reason: FinanceHoldReasonSchema }).strict().nullable(),
}).strict()

export const FinanceScheduleInputSchema = z.object({
  auto_post: FinanceAutoPostSchema.exclude(['no']),
  until: day.nullable(),
}).strict().refine(s => s.auto_post !== 'at_date' || s.until === null, { path: ['until'], message: 'Only periodic schedules can end' })

const line = z.object({
  sequence: id.max(2147483647), name: text.trim().min(1),
  direction: z.enum(['debit', 'credit']), kind: z.enum(['input', 'computed']),
}).strict()
const formula = z.string().trim().min(1).max(200)
const uniqueSequences = (rows: { sequence: number }[]) => new Set(rows.map(row => row.sequence)).size === rows.length

export const FinanceEntryTemplateLineInputSchema = line.extend({
  account_id: id, partner_id: id.nullable().optional(),
  analytic_distribution: FinanceAnalyticDistributionInputSchema.optional(),
  formula: formula.optional(),
}).strict().refine(row => (row.kind === 'computed') === (row.formula !== undefined), { path: ['formula'] })

export const FinanceEntryTemplateLineSchema = line.extend({
  id, account: FinanceRefSchema, partner: FinanceRefSchema.nullable(),
  analytic_distribution: z.array(FinanceAnalyticShareSchema), formula: formula.nullable(),
}).strict().refine(row => (row.kind === 'computed') === (row.formula !== null), { path: ['formula'] })

export const FinanceEntryTemplateSchema = z.object({
  id, name: z.string(), journal: FinanceRefSchema, ref: z.string(),
}).strict()
export const FinanceEntryTemplateListSchema = list(FinanceEntryTemplateSchema)
export const FinanceEntryTemplateDetailSchema = FinanceEntryTemplateSchema.extend({
  lines: z.array(FinanceEntryTemplateLineSchema),
}).strict()
export const FinanceEntryTemplateCreateSchema = z.object({
  name: text.trim().min(1), journal_id: id, ref: text.optional(),
  lines: z.array(FinanceEntryTemplateLineInputSchema).min(2).refine(uniqueSequences),
}).strict()
export const FinanceEntryTemplatePatchSchema = FinanceEntryTemplateCreateSchema.partial().strict().refine(requirePatchField, PATCH_MESSAGE)
export const FinanceTemplateEntryCreateSchema = z.object({
  date: day, ref: text.optional(), partner_id: id.nullable().optional(),
  amounts: z.array(z.object({ sequence: line.shape.sequence, amount: money.nonnegative() }).strict()).refine(uniqueSequences),
  schedule: FinanceScheduleInputSchema.optional(),
}).strict()

export const FinanceRecurringHeldBellRowSchema = z.looseObject({
  id, kind: z.literal('finance.recurring_held'), move_id: id,
  document: z.enum(['entry', 'vendor_bill', 'customer_invoice']),
  title: z.string(), body: z.string(), created_at: z.string(), is_read: z.boolean(),
})

export type FinanceAutoPost = z.infer<typeof FinanceAutoPostSchema>
export type FinanceHoldReason = z.infer<typeof FinanceHoldReasonSchema>
export type FinanceScheduleFilter = z.infer<typeof FinanceScheduleFilterSchema>
export type FinanceSchedule = z.infer<typeof FinanceScheduleSchema>
export type FinanceScheduleInput = z.infer<typeof FinanceScheduleInputSchema>
export type FinanceEntryTemplate = z.infer<typeof FinanceEntryTemplateSchema>
export type FinanceEntryTemplateLine = z.infer<typeof FinanceEntryTemplateLineSchema>
export type FinanceEntryTemplateLineInput = z.infer<typeof FinanceEntryTemplateLineInputSchema>
export type FinanceEntryTemplateDetail = z.infer<typeof FinanceEntryTemplateDetailSchema>
export type FinanceEntryTemplateList = z.infer<typeof FinanceEntryTemplateListSchema>
export type FinanceEntryTemplateCreate = z.infer<typeof FinanceEntryTemplateCreateSchema>
export type FinanceEntryTemplatePatch = z.infer<typeof FinanceEntryTemplatePatchSchema>
export type FinanceTemplateEntryCreate = z.infer<typeof FinanceTemplateEntryCreateSchema>
export type FinanceRecurringHeldBellRow = z.infer<typeof FinanceRecurringHeldBellRowSchema>
