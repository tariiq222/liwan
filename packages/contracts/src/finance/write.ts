import { z } from 'zod'
import { FinanceAnalyticDistributionInputSchema } from './analytic'
import { FinancePurchaseNatureSchema } from './fiscal-positions'
import { FinanceWithholdingKindSchema } from './payments'
import { FinanceVendorWithholdingSchema } from './settings'
import { currency, day, FinanceRefSchema, id, money, PATCH_MESSAGE, requirePatchField, text } from './shared'

export const FinanceWritableMoveTypeSchema = z.enum(['out_invoice', 'in_invoice', 'out_refund', 'in_refund'])

export const FinanceInvoiceLineInputSchema = z.object({
  // Both are required unless the line names a product, which gives its label and its unit price as typed on it.
  name: text.trim().min(1).optional(),
  price_unit: money.optional(),
  // Customer invoices and credit notes only (a vendor bill line answers 422): a product of the products service.
  product_id: id.optional(),
  quantity: money.nonnegative().optional(),
  discount: z.number().min(0).max(100).optional(),
  // Omitted: the account's default taxes apply. An empty list: no tax.
  tax_ids: z.array(id).optional(),
  account_id: id.optional(),
  analytic_distribution: FinanceAnalyticDistributionInputSchema.optional(),
  // Vendor bills only: posting the bill creates a draft asset on this profile.
  asset_profile_id: id.optional(),
  // Vendor bills and refunds only: explicit supply nature (`goods`, `service`, `customs_vat`); null clears on draft edit.
  purchase_nature: FinancePurchaseNatureSchema.nullable().optional(),
}).strict().superRefine((line, ctx) => {
  if (line.product_id !== undefined) return
  if (line.name === undefined) ctx.addIssue({ code: 'custom', path: ['name'], message: 'a line without a product needs a name' })
  if (line.price_unit === undefined) ctx.addIssue({ code: 'custom', path: ['price_unit'], message: 'a line without a product needs a unit price' })
})

// A body that carries `lines` replaces every line of the draft; one without keeps them.
const lines = z.array(FinanceInvoiceLineInputSchema).min(1)

export const FinanceInvoiceCreateSchema = z.object({
  move_type: FinanceWritableMoveTypeSchema,
  partner_id: id,
  /** Chosen at creation only; it defaults to the company's first journal of the document's kind. */
  journal_id: id.optional(),
  lines,
  invoice_date: day.nullable().optional(),
  invoice_date_due: day.nullable().optional(),
  /** Derives the due date from the invoice date unless `invoice_date_due` is also sent; null clears the term. */
  payment_term_id: id.nullable().optional(),
  currency: z.string().min(1).optional(),
  ref: text.optional(),
}).strict()

export const FinanceInvoicePatchSchema = FinanceInvoiceCreateSchema.omit({ move_type: true, journal_id: true }).partial().strict()
  .refine(requirePatchField, PATCH_MESSAGE)

export const FinanceInvoiceTaxPreviewLineInputSchema = z.object({
  name: text.optional(),
  price_unit: money.optional(),
  product_id: id.optional(),
  quantity: money.nonnegative().optional(),
  discount: z.number().min(0).max(100).optional(),
  tax_ids: z.array(id).optional(),
  account_id: id.optional(),
  purchase_nature: FinancePurchaseNatureSchema.nullable().optional(),
}).strict().superRefine((line, ctx) => {
  if (line.product_id !== undefined) return
  if (line.price_unit === undefined) ctx.addIssue({ code: 'custom', path: ['price_unit'], message: 'a line without a product needs a unit price' })
})

/** POST /finance/invoices/tax-preview (`finance.invoices.manage`): non-persisting tax calculation via the live resolver. */
export const FinanceInvoiceTaxPreviewRequestSchema = z.object({
  invoice_id: id.optional(),
  move_type: FinanceWritableMoveTypeSchema,
  partner_id: id,
  journal_id: id.optional(),
  invoice_date: day.nullable().optional(),
  currency: z.string().min(1).optional(),
  lines: z.array(FinanceInvoiceTaxPreviewLineInputSchema).min(1),
}).strict()

/**
 * A tax of an invoice line (invoice detail and tax preview): its ref and `withholding`, the kind of withholding tax it is
 * (`D` deducted from the payment, `G` borne by the company), read from the tax itself whatever the setting or the
 * vendor; null for any other tax.
 */
export const FinanceLineTaxSchema = FinanceRefSchema.extend({
  withholding: FinanceWithholdingKindSchema.nullable(),
}).strict()

export const FinanceInvoiceTaxPreviewLineSchema = z.object({
  taxes: z.array(FinanceLineTaxSchema),
  untaxed: z.number(),
  tax: z.number(),
  total: z.number(),
}).strict()

/** The Saudi withholding categories of the stock chart, each with a gross (`G`) and a deducted (`D`) tax. */
export const FinanceWithholdingCategorySchema = z.enum([
  'rental', 'tickets_or_air_freight', 'international_telecommunication', 'distributed_profits',
  'insurance_and_reinsurance', 'royalties', 'others', 'managerial',
])

