import { z } from 'zod'
import { FinanceAnalyticDistributionInputSchema, FinanceAnalyticShareSchema } from './analytic'
import { currency, day, FinanceRefSchema, financeActions, id, list, money, PATCH_MESSAGE, requirePatchField, text } from './shared'

export const FinanceAssetStateSchema = z.enum(['draft', 'open', 'close', 'removed'])
const MethodSchema = z.enum(['linear', 'linear-limit', 'degressive', 'degr-linear', 'degr-limit'])
const MethodTimeSchema = z.enum(['year', 'number'])
const MethodPeriodSchema = z.enum(['month', 'quarter', 'year'])

export const FinanceAssetProfileSchema = z.object({
  id,
  name: z.string(),
  method: MethodSchema,
  method_time: MethodTimeSchema,
  method_number: z.number().int(),
  method_period: MethodPeriodSchema,
  prorata: z.boolean(),
  asset_account: FinanceRefSchema,
  depreciation_account: FinanceRefSchema,
  expense_account: FinanceRefSchema,
  journal: FinanceRefSchema,
  plus_value_account: FinanceRefSchema.nullable(),
  min_value_account: FinanceRefSchema.nullable(),
  active: z.boolean(),
}).strict()

export const FinanceAssetActionSchema = z.enum([
  'validate', 'edit', 'delete', 'dispose', 'correct', 'reset_to_draft', 'reverse_last_depreciation',
])

export const FinanceAssetSchema = z.object({
  id,
  name: z.string(),
  code: z.string(),
  state: FinanceAssetStateSchema,
  profile: FinanceRefSchema,
  partner: FinanceRefSchema.nullable(),
  date_start: day,
  currency,
  purchase_value: z.number(),
  salvage_value: z.number(),
  depreciation_base: z.number(),
  value_depreciated: z.number(),
  value_residual: z.number(),
}).strict()

export const FinanceDepreciationLineSchema = z.object({
  id,
  /** `create` is the acquisition line of the board, `depreciate` a period, `remove` the disposal. */
  type: z.enum(['create', 'depreciate', 'remove']),
  date: day,
  amount: z.number(),
  depreciated_value: z.number(),
  remaining_value: z.number(),
  /** True once the depreciation entry is posted. */
  posted: z.boolean(),
  entry: FinanceRefSchema.nullable(),
}).strict()

export const FinanceAssetDetailSchema = FinanceAssetSchema.extend({
  note: z.string(),
  /** The day it was sold or scrapped; `null` while it is kept. */
  date_remove: day.nullable(),
  /** Opening-balance cutoff day: lines on or before it are recorded as opening entries (`init_entry`) and never posted; `null` for an ordinary asset. */
  opening_date: day.nullable(),
  method: MethodSchema,
  method_time: MethodTimeSchema,
  method_number: z.number().int(),
  method_period: MethodPeriodSchema,
  method_progress_factor: z.number(),
  prorata: z.boolean(),
  analytic_distribution: z.array(FinanceAnalyticShareSchema),
  /** True when the asset was created from a posted vendor bill (`create` line linked to a move): cost and profile stay fixed. */
  bill_linked: z.boolean(),
  lines: z.array(FinanceDepreciationLineSchema),
  ...financeActions(FinanceAssetActionSchema),
}).strict()

export const FinanceAssetListSchema = list(FinanceAssetSchema)
export const FinanceAssetProfileListSchema = list(FinanceAssetProfileSchema)

/**
 * POST /asset-profiles. Once an asset uses the profile, its accounts, journal and method cannot be changed (422 `profile_in_use`).
 * The gain and loss accounts (`null` clears them) are where a disposal books its result.
 */
export const FinanceAssetProfileCreateSchema = z.object({
  name: text.min(1),
  asset_account_id: id,
  depreciation_account_id: id,
  expense_account_id: id,
  journal_id: id,
  method: z.enum(['linear', 'degressive']).optional(),
  method_time: MethodTimeSchema.optional(),
  method_number: z.number().int().min(1).max(1200).optional(),
  method_period: MethodPeriodSchema.optional(),
  prorata: z.boolean().optional(),
  plus_value_account_id: id.nullable().optional(),
  min_value_account_id: id.nullable().optional(),
}).strict()
export const FinanceAssetProfilePatchSchema = FinanceAssetProfileCreateSchema.partial().strict()
  .refine(body => Object.keys(body).length > 0, 'no fields to update')

