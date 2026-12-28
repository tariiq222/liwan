import { z } from 'zod'
import { FinanceAnalyticShareSchema } from './analytic'
import { FinanceApprovalDetailSchema, FinanceApprovalSummarySchema } from './approvals'
import { FinancePurchaseNatureSchema } from './fiscal-positions'
import { FinanceScheduleSchema } from './recurring'
import { currency, day, FinanceActionBlockReasonSchema, FinanceRefSchema, financeActions, id, list, money, PATCH_MESSAGE, requirePatchField, text } from './shared'
import { FinanceZatcaModeSchema } from './setup'
import { FinanceLineTaxSchema } from './write'
import { FinanceZatcaSubmissionSchema } from './zatca'

export { FinanceActionBlockReasonSchema, FinanceRefSchema }

export const FinanceMoveTypeSchema = z.enum([
  'out_invoice', 'out_refund', 'in_invoice', 'in_refund', 'out_receipt', 'in_receipt',
])
export const FinanceMoveStateSchema = z.enum(['draft', 'posted', 'cancel'])
export const FinancePaymentStateSchema = z.enum([
  'not_paid', 'in_payment', 'paid', 'partial', 'reversed', 'blocked', 'invoicing_legacy',
])

export const FinanceInvoiceActionSchema = z.enum([
  'schedule', 'unschedule',
  'edit', 'delete', 'post', 'reset_to_draft', 'cancel', 'debit_note', 'credit_note', 'register_payment', 'pdf', 'send', 'zatca_submit', 'zatca_retry',
])

export const FinanceInvoiceSchema = z.object({
  id,
  /** Null until a number is assigned. */
  name: z.string().nullable(),
  move_type: FinanceMoveTypeSchema,
  state: FinanceMoveStateSchema,
  payment_state: FinancePaymentStateSchema,
  partner: FinanceRefSchema.nullable(),
  /** Null for a caller who may not read the journal (a branch user, a journal of the parent company). */
  journal: FinanceRefSchema.nullable(),
  /** Accounting posting date; may differ from `invoice_date` on a late purchase bill in `first_open_period` mode. */
  date: day,
  invoice_date: day.nullable(),
  invoice_date_due: day.nullable(),
  /** The term that derives the due date; null when the due date was typed. */
  payment_term: FinanceRefSchema.nullable(),
  currency,
  amount_untaxed: z.number(),
  amount_tax: z.number(),
  amount_total: z.number(),
  amount_residual: z.number(),
  /** The ZATCA environment the document was created in; a sandbox or simulation one is a test document. Null for a document with no ZATCA submission. */
  zatca_environment: FinanceZatcaModeSchema.nullable(),
  schedule: FinanceScheduleSchema,
  approval: FinanceApprovalSummarySchema,
}).strict()

export const FinanceInvoiceLineSchema = z.object({
  id,
  name: z.string(),
  /** The product of the products service the line names (customer invoices and credit notes only); null otherwise. */
  product: FinanceRefSchema.nullable(),
  account: FinanceRefSchema.nullable(),
  quantity: z.number(),
  price_unit: z.number(),
  discount: z.number(),
  taxes: z.array(FinanceLineTaxSchema),
  price_subtotal: z.number(),
  price_total: z.number(),
  analytic_distribution: z.array(FinanceAnalyticShareSchema),
  /** The asset profile and the asset a vendor-bill line capitalises into; null for a caller who cannot read fixed assets. */
  asset_profile: FinanceRefSchema.nullable(),
  asset: FinanceRefSchema.nullable(),
  /** Explicit purchase nature for vendor bills/refunds (`goods`, `service`, `customs_vat`); null when unset or on sale documents. */
  purchase_nature: FinancePurchaseNatureSchema.nullable(),
}).strict()

/** ZATCA facts of a Saudi sale document; the QR payload is base64 TLV, null until the document is posted. */
export const FinanceInvoiceZatcaSchema = z.object({
  qr_code: z.string().min(1).nullable(),
  confirmation_datetime: z.string().datetime().nullable(),
  submission: FinanceZatcaSubmissionSchema,
}).strict()

/**
 * How the mail of a document to its customer stands. `at` is when it left or was last tried, or while it waits the time
 * planned for it (null while a failed mail waits for a retry). `with_document` is false when it went as a link, without the
 * PDF. The last three are null when no mail is on record: a document never sent, or sent longer ago than mail is kept.
 * `to` is also null for a reader who holds neither `finance.invoices.post` nor `customers.read`.
 */