/** A withholding tax the company can put on a service line: `D` deducted from the payment, `G` borne by the company. */
export const FinanceInvoiceWithholdingOptionSchema = z.object({
  tax: FinanceRefSchema,
  kind: FinanceWithholdingKindSchema,
  category: FinanceWithholdingCategorySchema,
  rate: z.number(),
  /** The stock chart ships the deducted taxes archived: a tax manager activates one before it is used. */
  active: z.boolean(),
}).strict()

/**
 * The withholding prompt: `applicable` once the company's `vendor_withholding` is `suggest` or `enforce` and the bill
 * of a non-resident vendor has a service line; `options` and `missing_line_indexes` are empty otherwise. The selection
 * itself is a tax in the line's `tax_ids`.
 */
export const FinanceInvoiceWithholdingPreviewSchema = z.object({
  mode: FinanceVendorWithholdingSchema,
  applicable: z.boolean(),
  options: z.array(FinanceInvoiceWithholdingOptionSchema),
  missing_line_indexes: z.array(z.number().int().nonnegative()),
}).strict()

export const FinanceInvoiceTaxPreviewSchema = z.object({
  fiscal_position: FinanceRefSchema.nullable(),
  lines: z.array(FinanceInvoiceTaxPreviewLineSchema),
  currency,
  withholding: FinanceInvoiceWithholdingPreviewSchema,
}).strict()

export const FinancePaymentRegisterSchema = z.object({
  invoice_ids: z.array(id).min(1),
  amount: money.positive(),
  payment_date: day,
  journal_id: id,
  payment_method_line_id: id.optional(),
  memo: text.optional(),
}).strict()

/** A receipt (`inbound`) or payment (`outbound`) that names no invoice: an advance, or money to allocate later. */
export const FinancePaymentStandaloneSchema = z.object({
  payment_type: z.enum(['inbound', 'outbound']),
  /** Defaults to the customer for a receipt and the vendor for a payment; a refund of a customer advance is an outbound payment to a customer. */
  partner_type: z.enum(['customer', 'supplier']).optional(),
  partner_id: id,
  amount: money.positive(),
  payment_date: day,
  journal_id: id,
  payment_method_line_id: id.optional(),
  memo: text.optional(),
}).strict()

/** Money moved between two bank or cash journals through the company's transfer account. */
export const FinancePaymentTransferSchema = z.object({
  from_journal_id: id,
  to_journal_id: id,
  amount: money.positive(),
  payment_date: day,
  memo: text.optional(),
}).strict()

/** Only a draft payment is edited (for example after a reset to draft). */
export const FinancePaymentPatchSchema = FinancePaymentStandaloneSchema.omit({ payment_type: true, partner_type: true, partner_id: true }).partial().strict()
  .refine(requirePatchField, PATCH_MESSAGE)

/** Exactly one non-empty list: the invoices, or the payments (a refund), the payment is set against. */
export const FinancePaymentAllocateSchema = z.object({
  invoice_ids: z.array(id).min(1).optional(),
  payment_ids: z.array(id).min(1).optional(),
}).strict().refine(body => Number(!!body.invoice_ids) + Number(!!body.payment_ids) === 1, 'give either invoice_ids or payment_ids')

export type FinanceInvoiceLineInput = z.infer<typeof FinanceInvoiceLineInputSchema>
export type FinanceInvoiceCreate = z.infer<typeof FinanceInvoiceCreateSchema>
export type FinanceInvoicePatch = z.infer<typeof FinanceInvoicePatchSchema>
export type FinanceInvoiceTaxPreviewLineInput = z.infer<typeof FinanceInvoiceTaxPreviewLineInputSchema>
export type FinanceInvoiceTaxPreviewRequest = z.infer<typeof FinanceInvoiceTaxPreviewRequestSchema>
export type FinanceLineTax = z.infer<typeof FinanceLineTaxSchema>
export type FinanceInvoiceTaxPreviewLine = z.infer<typeof FinanceInvoiceTaxPreviewLineSchema>
export type FinanceWithholdingCategory = z.infer<typeof FinanceWithholdingCategorySchema>
export type FinanceInvoiceWithholdingOption = z.infer<typeof FinanceInvoiceWithholdingOptionSchema>
export type FinanceInvoiceWithholdingPreview = z.infer<typeof FinanceInvoiceWithholdingPreviewSchema>
export type FinanceInvoiceTaxPreview = z.infer<typeof FinanceInvoiceTaxPreviewSchema>
export type FinancePaymentRegister = z.infer<typeof FinancePaymentRegisterSchema>
export type FinancePaymentTransfer = z.infer<typeof FinancePaymentTransferSchema>
export type FinancePaymentStandalone = z.infer<typeof FinancePaymentStandaloneSchema>
export type FinancePaymentPatch = z.infer<typeof FinancePaymentPatchSchema>
export type FinancePaymentAllocate = z.infer<typeof FinancePaymentAllocateSchema>