/** POST /assets: a draft on a profile, whose method it takes. */
export const FinanceAssetCreateSchema = z.object({
  profile_id: id,
  name: text.min(1),
  code: z.string().max(32).optional(),
  purchase_value: money.gt(0),
  salvage_value: money.min(0).optional(),
  date_start: day,
  opening_date: day.nullable().optional(),
  partner_id: id.nullable().optional(),
  note: text.optional(),
  analytic_distribution: FinanceAnalyticDistributionInputSchema.optional(),
}).strict()

/**
 * PATCH /assets/{id}: corrects a draft (422 `not_draft` once it runs). Any key of a creation body, at least one; a `null`
 * partner or `opening_date` clears it, and a new `profile_id` also changes the method. Setting `opening_date` requires
 * `finance.setup.manage`. In `refuse` mode, a `date_start` in a locked period on an ordinary asset is 422 `period_locked`.
 * On a bill-linked draft asset, changing `purchase_value` or `profile_id` is 422 `asset_linked_to_bill`.
 */
export const FinanceAssetUpdateSchema = FinanceAssetCreateSchema.partial().strict().refine(requirePatchField, PATCH_MESSAGE)

const CORRECT_EDITABLE_FIELDS = [
  'name', 'code', 'partner_id', 'note', 'analytic_distribution',
  'salvage_value', 'method', 'method_number', 'method_progress_factor',
] as const

/**
 * POST /assets/{id}/correct: corrects a running (`open`) asset. Metadata changes apply directly; prospective estimate
 * changes (`salvage_value`, `method`, `method_number`, `method_progress_factor`) spread remaining depreciable base
 * prospectively over remaining open periods (IAS 8.36 / IAS 16.51) and require a non-empty `reason` (422 `reason_required`).
 */
export const FinanceAssetCorrectSchema = z.object({
  name: text.min(1).optional(),
  code: z.string().max(32).optional(),
  partner_id: id.nullable().optional(),
  note: text.optional(),
  analytic_distribution: FinanceAnalyticDistributionInputSchema.optional(),
  salvage_value: money.min(0).optional(),
  method: z.enum(['linear', 'degressive']).optional(),
  method_number: z.number().int().min(1).max(1200).optional(),
  method_progress_factor: z.number().gt(0).lt(1).optional(),
  reason: text.optional(),
}).strict().refine(
  body => CORRECT_EDITABLE_FIELDS.some(field => body[field] !== undefined),
  PATCH_MESSAGE,
)

/** POST /assets/{id}/lines/{line_id}/reverse: reverses the latest open-period posted depreciation line via balanced reversal entry. */
export const FinanceAssetReverseLineSchema = z.object({
  date: day.optional(),
  reason: text.optional(),
}).strict()

/**
 * POST /assets/{id}/dispose: sells (`sale_value` above zero, with `sale_account_id` for the proceeds) or scrapes a running
 * asset. The gain and loss accounts default to the profile's.
 */
export const FinanceAssetDisposeSchema = z.object({
  date_remove: day,
  sale_value: money.min(0).optional(),
  sale_account_id: id.optional(),
  plus_account_id: id.optional(),
  min_account_id: id.optional(),
  note: text.optional(),
}).strict().refine(body => !body.sale_value || body.sale_account_id !== undefined, 'sale_account_id is required when the asset is sold')

/** POST /assets/compute-depreciation: posts the due lines of running assets up to `date`. */
export const FinanceAssetComputeInputSchema = z.object({ date: day }).strict()
export const FinanceAssetComputeResultSchema = z.object({
  date: day,
  entries: z.array(FinanceRefSchema),
}).strict()

export type FinanceAssetProfile = z.infer<typeof FinanceAssetProfileSchema>
export type FinanceAsset = z.infer<typeof FinanceAssetSchema>
export type FinanceAssetDetail = z.infer<typeof FinanceAssetDetailSchema>
export type FinanceAssetDispose = z.infer<typeof FinanceAssetDisposeSchema>
export type FinanceAssetProfileCreate = z.infer<typeof FinanceAssetProfileCreateSchema>
export type FinanceAssetProfilePatch = z.infer<typeof FinanceAssetProfilePatchSchema>
export type FinanceAssetCreate = z.infer<typeof FinanceAssetCreateSchema>
export type FinanceAssetUpdate = z.infer<typeof FinanceAssetUpdateSchema>
export type FinanceAssetCorrect = z.infer<typeof FinanceAssetCorrectSchema>
export type FinanceAssetReverseLine = z.infer<typeof FinanceAssetReverseLineSchema>
export type FinanceAssetAction = z.infer<typeof FinanceAssetActionSchema>
export type FinanceAssetComputeResult = z.infer<typeof FinanceAssetComputeResultSchema>
