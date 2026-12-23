import { z } from 'zod'
import { SavedCardSchema } from './cards'
import { PayableStatusSchema, PaymentCompanyContactSchema } from './document'

/** What one customer owes in one currency across every open invoice of the statement. */
export const StatementBalanceSchema = z.object({
  currency: z.string().length(3),
  amount_due: z.number(),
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

/** One posted invoice of the customer; `open=true` lists the unpaid ones by due date, otherwise the newest come first. */
export const StatementInvoiceSchema = z.object({
  id: z.number().int().positive(),
  number: z.string().min(1),
  date: z.iso.date(),
  due_date: z.iso.date().nullable(),
  currency: z.string().length(3),
  amount_total: z.number(),
  amount_due: z.number(),
  status: PayableStatusSchema,
  overdue: z.boolean(),
}).strict()

export const StatementInvoiceListSchema = z.object({
  items: z.array(StatementInvoiceSchema),
  total: z.number().int().nonnegative(),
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

/** The statement link of a customer as staff see it; `path` and `issued_at` are null while no link is issued. */
export const StatementLinkSchema = z.object({
  customer_id: z.number().int().positive(),
  issued_at: z.iso.datetime().nullable(),
  path: z.string().regex(/^\/pay\/statement\/\d+\?access_token=[\w-]+$/).nullable(),
}).strict()

export type StatementBalance = z.infer<typeof StatementBalanceSchema>
export type Statement = z.infer<typeof StatementSchema>
export type StatementInvoice = z.infer<typeof StatementInvoiceSchema>
export type StatementInvoiceList = z.infer<typeof StatementInvoiceListSchema>
export type StatementPayment = z.infer<typeof StatementPaymentSchema>
export type StatementPaymentList = z.infer<typeof StatementPaymentListSchema>
export type StatementCardRemove = z.infer<typeof StatementCardRemoveSchema>
export type StatementCardRemoved = z.infer<typeof StatementCardRemovedSchema>
export type StatementLink = z.infer<typeof StatementLinkSchema>