export const FinanceInvoiceDeliverySchema = z.object({
  status: z.enum(['not_sent', 'waiting', 'sent', 'failed']),
  at: z.string().datetime().nullable(),
  to: z.string().min(1).nullable(),
  with_document: z.boolean().nullable(),
}).strict()

/**
 * `POST /finance/invoices/{id}/send` (`finance.invoices.post`): mails a posted customer invoice, debit note or credit note
 * and answers its detail. A document whose `delivery` is `sent` or `failed` is mailed again only with `resend`.
 */
export const FinanceInvoiceSendSchema = z.object({ resend: z.boolean().optional() }).strict()

/** The sales order an invoice was made from, named only to a caller who reads that order in Sales (the finance bridge). */
export const FinanceSourceOrderSchema = z.object({ id, number: z.string().min(1) }).strict()

export const FinanceInvoiceDetailSchema = FinanceInvoiceSchema.extend({
  approval: FinanceApprovalDetailSchema,
  ref: z.string(),
  /** Fiscal position applied on the document; null when none applies. */
  fiscal_position: FinanceRefSchema.nullable(),
  /** The sales order it was made from; present only with the sales bridge, null for a caller who cannot read that order. */
  source_order: FinanceSourceOrderSchema.nullable().optional(),
  debit_origin: FinanceRefSchema.nullable(),
  credit_origin: FinanceRefSchema.nullable(),
  /** Null for every document that is not a Saudi sale document. */
  zatca: FinanceInvoiceZatcaSchema.nullable(),
  /** The payment reminders are on and this posted, not fully paid customer invoice has no deliverable address to remind. */
  reminder_email_missing: z.boolean(),
  delivery: FinanceInvoiceDeliverySchema,
  lines: z.array(FinanceInvoiceLineSchema),
  ...financeActions(FinanceInvoiceActionSchema),
}).strict()

/** `POST /finance/invoices/{id}/post`: full invoice detail plus action-only warnings (never cached on GET/list). */
export const FinanceInvoicePostSchema = FinanceInvoiceDetailSchema.extend({
  warnings: z.array(z.literal('credit_limit_exceeded')).max(1),
}).strict()

export const FinanceAccountTypeSchema = z.enum([
  'asset_receivable', 'asset_cash', 'asset_current', 'asset_non_current', 'asset_prepayments',
  'asset_fixed', 'liability_payable', 'liability_credit_card', 'liability_current',
  'liability_non_current', 'equity', 'equity_unaffected', 'income', 'income_other', 'expense',
  'expense_other', 'expense_depreciation', 'expense_direct_cost', 'off_balance',
])

export const FinanceAccountSchema = z.object({
  id,
  code: z.string(),
  name: z.string(),
  account_type: FinanceAccountTypeSchema,
  reconcile: z.boolean(),
  currency: currency.nullable(),
  active: z.boolean(),
}).strict()

export const FinanceJournalPaymentMethodSchema = z.object({
  id,
  code: z.string().min(1),
  name: z.string(),
  payment_account: FinanceRefSchema.nullable(),
}).strict()

export const FinanceJournalSchema = z.object({
  id,
  name: z.string(),
  code: z.string(),
  type: z.enum(['sale', 'purchase', 'cash', 'bank', 'credit', 'general']),
  currency,
  default_account: FinanceRefSchema.nullable(),
  bank_acc_number: z.string().nullable(),
  bank_name: z.string().nullable(),
  check_manual_sequencing: z.boolean().nullable(),
  check_next_number: z.string().nullable(),
  inbound_payment_methods: z.array(FinanceJournalPaymentMethodSchema),
  outbound_payment_methods: z.array(FinanceJournalPaymentMethodSchema),
  active: z.boolean(),
}).strict()

export const FinanceTaxSchema = z.object({
  id,
  name: z.string(),
  type_tax_use: z.enum(['sale', 'purchase']),
  amount_type: z.enum(['percent', 'fixed', 'division']),
  amount: z.number(),
  /** The computed answer: a sale tax follows the company's price mode, a purchase tax its own stored answer. */
  price_include: z.boolean(),
  /** True for a purchase tax only: a sale tax carries no answer of its own, so the company's mode decides. */
  price_include_editable: z.boolean(),
  /** Where the tax amount is booked; `null` when it follows the base line's account. */
  tax_account: FinanceRefSchema.nullable(),
  active: z.boolean(),
  /** True once journal items use it: its rate, kind and price-include setting are then fixed. */
  used: z.boolean(),
}).strict()

export const FinancePaymentTermLineSchema = z.object({
  value: z.enum(['percent', 'fixed']),
  value_amount: z.number(),
  nb_days: z.number().int(),
  delay_type: z.enum(['days_after', 'days_after_end_of_month', 'days_after_end_of_next_month', 'days_end_of_month_on_the']),
}).strict()

