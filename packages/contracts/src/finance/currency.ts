import { z } from 'zod'
import { FinanceRefSchema, id, list } from './shared'
import { FinanceFxRevaluationMethodSchema, FinanceFxReversalSchema } from './settings'

export const CurrencyCodeSchema = z.string().regex(/^[A-Z]{3}$/)
const date = z.iso.date()
/** Company currency units per one foreign unit. Null company_id denotes a read-only global rate. */
const rate = z.number().finite().positive()
export const CurrencyRateCreateSchema = z.object({ date, rate }).strict()
export const CurrencyRateUpdateSchema = z.object({ rate, expected_rate: rate }).strict()
export const FinanceCurrencyRateSchema = CurrencyRateCreateSchema.extend({ id, company_id: id.nullable() }).strict()
export const FinanceCurrencyRateListSchema = list(FinanceCurrencyRateSchema)
export const FinanceCurrencyPatchSchema = z.object({ active: z.boolean(), expected_active: z.boolean() }).strict()
export const FinanceCurrencySchema = z.object({
  code: CurrencyCodeSchema, name: z.string(), symbol: z.string(), active: z.boolean(),
  is_company_currency: z.boolean(), latest_rate: CurrencyRateCreateSchema.nullable(),
}).strict()
export const FinanceCurrencyListSchema = list(FinanceCurrencySchema)

const amount = z.number().finite()
const basis_digest = z.string().regex(/^[0-9a-f]{64}$/)
const totals = z.object({ gain: amount.nonnegative(), loss: amount.nonnegative(), net: amount }).strict()
export const FxRevaluationStateSchema = z.enum(['posted', 'cancelled'])
export const FxRevaluationLineSchema = z.object({
  currency: CurrencyCodeSchema, account: FinanceRefSchema, partner: FinanceRefSchema.nullable(), item_id: id.nullable(),
  date_maturity: date.nullable(), residual_currency: amount, residual_company: amount, rate,
  target: amount, previous: amount, adjustment: amount,
}).strict()
const basis = {
  date, method: FinanceFxRevaluationMethodSchema, reversal: FinanceFxReversalSchema,
}
const report = {
  reversal_date: date.nullable(), lines: list(FxRevaluationLineSchema), basis_digest,
  by_currency: z.array(totals.extend({ currency: CurrencyCodeSchema }).strict()),
}
export const FxRevaluationPreviewSchema = z.object({
  ...basis, ...report, totals,
  rates: z.array(CurrencyRateCreateSchema.extend({ currency: CurrencyCodeSchema }).strict()),
  blockers: z.array(z.object({
    code: z.enum(['missing_exchange_rate', 'exchange_config_missing', 'period_locked', 'fx_revaluation_exists', 'fx_revaluation_later_exists']),
    details: z.object({ field: z.string().optional(), currencies: z.array(CurrencyCodeSchema).optional() }).strict(),
  }).strict()),
}).strict()
export const FxRevaluationSchema = z.object({
  id, ...basis, state: FxRevaluationStateSchema, gain: totals.shape.gain, loss: totals.shape.loss,
  stale: z.boolean(), move_id: id.nullable(), reversal_move_id: id.nullable(),
}).strict()
export const FxRevaluationListSchema = list(FxRevaluationSchema)
export const FxRevaluationDetailSchema = FxRevaluationSchema.extend({
  ...report, can_cancel: z.boolean(), revision: id, cancel_reason: z.string().nullable(),
  cancelled_by: FinanceRefSchema.nullable(), cancel_move_ids: z.array(id), release_move_ids: z.array(id),
}).strict()
export const FxRevaluationCreateSchema = z.object({ date, basis_digest }).strict()
export const FxRevaluationCancelSchema = z.object({ revision: id, reason: z.string().trim().min(1) }).strict()

export type CurrencyCode = z.infer<typeof CurrencyCodeSchema>
export type CurrencyRateCreate = z.infer<typeof CurrencyRateCreateSchema>
export type CurrencyRateUpdate = z.infer<typeof CurrencyRateUpdateSchema>
export type FinanceCurrencyRate = z.infer<typeof FinanceCurrencyRateSchema>
export type FinanceCurrencyRateList = z.infer<typeof FinanceCurrencyRateListSchema>
export type FinanceCurrencyPatch = z.infer<typeof FinanceCurrencyPatchSchema>
export type FinanceCurrency = z.infer<typeof FinanceCurrencySchema>
export type FinanceCurrencyList = z.infer<typeof FinanceCurrencyListSchema>
export type FxRevaluationState = z.infer<typeof FxRevaluationStateSchema>
export type FxRevaluationLine = z.infer<typeof FxRevaluationLineSchema>
export type FxRevaluationPreview = z.infer<typeof FxRevaluationPreviewSchema>
export type FxRevaluation = z.infer<typeof FxRevaluationSchema>
export type FxRevaluationList = z.infer<typeof FxRevaluationListSchema>
export type FxRevaluationDetail = z.infer<typeof FxRevaluationDetailSchema>
export type FxRevaluationCreate = z.infer<typeof FxRevaluationCreateSchema>
export type FxRevaluationCancel = z.infer<typeof FxRevaluationCancelSchema>
