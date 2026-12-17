import { z } from 'zod'
import { FinanceAnalyticDistributionInputSchema, FinanceAnalyticShareSchema } from './analytic'
import { financeWithholdingSettlementReasons, FinanceRefSchema, id, list, money, PATCH_MESSAGE, requirePatchField, text } from './shared'

export const FinanceReconcileMatchAmountSchema = z.enum(['lower', 'greater', 'between'])
export const FinanceReconcileMatchLabelSchema = z.enum(['contains', 'not_contains', 'match_regex'])
/** `percentage` of what is left to clear, `percentage_st_line` of the statement line, `fixed` amount, or an amount read from the label by `regex`. */
export const FinanceReconcileLineAmountTypeSchema = z.enum(['percentage', 'percentage_st_line', 'fixed', 'regex'])

/**
 * A counterpart line of a rule. `account` is null for a rule stock seeded without one (the rule is then not `configured`
 * and never proposes). `amount_string` is a number for the first three types and a regular expression with a capture
 * group around the amount for `regex`.
 */
export const FinanceReconcileModelLineSchema = z.object({
  id,
  sequence: z.number().int().nonnegative(),
  account: FinanceRefSchema.nullable(),
  partner: FinanceRefSchema.nullable(),
  label: z.string(),
  amount_type: FinanceReconcileLineAmountTypeSchema,
  amount_string: z.string(),
  taxes: z.array(FinanceRefSchema),
  analytic_distribution: z.array(FinanceAnalyticShareSchema),
}).strict()

/**
 * A bank reconciliation rule. It is always manual: a company that matches with review (`auto_match_scope`) only ever
 * proposes it for a person to confirm. `match_amount_min` applies to `greater` and `between`, `match_amount_max` to `lower`
 * and `between`; a parameter the mode does not use is 0. No journals or partners means any. The amount conditions compare
 * the SIGNED amount of the line (money out is negative), so `lower` 50 matches every outgoing payment: a rule for fees of
 * at most 50 is `between` -50 and 0. A rule that books a fee with VAT as the whole line needs a price-included tax.
 */
export const FinanceReconcileModelSchema = z.object({
  id,
  name: z.string(),
  active: z.boolean(),
  sequence: z.number().int().nonnegative(),
  /** Every counterpart line names its account and every pattern is inside the accepted subset, so the rule can propose. */
  configured: z.boolean(),
  match_journals: z.array(FinanceRefSchema),
  match_partners: z.array(FinanceRefSchema),
  match_amount: FinanceReconcileMatchAmountSchema.nullable(),
  match_amount_min: z.number(),
  match_amount_max: z.number(),
  match_label: FinanceReconcileMatchLabelSchema.nullable(),
  match_label_param: z.string(),
  lines: z.array(FinanceReconcileModelLineSchema),
}).strict()
export const FinanceReconcileModelListSchema = list(FinanceReconcileModelSchema)

/** A line of a request: the account is a company account that is not receivable, payable, liquidity or off balance. */
export const FinanceReconcileModelLineInputSchema = z.object({
  sequence: z.number().int().nonnegative().optional(),
  account_id: id,
  partner_id: id.nullable().optional(),
  label: text.optional(),
  amount_type: FinanceReconcileLineAmountTypeSchema,
  /**
   * A percentage above 0 and at most 100 (as text or number), a positive fixed amount, or the pattern of a `regex` line.
   * A pattern (this one and `match_label_param` with `match_regex`) is a bounded regular expression of at most 255
   * characters with a budget of choices under 20,000 over the first 128 characters of the text: no backreference or
   * lookaround, no repeated group holding a choice (a variable repetition or an alternation), and few open repetitions
   * (`INV\s*(\d+)` fits, three `*` or `+` before a required tail do not); the server answers 422 `invalid` on the field.
   */
  amount_string: z.union([z.string().min(1).max(255), z.number().positive()]),
  tax_ids: z.array(id).optional(),
  analytic_distribution: FinanceAnalyticDistributionInputSchema.optional(),
}).strict()

const distinctIds = z.array(id).refine(ids => new Set(ids).size === ids.length, 'ids must be distinct')

const conditions = {
  match_journal_ids: distinctIds.optional(),
  match_partner_ids: distinctIds.optional(),
  match_amount: FinanceReconcileMatchAmountSchema.nullable().optional(),
  match_amount_min: money.optional(),
  match_amount_max: money.optional(),
  match_label: FinanceReconcileMatchLabelSchema.nullable().optional(),
  match_label_param: text.optional(),
}

type Conditions = {
  match_partner_ids?: number[]
  match_amount?: string | null
  match_amount_min?: number
  match_amount_max?: number
  match_label?: string | null
  match_label_param?: string
}

