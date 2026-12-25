import { z } from 'zod'
import { currency, id } from './shared'

/** Explicit upper bound shared with the server's `parse_number` validation for credit limits. */
export const FINANCE_CREDIT_LIMIT_MAX = 999_999_999_999.99

/** Finite non-negative credit limit amount; zero means no ceiling (not cash-only). */
export const FinanceCreditLimitAmountSchema = z.number().min(0).max(FINANCE_CREDIT_LIMIT_MAX)

/** Action-only warning emitted on successful confirmation or invoice posting when a customer credit limit is exceeded. */
export const FinanceCreditLimitWarningSchema = z.literal('credit_limit_exceeded')

/**
 * `GET/PATCH /finance/partners/{partner_id}/credit-limit`: configured limit and the uncollected incoming cheque amount
 * (`open_cheque_amount`, company currency, main company and its branches) that the exposure adds on top of the receivable;
 * never balances. `null` unless the caller holds `finance.payments.read` in the main company and in every active branch; `0`
 * when no check applies (mode off, partner exempt), none are open, the cheques section is off or `credit_open_cheques` is
 * `ignore`.
 */
export const FinancePartnerCreditLimitSchema = z.object({
  partner_id: id,
  currency,
  credit_limit: FinanceCreditLimitAmountSchema,
  use_partner_credit_limit: z.boolean(),
  account_default_credit_limit: FinanceCreditLimitAmountSchema,
  open_cheque_amount: FinanceCreditLimitAmountSchema.nullable(),
  can_manage: z.boolean(),
}).strict()

const partnerCreditLimitReset = z.object({
  expected_credit_limit: FinanceCreditLimitAmountSchema,
  expected_default_credit_limit: FinanceCreditLimitAmountSchema,
  use_partner_credit_limit: z.literal(false),
}).strict()

const partnerCreditLimitOverride = z.object({
  expected_credit_limit: FinanceCreditLimitAmountSchema,
  expected_default_credit_limit: FinanceCreditLimitAmountSchema,
  use_partner_credit_limit: z.literal(true),
  credit_limit: FinanceCreditLimitAmountSchema,
}).strict()

/**
 * `PATCH /finance/partners/{partner_id}/credit-limit`:
 * - `{ expected_credit_limit, expected_default_credit_limit, use_partner_credit_limit: false }` resets to the company default.
 * - `{ expected_credit_limit, expected_default_credit_limit, use_partner_credit_limit: true, credit_limit }` sets a custom override different from the company default.
 */
export const FinancePartnerCreditLimitPatchSchema = z.discriminatedUnion('use_partner_credit_limit', [
  partnerCreditLimitReset,
  partnerCreditLimitOverride,
]).superRefine((body, ctx) => {
  if (body.use_partner_credit_limit && body.credit_limit === body.expected_default_credit_limit) {
    ctx.addIssue({
      code: 'custom',
      path: ['credit_limit'],
      message: 'Custom credit limit must differ from the company default',
    })
  }
})

export type FinanceCreditLimitWarning = z.infer<typeof FinanceCreditLimitWarningSchema>
export type FinancePartnerCreditLimit = z.infer<typeof FinancePartnerCreditLimitSchema>
export type FinancePartnerCreditLimitPatch = z.infer<typeof FinancePartnerCreditLimitPatchSchema>
