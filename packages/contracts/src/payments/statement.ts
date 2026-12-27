import { z } from 'zod'
import { SavedCardSchema } from './cards'
import { PayableStatusSchema, PaymentCompanyContactSchema } from './document'

/** Where one invoice of a statement stands: as on its own pay page, or `covered` when the customer's credit leaves nothing of it to pay. */
export const StatementInvoiceStatusSchema = z.enum([...PayableStatusSchema.options, 'covered'])

/**
 * What one customer owes in one currency across every open invoice of the statement. `credit` is the customer's whole
 * open credit; `amount_due` is what is left once it is deducted, never below zero. A currency with a credit and no open
 * invoice is listed too. Part of the credit may wait while a payment that needs none of it is on its way.
 */
export const StatementBalanceSchema = z.object({
  currency: z.string().length(3),
  credit: z.number().nonnegative(),
  amount_due: z.number().nonnegative(),
}).strict()

/**
 * The first screen of a customer's statement portal, reached by the secret link of that customer.
 * `id` is the statement's, not the customer's. `card_provider_id` is the gateway a new card may be saved at, or null
 * when the company does not let its customers save cards or no enabled gateway can keep one; the saved `cards` are
 * listed and may be removed either way.
 */
export const StatementSchema = z.object({
  id: z.number().int().positive(),
  merchant: z.string().min(1),
  company_contact: PaymentCompanyContactSchema,
  company_vat: z.string().nullable(),
  company_registry: z.string().nullable(),
  customer_name: z.string().min(1),
  balances: z.array(StatementBalanceSchema),
  cards: z.array(SavedCardSchema),
  card_provider_id: z.number().int().positive().nullable(),
}).strict()

/**
 * One posted invoice of the customer; `open=true` lists the unpaid ones by due date, otherwise the newest come first.
 * `credit` is the part of the customer's credit taken off this invoice, and `amount_due` what is left to pay.
 */
export const StatementInvoiceSchema = z.object({
  id: z.number().int().positive(),
  number: z.string().min(1),
  date: z.iso.date(),
  due_date: z.iso.date().nullable(),
  currency: z.string().length(3),
  amount_total: z.number(),
  credit: z.number().nonnegative(),
  amount_due: z.number(),
  status: StatementInvoiceStatusSchema,
  overdue: z.boolean(),
}).strict()

export const StatementInvoiceListSchema = z.object({
  items: z.array(StatementInvoiceSchema),
  total: z.number().int().nonnegative(),
}).strict()

/** POST body that closes an invoice the credit covers, with that credit: the invoice is named in the path and nothing is charged. */
export const StatementSettleSchema = z.object({
  access_token: z.string().min(1).max(128),
}).strict()

/** Where the invoice stands after it. */
export const StatementSettledSchema = z.object({
  status: StatementInvoiceStatusSchema,
}).strict()

/** Money received from the customer, or given back (`refund`); `online` says it went through a payment gateway. */
export const StatementPaymentSchema = z.object({
  reference: z.string().min(1),
  date: z.iso.date(),
  kind: z.enum(['payment', 'refund']),
  amount: z.number().nonnegative(),
  currency: z.string().length(3),
  online: z.boolean(),
  invoice_numbers: z.array(z.string().min(1)),
}).strict()

export const StatementPaymentListSchema = z.object({
  items: z.array(StatementPaymentSchema),
  total: z.number().int().nonnegative(),
}).strict()

/** POST body that removes a saved card: the card is named in the path. */
export const StatementCardRemoveSchema = z.object({
  access_token: z.string().min(1).max(128),
}).strict()

export const StatementCardRemovedSchema = z.object({
  removed: z.literal(true),
}).strict()

/**
 * The statement link of a customer as staff see it; `path` and `issued_at` are null while no link is issued. `can_issue` is
 * whether the caller may issue and replace it. Without that the right is missing in one of the branches the link shows: `path`
 * is null for an issued link too, which the caller may only withdraw.
 */
export const StatementLinkSchema = z.object({
  customer_id: z.number().int().positive(),
  issued_at: z.iso.datetime().nullable(),
  path: z.string().regex(/^\/pay\/statement\/\d+\?access_token=[\w-]+$/).nullable(),
  can_issue: z.boolean(),
}).strict()

export type StatementInvoiceStatus = z.infer<typeof StatementInvoiceStatusSchema>
export type StatementBalance = z.infer<typeof StatementBalanceSchema>
export type Statement = z.infer<typeof StatementSchema>
export type StatementInvoice = z.infer<typeof StatementInvoiceSchema>
export type StatementInvoiceList = z.infer<typeof StatementInvoiceListSchema>
export type StatementPayment = z.infer<typeof StatementPaymentSchema>
export type StatementPaymentList = z.infer<typeof StatementPaymentListSchema>
export type StatementCardRemove = z.infer<typeof StatementCardRemoveSchema>
export type StatementCardRemoved = z.infer<typeof StatementCardRemovedSchema>
export type StatementLink = z.infer<typeof StatementLinkSchema>