const checkConditions = (value: Conditions, context: z.core.$RefinementCtx) => {
  const issue = (path: string, message: string) => context.addIssue({ code: 'custom', path: [path], message })
  if (value.match_label && !value.match_label_param?.trim()) issue('match_label_param', 'match_label_param is required with match_label')
  if (value.match_amount === 'between' && (value.match_amount_min ?? 0) > (value.match_amount_max ?? 0)) {
    issue('match_amount_min', 'match_amount_min must not exceed match_amount_max')
  }
}

/** POST /reconcile-models (`finance.bank.manage`): at least one condition (partners, amount or label) and 1 to 20 lines, at most 3 of them `regex` (422 on `lines[n].amount_type` past that). */
export const FinanceReconcileModelCreateSchema = z.object({
  name: text.min(1),
  sequence: z.number().int().nonnegative().optional(),
  ...conditions,
  lines: z.array(FinanceReconcileModelLineInputSchema).min(1).max(20),
}).strict().superRefine((value, context) => {
  if (!value.match_partner_ids?.length && !value.match_amount && !value.match_label) {
    context.addIssue({ code: 'custom', path: ['match_label'], message: 'a rule needs a condition: partners, an amount or a label' })
  }
  checkConditions(value, context)
})

/** PATCH /reconcile-models/{id}: a body with `lines` replaces them all; the server checks the merged conditions. */
export const FinanceReconcileModelPatchSchema = z.object({
  name: text.min(1).optional(),
  sequence: z.number().int().nonnegative().optional(),
  ...conditions,
  lines: z.array(FinanceReconcileModelLineInputSchema).min(1).max(20).optional(),
}).strict().refine(requirePatchField, PATCH_MESSAGE).superRefine(checkConditions)

/**
 * A line a rule would book: a signed amount like a journal item (positive debit, negative credit) in the currency of the
 * bank transaction, and the same in the company currency. A tax line names the tax account and has no `taxes`.
 */
export const FinanceBankProposalLineSchema = z.object({
  account: FinanceRefSchema,
  partner: FinanceRefSchema.nullable(),
  label: z.string(),
  /** In the currency the line was paid in (its `foreign_currency`, else the statement's `currency`); `company_amount` in the company currency. Signed like a journal item. */
  amount: z.number(),
  company_amount: z.number(),
  taxes: z.array(FinanceRefSchema),
  analytic_distribution: z.array(FinanceAnalyticShareSchema),
}).strict()

/** What a rule books for a statement line, computed from the rule as it is now; `balanced` when the lines clear the line. */
export const FinanceBankRuleBookingSchema = z.object({
  rule: FinanceRefSchema,
  lines: z.array(FinanceBankProposalLineSchema),
  total: z.number(),
  company_total: z.number(),
  balanced: z.boolean(),
}).strict()

/**
 * The pending proposal of a statement line. `refusal`, only when there is one, is the vendor withholding refusal that keeps
 * it from clearing the line (a proposal stored before the company enforced withholding whose lines pay a non-resident
 * vendor without a bill): it then books nothing and `balanced` is false.
 */
export const FinanceBankRuleProposalSchema = FinanceBankRuleBookingSchema.extend({
  id,
  state: z.literal('pending'),
  refusal: z.enum(financeWithholdingSettlementReasons).optional(),
}).strict()

/** POST /bank-statement-lines/{id}/proposal/confirm. */
export const FinanceBankProposalConfirmSchema = z.object({ proposal_id: id }).strict()
/** POST /bank-statement-lines/{id}/proposal/reject: the reason is optional. */
export const FinanceBankProposalRejectSchema = z.object({ proposal_id: id, reason: text.optional() }).strict()
/** POST /bank-statements/{id}/proposals/confirm: 1 to 200 distinct proposals of the statement. */
export const FinanceBankProposalsBatchConfirmSchema = z.object({
  proposal_ids: z.array(id).min(1).max(200).refine(ids => new Set(ids).size === ids.length, 'ids must be distinct'),
}).strict()

export type FinanceReconcileModel = z.infer<typeof FinanceReconcileModelSchema>
export type FinanceReconcileModelLine = z.infer<typeof FinanceReconcileModelLineSchema>
export type FinanceReconcileModelLineInput = z.infer<typeof FinanceReconcileModelLineInputSchema>
export type FinanceReconcileModelCreate = z.infer<typeof FinanceReconcileModelCreateSchema>
export type FinanceReconcileModelPatch = z.infer<typeof FinanceReconcileModelPatchSchema>
export type FinanceBankProposalLine = z.infer<typeof FinanceBankProposalLineSchema>
export type FinanceBankRuleBooking = z.infer<typeof FinanceBankRuleBookingSchema>
export type FinanceBankRuleProposal = z.infer<typeof FinanceBankRuleProposalSchema>
export type FinanceBankProposalConfirm = z.infer<typeof FinanceBankProposalConfirmSchema>
export type FinanceBankProposalReject = z.infer<typeof FinanceBankProposalRejectSchema>
export type FinanceBankProposalsBatchConfirm = z.infer<typeof FinanceBankProposalsBatchConfirmSchema>
