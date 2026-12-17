import { z } from 'zod'
import { FinancePaymentDetailSchema, FinancePaymentSchema } from './payments'
import { currency, day, FinanceRefSchema, financeActions, id, list, money, PATCH_MESSAGE, requirePatchField, text } from './shared'

export const FinanceChequeStatusSchema = z.enum(['draft', 'in_hand', 'deposited', 'issued', 'cleared', 'bounced', 'canceled'])
export const FinanceChequeActionSchema = z.enum(['post', 'edit', 'cancel', 'reset_to_draft', 'bounce', 'mark_printed', 'pdf', 'allocate', 'unallocate'])
export const FinanceChequeDepositActionSchema = z.enum(['edit', 'delete', 'validate', 'reset_to_draft', 'pdf'])
export const FinanceChequeDepositStateSchema = z.enum(['draft', 'done'])

export const FinanceChequeSchema = FinancePaymentSchema.extend({
  is_cheque: z.literal(true),
  cheque_status: FinanceChequeStatusSchema,
  cheque_number: z.string().nullable(),
  cheque_bank_name: z.string().nullable(),
  maturity_date: day.nullable(),
  ...financeActions(FinanceChequeActionSchema),
}).strict()

const depositRef = FinanceRefSchema.extend({ state: FinanceChequeDepositStateSchema, deposit_date: day }).strict()

export const FinanceChequeDetailSchema = FinanceChequeSchema.extend({
  approval: FinancePaymentDetailSchema.shape.approval,
  intended_allocations: FinancePaymentDetailSchema.shape.intended_allocations,
  amount_in_words: z.string(),
  is_sent: z.boolean(),
  deposit: depositRef.nullable(),
  bounced_move: FinanceRefSchema.nullable(),
  bounce_date: day.nullable(),
  bounce_reason: z.string().nullable(),
}).strict()

const checkNumber = z.string().regex(/^[0-9]{1,18}$/)
const chequeFields = z.object({
  amount: money.positive(),
  payment_date: day,
  journal_id: id,
  cheque_number: z.string().trim().min(1).max(32).optional(),
  cheque_bank_name: z.string().trim().min(1).max(120).optional(),
  maturity_date: day.nullable().optional(),
  memo: text.optional(),
}).strict()

const maturityAfterPayment = (body: { maturity_date?: string | null, payment_date?: string }, ctx: z.core.$RefinementCtx) => {
  if (body.maturity_date && body.payment_date && body.maturity_date <= body.payment_date) {
    ctx.addIssue({ code: 'custom', path: ['maturity_date'], message: 'Maturity must be after the payment date' })
  }
}

export const FinanceChequeCreateSchema = z.union([
  chequeFields.extend({ invoice_ids: z.array(id).min(1) }).strict(),
  chequeFields.extend({
    payment_type: z.literal('inbound'), partner_id: id,
    cheque_number: z.string().trim().min(1).max(32), cheque_bank_name: z.string().trim().min(1).max(120),
  }).strict(),
  chequeFields.extend({ payment_type: z.literal('outbound'), partner_id: id, cheque_number: checkNumber.optional() }).strict(),
]).superRefine(maturityAfterPayment)

export const FinanceChequePatchSchema = chequeFields.partial().extend({
  cheque_number: z.string().trim().min(1).max(32).nullable().optional(),
  cheque_bank_name: z.string().trim().min(1).max(120).nullable().optional(),
}).strict().refine(requirePatchField, PATCH_MESSAGE)
  .superRefine(maturityAfterPayment)

export const FinanceChequeBounceSchema = z.object({ bounce_date: day, reason: text.trim().min(1) }).strict()
export const FinanceChequeMarkPrintedSchema = z.object({ check_number: checkNumber.optional() }).strict()
export const FinanceChequeListSchema = list(FinanceChequeSchema)

const count = z.number().int().nonnegative()
export const FinanceChequeSummarySchema = z.object({
  statuses: z.record(FinanceChequeStatusSchema, z.object({
    count,
    totals: z.array(z.object({ currency, amount: z.number() }).strict()),
  }).strict()),
  postdated_open_count: count,
  maturing_soon_count: count,
  setup: z.object({ incoming_ready: z.boolean(), outgoing_ready: z.boolean(), deposit_ready: z.boolean() }).strict(),
}).strict()

export const FinanceChequeDepositSchema = depositRef.extend({
  journal: FinanceRefSchema,
  bank_journal: FinanceRefSchema,
  currency,
  total_amount: z.number(),
  check_count: count,
  cleared: z.boolean(),
}).strict()

export const FinanceChequeDepositDetailSchema = FinanceChequeDepositSchema.extend({
  cheques: z.array(FinanceChequeSchema),
  move: FinanceRefSchema.nullable(),
  ...financeActions(FinanceChequeDepositActionSchema),
}).strict()

export const FinanceChequeDepositListSchema = list(FinanceChequeDepositSchema)
const chequeIds = z.array(id).refine(ids => new Set(ids).size === ids.length, 'Cheque IDs must be unique')
export const FinanceChequeDepositCreateSchema = z.object({
  deposit_date: day,
  journal_id: id,
  bank_journal_id: id,
  cheque_ids: chequeIds.optional(),
}).strict()
export const FinanceChequeDepositPatchSchema = FinanceChequeDepositCreateSchema.omit({ journal_id: true }).partial().strict()
  .refine(requirePatchField, PATCH_MESSAGE)

export type FinanceChequeStatus = z.infer<typeof FinanceChequeStatusSchema>
export type FinanceChequeAction = z.infer<typeof FinanceChequeActionSchema>
export type FinanceCheque = z.infer<typeof FinanceChequeSchema>
export type FinanceChequeDetail = z.infer<typeof FinanceChequeDetailSchema>
export type FinanceChequeList = z.infer<typeof FinanceChequeListSchema>
export type FinanceChequeCreate = z.infer<typeof FinanceChequeCreateSchema>
export type FinanceChequePatch = z.infer<typeof FinanceChequePatchSchema>
export type FinanceChequeBounce = z.infer<typeof FinanceChequeBounceSchema>
export type FinanceChequeMarkPrinted = z.infer<typeof FinanceChequeMarkPrintedSchema>
export type FinanceChequeSummary = z.infer<typeof FinanceChequeSummarySchema>
export type FinanceChequeDepositState = z.infer<typeof FinanceChequeDepositStateSchema>
export type FinanceChequeDepositAction = z.infer<typeof FinanceChequeDepositActionSchema>
export type FinanceChequeDeposit = z.infer<typeof FinanceChequeDepositSchema>
export type FinanceChequeDepositDetail = z.infer<typeof FinanceChequeDepositDetailSchema>
export type FinanceChequeDepositList = z.infer<typeof FinanceChequeDepositListSchema>
export type FinanceChequeDepositCreate = z.infer<typeof FinanceChequeDepositCreateSchema>
export type FinanceChequeDepositPatch = z.infer<typeof FinanceChequeDepositPatchSchema>
