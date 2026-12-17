import { z } from 'zod'
import { FinanceApprovalDetailSchema, FinanceApprovalSummarySchema } from './approvals'
import {
  currency,
  day,
  FinanceRefSchema,
  financeActions,
  financeWithholdingSettlementReasons,
  FinanceWithholdingRefusalDetailsSchema,
  id,
  list,
} from './shared'

export const FinanceWithholdingKindSchema = z.enum(['D', 'G'])

/**
 * One withholding row of a payment, in its currency. `D` is deducted from what the vendor receives (stock payment
 * withholding line); `G` is borne by the company (cash-basis tax of the settled bill), never deducted. `estimated` on a
 * draft or a preview, `posted` once realised, `reversed` on a cancelled payment.
 */
export const FinancePaymentWithholdingLineSchema = z.object({
  tax: FinanceRefSchema,
  kind: FinanceWithholdingKindSchema,
  base: z.number(),
  amount: z.number(),
  currency,
  stage: z.enum(['estimated', 'posted', 'reversed']),
}).strict()

export const FinancePaymentActionSchema = z.enum(['cancel', 'reset_to_draft', 'post', 'edit', 'allocate', 'unallocate'])

export const FinancePaymentSchema = z.object({
  id,
  /** Null until a number is assigned. */
  name: z.string().nullable(),
  payment_type: z.enum(['inbound', 'outbound']),
  is_cheque: z.boolean(),
  partner_type: z.enum(['customer', 'supplier']),
  state: z.enum(['draft', 'in_process', 'paid', 'canceled', 'rejected']),
  partner: FinanceRefSchema.nullable(),
  journal: FinanceRefSchema,
  date: day,
  memo: z.string(),
  currency,
  amount: z.number(),
  /** What the vendor receives: `amount` less the deducted (`D`) withholding, in the payment currency. */
  net_amount: z.number(),
  /** [] when the payment withholds nothing. */
  withholding_lines: z.array(FinancePaymentWithholdingLineSchema),
  /** What a posted payment still holds open on the partner's account (an advance, an overpayment); zero otherwise. */
  unallocated: z.number(),
  /** The exchange gain (positive) or loss (negative) in the company currency that settling foreign-currency items produced. */
  exchange_difference: z.number(),
  /** Actual matched invoices, never draft settlement intent. */
  invoices: z.array(FinanceRefSchema),
  approval: FinanceApprovalSummarySchema,
  ...financeActions(FinancePaymentActionSchema),
}).strict()

export const FinancePaymentListSchema = list(FinancePaymentSchema)

const allocationIntent = z.object({
  invoice: FinanceRefSchema,
  amount: z.number().nonnegative(),
  currency,
}).strict()

/** Payment GET detail and write result. A draft may hold an intent but cannot have settled it. */
export const FinancePaymentDetailSchema = FinancePaymentSchema.extend({
  approval: FinanceApprovalDetailSchema,
  intended_allocations: z.array(allocationIntent),
  paired_payment: FinanceRefSchema.extend({ name: z.string().nullable() }).strict().nullable(),
}).strict()

/** POST /finance/payments/{id}/post reconstructs its allocation from the persisted draft. */
export const FinancePaymentPostSchema = z.object({}).strict()

/** POST /finance/payments/transfer: both legs in their actual accounting state (draft or posted). */
export const FinancePaymentTransferResultSchema = z.object({
  outbound: FinancePaymentDetailSchema,
  inbound: FinancePaymentDetailSchema,
}).strict()

/** A refusal a withholding registration would meet: its code and the details its error would carry. */
export const FinancePaymentWithholdingBlockerSchema = z.object({
  code: z.enum(financeWithholdingSettlementReasons),
  details: FinanceWithholdingRefusalDetailsSchema,
}).strict()

/** POST /finance/payments/withholding-preview (`finance.payments.manage`): the registration body, nothing persisted. */
export const FinancePaymentWithholdingPreviewSchema = z.object({
  amount: z.number(),
  net_amount: z.number(),
  currency,
  withholding_lines: z.array(FinancePaymentWithholdingLineSchema),
  /** The withholding refusal the registration would meet now, with the bills, lines or setup it concerns. */
  blockers: z.array(FinancePaymentWithholdingBlockerSchema),
}).strict()

export type FinancePaymentAction = z.infer<typeof FinancePaymentActionSchema>
export type FinancePayment = z.infer<typeof FinancePaymentSchema>
export type FinancePaymentList = z.infer<typeof FinancePaymentListSchema>
export type FinancePaymentDetail = z.infer<typeof FinancePaymentDetailSchema>
export type FinancePaymentPost = z.infer<typeof FinancePaymentPostSchema>
export type FinancePaymentTransferResult = z.infer<typeof FinancePaymentTransferResultSchema>
export type FinanceWithholdingKind = z.infer<typeof FinanceWithholdingKindSchema>
export type FinancePaymentWithholdingLine = z.infer<typeof FinancePaymentWithholdingLineSchema>
export type FinancePaymentWithholdingBlocker = z.infer<typeof FinancePaymentWithholdingBlockerSchema>
export type FinancePaymentWithholdingPreview = z.infer<typeof FinancePaymentWithholdingPreviewSchema>