export const FinancePaymentTermSchema = z.object({
  id,
  name: z.string(),
  /** True for a term shared by every company (it comes with the chart): it is read-only here. */
  shared: z.boolean(),
  active: z.boolean(),
  lines: z.array(FinancePaymentTermLineSchema),
}).strict()

export const FinanceInvoiceListSchema = list(FinanceInvoiceSchema)
export const FinanceAccountListSchema = list(FinanceAccountSchema)
export const FinanceJournalListSchema = list(FinanceJournalSchema)
export const FinanceTaxListSchema = list(FinanceTaxSchema)
export const FinancePaymentTermListSchema = list(FinancePaymentTermSchema)

export type FinanceSourceOrder = z.infer<typeof FinanceSourceOrderSchema>
export type FinanceRef = z.infer<typeof FinanceRefSchema>
export type FinanceActionBlockReason = z.infer<typeof FinanceActionBlockReasonSchema>
export type FinanceInvoiceAction = z.infer<typeof FinanceInvoiceActionSchema>
export type FinanceInvoice = z.infer<typeof FinanceInvoiceSchema>
export type FinanceInvoiceLine = z.infer<typeof FinanceInvoiceLineSchema>
export type FinanceInvoiceZatca = z.infer<typeof FinanceInvoiceZatcaSchema>
export type FinanceInvoiceDetail = z.infer<typeof FinanceInvoiceDetailSchema>
export type FinanceInvoiceDelivery = z.infer<typeof FinanceInvoiceDeliverySchema>
export type FinanceInvoiceSend = z.infer<typeof FinanceInvoiceSendSchema>
export type FinanceAccount = z.infer<typeof FinanceAccountSchema>
export type FinanceJournal = z.infer<typeof FinanceJournalSchema>
export type FinanceTax = z.infer<typeof FinanceTaxSchema>
export type FinancePaymentTerm = z.infer<typeof FinancePaymentTermSchema>
export type FinancePaymentTermLine = z.infer<typeof FinancePaymentTermLineSchema>
export type FinanceInvoiceList = z.infer<typeof FinanceInvoiceListSchema>
export type FinanceAccountList = z.infer<typeof FinanceAccountListSchema>
export type FinanceJournalList = z.infer<typeof FinanceJournalListSchema>
export type FinanceTaxList = z.infer<typeof FinanceTaxListSchema>
export type FinancePaymentTermList = z.infer<typeof FinancePaymentTermListSchema>

// The request bodies of the setup records: accounts, journals, taxes and payment terms.
const currencyCode = z.string().min(1).max(8).nullable()

/** POST /finance/accounts (`finance.accounts.manage`). `currency` is a code; `null` means the company currency. */
export const FinanceAccountCreateSchema = z.object({
  code: text.min(1),
  name: text.min(1),
  account_type: FinanceAccountTypeSchema,
  reconcile: z.boolean().optional(),
  currency: currencyCode.optional(),
}).strict()

/** PATCH /finance/accounts/{id}. An account with journal items keeps its type (422 `account_in_use`). */
export const FinanceAccountPatchSchema = FinanceAccountCreateSchema.partial().strict()
  .refine(requirePatchField, PATCH_MESSAGE)

const JournalTypeSchema = z.enum(['sale', 'purchase', 'cash', 'bank', 'credit', 'general'])
const journalMethodAccounts = z.array(z.object({
  code: z.string().min(1),
  payment_account_id: id.nullable(),
}).strict()).refine(methods => new Set(methods.map(method => method.code)).size === methods.length, 'Payment methods must be unique')

const journalBankFields = {
  bank_acc_number: text.trim().min(1).nullable().optional(),
  bank_name: z.string().trim().min(1).max(120).nullable().optional(),
  check_manual_sequencing: z.boolean().optional(),
  check_next_number: z.string().regex(/^[0-9]{1,18}$/).refine(number => Number(number) >= 1 && Number(number) <= 2147483647).optional(),
  inbound_payment_methods: journalMethodAccounts.optional(),
  outbound_payment_methods: journalMethodAccounts.optional(),
}

/** POST /finance/journals (`finance.journals.manage`). A bank or cash journal names its default account. */
export const FinanceJournalCreateSchema = z.object({
  name: text.min(1),
  code: text.min(1),
  type: JournalTypeSchema,
  currency: currencyCode.optional(),
  default_account_id: id.optional(),
  ...journalBankFields,
}).strict().refine(
  body => !['bank', 'cash'].includes(body.type) || body.default_account_id !== undefined,
  'a bank or cash journal needs default_account_id',
)

/** PATCH /finance/journals/{id}: the type is fixed at creation. */
export const FinanceJournalPatchSchema = z.object({
  name: text.min(1).optional(),
  code: text.min(1).optional(),
  currency: currencyCode.optional(),
  default_account_id: id.optional(),
  ...journalBankFields,
}).strict().refine(requirePatchField, PATCH_MESSAGE)

/**
 * POST /finance/taxes (`finance.taxes.manage`). `tax_account_id` is where the tax amount is booked.
 * A sale tax follows the company's price mode and refuses `price_include` (422 `invalid` on that field); a purchase
 * tax always keeps an explicit answer, "tax added" unless `price_include` is sent, so a vendor bill stays outside it.
 */
const FinanceTaxBodySchema = z.object({
  name: text.min(1),
  type_tax_use: z.enum(['sale', 'purchase']),
  amount_type: z.enum(['percent', 'fixed']).optional(),
  amount: money.min(0),
  price_include: z.boolean().optional(),
  tax_account_id: id,
}).strict()

const saleTaxHasNoPriceInclude = (
  body: { type_tax_use?: 'sale' | 'purchase', price_include?: boolean },
  context: z.core.$RefinementCtx,
) => {
  if (body.type_tax_use === 'sale' && body.price_include !== undefined) {
    context.addIssue({
      code: 'custom',
      path: ['price_include'],
      message: 'a sale tax follows the company price mode: price_include is not set per tax',
    })
  }
}

export const FinanceTaxCreateSchema = FinanceTaxBodySchema.superRefine(saleTaxHasNoPriceInclude)

/**
 * PATCH /finance/taxes/{id}. A tax used by journal items can only be renamed (422 `tax_in_use`).
 * The schema refuses `price_include` on a sale tax only when the body names `type_tax_use`; a body that leaves it out is
 * checked against the saved tax by the server, which owns the rest of the rule.
 */
export const FinanceTaxPatchSchema = FinanceTaxBodySchema.partial().refine(requirePatchField, PATCH_MESSAGE)
  .superRefine(saleTaxHasNoPriceInclude)

/** The lines of a payment term as the request sends them (`delay_type` defaults to days after the invoice date). */
export const FinancePaymentTermLineInputSchema = FinancePaymentTermLineSchema.partial({ delay_type: true, nb_days: true }).strict()

/** POST /finance/payment-terms (`finance.payment_terms.manage`): the percent lines add up to 100. */
export const FinancePaymentTermCreateSchema = z.object({
  name: text.min(1),
  note: text.optional(),
  lines: z.array(FinancePaymentTermLineInputSchema).min(1).max(12),
}).strict().refine(
  body => Math.abs(body.lines.filter(line => line.value === 'percent').reduce((sum, line) => sum + line.value_amount, 0) - 100) < 1e-6,
  'the percent lines must add up to 100',
)

/** PATCH /finance/payment-terms/{id}: a body with `lines` replaces them all. */
export const FinancePaymentTermPatchSchema = z.object({
  name: text.min(1).optional(),
  note: text.optional(),
  lines: FinancePaymentTermCreateSchema.shape.lines.optional(),
}).strict().refine(requirePatchField, PATCH_MESSAGE)

export type FinanceAccountCreate = z.infer<typeof FinanceAccountCreateSchema>
export type FinanceAccountPatch = z.infer<typeof FinanceAccountPatchSchema>
export type FinanceJournalCreate = z.infer<typeof FinanceJournalCreateSchema>
export type FinanceJournalPatch = z.infer<typeof FinanceJournalPatchSchema>
export type FinanceTaxCreate = z.infer<typeof FinanceTaxCreateSchema>
export type FinanceTaxPatch = z.infer<typeof FinanceTaxPatchSchema>
export type FinancePaymentTermCreate = z.infer<typeof FinancePaymentTermCreateSchema>
export type FinancePaymentTermPatch = z.infer<typeof FinancePaymentTermPatchSchema>
export type FinanceInvoicePost = z.infer<typeof FinanceInvoicePostSchema>

export * from './analytic'
export * from './approvals'
export * from './assets'
export * from './audit'
export * from './bell'
export * from './bank'
export * from './budgets'
export * from './cheques'
export * from './closing'
export * from './creditLimit'
export * from './currency'
export * from './fiscal-positions'
export * from './journal-entries'
export * from './recurring'
export * from './lookups'
export * from './partners'
export * from './payments'
export * from './reconcile-models'
export * from './report'
export * from './settings'
export * from './setup'
export * from './statements'
export * from './summary'
export * from './write'
export * from './zatca'
