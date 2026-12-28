import { z } from 'zod'
import { moneySchema, revisionIdSchema } from './schemas.js'

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
/**
 * The label of the tax line a policy charges, or null when the policy charges no tax. Liwan is not VAT-registered
 * (owner decision 2026-11-06), so the active policy is `none` and every Liwan invoice carries no label; a registered
 * future policy names its own rate here. The label is never forced onto an invoice.
 */
// Only the label an invoice can actually carry: an untaxed invoice has no label at all (the field is null),
// so a `none` entry here would be a second way to spell the same thing.
export const TAX_LABELS = { 'vat_exclusive': 'VAT 15% exclusive' } as const
export type TaxLabel = (typeof TAX_LABELS)[keyof typeof TAX_LABELS]
/** `null` for the policy that charges no tax, otherwise that policy's own label. */
export const taxLabelSchema = z.union([z.null(), z.literal(TAX_LABELS.vat_exclusive)])


export const invoiceKindSchema = z.enum(['initial', 'change', 'renewal', 'adjustment'])
export const invoiceStatusSchema = z.enum(['draft', 'issued', 'paid', 'void', 'credit_pending'])
export const invoiceLineSchema = z.strictObject({
  key: z.string(), kind: z.enum(['base', 'bundle', 'branch', 'users', 'storage', 'onboarding', 'ai_topup', 'discount', 'tax', 'adjustment']),
  timing: z.enum(['now', 'renewal']), description: z.string(), quantity: z.number().int().min(0),
  unit_amount: moneySchema, amount: moneySchema, period_start: isoDate, period_end: isoDate,
  source_revision_id: revisionIdSchema, free_quantity: z.number().int().min(0).optional(),
})
/**
 * Commercial invoice for the customer: Liwan's own billing document, never a tax document of the customer's business.
 * `tax_label` is null unless the invoice's pricing policy charges tax, and `official_tax_invoice` is always false:
 * no Liwan invoice is an official tax document (owner decision 2026-11-06). Issued invoices are immutable;
 * corrections use adjustments/credit notes.
 */
export const invoiceSchema = z.strictObject({
  id: z.string().min(1), number: z.string().nullable(), customer_id: z.string().min(1),
  subscription_id: z.string().min(1), order_id: z.string().nullable(),
  kind: invoiceKindSchema, status: invoiceStatusSchema, currency: z.string().regex(/^[A-Z]{3}$/),
  lines: z.array(invoiceLineSchema), subtotal: moneySchema, tax: moneySchema, total: moneySchema,
  period_start: isoDate, period_end: isoDate,
  issued_at: z.string().nullable(), due_at: z.string().nullable(), paid_at: z.string().nullable(),
  tax_label: taxLabelSchema, official_tax_invoice: z.literal(false),
}).refine(i => (i.status === 'draft') === (i.number === null) || i.status === 'void', { path: ['number'], message: 'Number only once issued' })
  // No label without a tax amount, and no tax amount without the label of the policy that charged it.
  .refine(i => (i.tax_label === null) === (i.tax.minor === 0), { path: ['tax_label'], message: 'A tax label exists exactly when the invoice taxes' })

/** The last page number a customer may ask its invoice list for: far beyond any real list, so a hand-typed one is still answered with the total. */
export const CUSTOMER_INVOICE_MAX_PAGE = 100_000
const queryCount = (max: number) => z.string().regex(/^[1-9]\d{0,9}$/).transform(Number).pipe(z.number().max(max))
/** The query of a customer's own invoice list, as it arrives in the address: whole decimal numbers only, and no other key. */
export const customerInvoiceListQuerySchema = z.strictObject({
  page: queryCount(CUSTOMER_INVOICE_MAX_PAGE).default(1),
  limit: queryCount(100).default(50),
})

/** Separate immutable correction document (issued invoices are never edited). */
export const adjustmentSchema = z.strictObject({
  id: z.string().min(1), invoice_id: z.string().min(1), customer_id: z.string().min(1),
  kind: z.enum(['credit_note', 'debit_note']), reason: z.string().min(3).max(1000),
  amount: moneySchema, status: z.enum(['pending', 'applied', 'refunded', 'void']),
  /** Who raised it: a vendor-requested full refund of a first payment, or the system (duplicate charge, late payment, failed fulfilment). */
  origin: z.enum(['vendor', 'system']),
  created_at: z.string(), created_by: z.string().min(1),
  /** Set together, only once the operator recorded the refund made outside the system. */
  refund_reference: z.string().nullable(), refunded_at: z.string().nullable(), refunded_by: z.string().nullable(),
}).refine(a => (a.status === 'refunded') === (a.refund_reference !== null && a.refunded_at !== null && a.refunded_by !== null)
  && (a.status === 'refunded' || (a.refund_reference === null && a.refunded_at === null && a.refunded_by === null)),
{ path: ['status'], message: 'Refund details exactly when refunded' })

/**
 * Who sells: the vendor's legal identity as the billing settings held it when the invoice was issued. Every field but a
 * legal name is optional (an empty string is "not set"). There is no tax field: the vendor is not VAT-registered.
 */
export const sellerIdentitySchema = z.strictObject({
  legal_name_ar: z.string(), legal_name_en: z.string(), commercial_registration: z.string(),
  address: z.string(), city: z.string(), country: z.string(), email: z.string(), phone: z.string(),
})

/** Why a credit note exists, as a customer may be told: the typed cause, never the operator's free-text reason. */
export const creditNoteCauseSchema = z.enum(['vendor_refund', 'duplicate_payment', 'provider_refund', 'payment_after_cancellation', 'automatic_refund', 'fulfillment_failure', 'transfer_rejected'])
/** A credit note on a customer's own invoice: no operator names, no free text, only a reference the customer can quote. */
export const customerCreditNoteSchema = z.strictObject({
  id: z.string().min(1), amount: moneySchema, cause: creditNoteCauseSchema,
  status: z.enum(['pending', 'applied', 'refunded']),
  created_at: z.string(), refunded_at: z.string().nullable(), refund_reference: z.string().nullable(),
})
/** What the customer's invoice page and printable document add to the invoice itself. */
export const customerInvoiceExtrasSchema = z.strictObject({
  /** The customer's legal name as the control plane holds it. */
  customer_name: z.string().min(1),
  seller: sellerIdentitySchema.nullable(),
  credit_notes: z.array(customerCreditNoteSchema),
})

/** Vendor-only: record that a pending credit note was refunded outside the system (no automatic refund exists). */
export const refundCreditNoteRequestSchema = z.strictObject({
  external_reference: z.string().trim().min(3).max(200),
  reason: z.string().trim().min(3).max(1000),
})

/**
 * An automatic refund the worker cannot finish, as the vendor console reads it: the row holds a mark that blocks the manual form
 * (`attempted`: a refund call was made and its outcome is not verified; `returned`: the provider returned the money and only the
 * record keeps failing). `check` reads the payment again, `release` lifts an `attempted` mark the provider proves unneeded, and `record`
 * records a `returned` refund on its note.
 */
export const stuckRefundActionSchema = z.enum(['check', 'release', 'record'])
/** The note that already holds the payment id as its refund reference, shown to the operator before the stuck note is recorded. */
export const refundConflictSchema = z.strictObject({
  adjustment_id: z.string().min(1), invoice_id: z.string().min(1), invoice_number: z.string().nullable(), amount: moneySchema,
  cause: creditNoteCauseSchema, status: z.enum(['pending', 'applied', 'refunded', 'void']),
  refunded_by: z.string().nullable(), refunded_at: z.string().nullable(),
  /** Whether the conflicting note is on the same invoice as the stuck note. */
  same_invoice: z.boolean(),
})
export const stuckRefundSchema = z.strictObject({
  /** When the refund row was queued. */
  since: z.string(), attempts: z.number().int().nonnegative(), next_attempt_at: z.string(),
  provider_payment_id: z.string().nullable(), conflict: refundConflictSchema.nullable(), actions: z.array(stuckRefundActionSchema),
  /** The time from which the `attempted` mark may be released (60 minutes after the worker's last refund call); null for a `returned` row. */
  release_from: z.string().nullable(),
})
/** What a fresh read of the payment at the provider shows: its status, how much it has refunded so far and its payment id. */
export const refundRecheckSchema = z.strictObject({ status: z.enum(['pending', 'succeeded', 'failed', 'refunded', 'canceled']), payment_id: z.string().nullable(), refunded: moneySchema.nullable() })
/** Vendor-only: lift the `attempted` mark of a stuck refund because the provider proves nothing was returned (or all was). */
export const releaseRefundHoldRequestSchema = z.strictObject({ reason: z.string().trim().min(3).max(1000) })
/** `record` writes the returned refund on the stuck note; `already_recorded` closes the stuck note as a duplicate of the note that already credits this money. */
export const returnedRefundResolutionSchema = z.enum(['record', 'already_recorded'])
export const recordReturnedRefundRequestSchema = z.strictObject({ reason: z.string().trim().min(3).max(1000), resolution: returnedRefundResolutionSchema })

/** What the subscription does after the vendor voids an unpaid renewal invoice: `end` drops it to the free base at once, `rebill` leaves it to the next renewal run, which issues a new invoice for the same period. */
export const voidRenewalOutcomeSchema = z.enum(['end', 'rebill'])
/** Vendor-only: void one unpaid renewal invoice. No credit note is made: no money was received. */
export const voidRenewalInvoiceRequestSchema = z.strictObject({
  reason: z.string().trim().min(3).max(1000),
  outcome: voidRenewalOutcomeSchema,
})
/** The most rows one invoice export holds: the console stops there and names the file partial, and the control plane refuses a larger count. */
export const INVOICE_EXPORT_MAX_ROWS = 5000
/** The console tells the control plane what it is about to download (the filters and how many rows), and the control plane writes the `invoices.exported` audit event. */
export const invoiceExportSchema = z.strictObject({
  customer_id: z.uuid().optional(),
  status: invoiceStatusSchema.optional(),
  row_count: z.number().int().min(0).max(INVOICE_EXPORT_MAX_ROWS),
})
/** Why a renewal invoice that could be voided cannot be voided now; the vendor invoice view carries it as `void_block` and the void route answers it as a 409. */
export const voidBlockSchema = z.enum(['payment_reconciliation_required', 'transfer_claimed', 'renewal_in_progress', 'lock_pending', 'tenant_retiring'])

/** A customer's "I made the transfer" for one issued invoice: the day it says it paid, an optional sender name or bank reference, and when it was first said. */
export const bankTransferClaimSchema = z.strictObject({
  value_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  sender_reference: z.string().nullable(),
  claimed_at: z.iso.datetime(),
})
/**
 * GET /v1/customer/invoices/{id}/bank-transfer: how to pay one invoice by transfer. `claim` is only what the customer said itself;
 * `transfer_under_review` says a receipt the sales team recorded waits for finance, without what they typed. `bank` is null only in
 * that case with no bank account configured: the answer is then still 200, so the customer learns about the review (otherwise it is 409
 * `bank_account_unavailable`).
 */
export const bankTransferInstructionsSchema = z.strictObject({
  invoice_id: z.string(), status: invoiceStatusSchema, reference: z.string(), amount_minor: z.number().int(), currency: z.string(), exponent: z.number().int(),
  bank: z.strictObject({ account_name: z.string(), account_number: z.string(), iban: z.string(), instructions_ar: z.string(), instructions_en: z.string() }).nullable(),
  claim: bankTransferClaimSchema.nullable(),
  transfer_under_review: z.boolean(),
})
export const bankTransferClaimRequestSchema = z.strictObject({
  value_date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  sender_reference: z.string().trim().max(200).optional(),
})

export const paymentProviderSchema = z.enum(['moyasar', 'simulator'])
export const paymentModeSchema = z.enum(['test', 'live', 'simulator'])
export const paymentAttemptStatusSchema = z.enum(['created', 'redirected', 'pending', 'succeeded', 'failed', 'canceled', 'unknown'])
/** What the provider reference identifies: a hosted invoice, a payment made through the embedded card form, a charge of a saved card, or the reference of a bank transfer the vendor recorded. */
export const paymentAttemptKindSchema = z.enum(['hosted_invoice', 'form', 'saved_card', 'bank_transfer'])
export const paymentAttemptSchema = z.strictObject({
  id: z.string().min(1), order_id: z.string().min(1), invoice_id: z.string().min(1),
  provider: paymentProviderSchema, mode: paymentModeSchema, kind: paymentAttemptKindSchema, provider_ref: z.string().nullable(),
  amount: moneySchema, status: paymentAttemptStatusSchema, redirect_url: z.string().nullable(),
  created_at: z.string(), updated_at: z.string(),
})
/** How an order is paid: the card form inside the product (what a customer uses), or the provider's hosted invoice page (a vendor-issued link). */
export const paymentMethodChoiceSchema = z.enum(['hosted_invoice', 'form'])
const CONSENT_TEXT_VERSION = z.string().min(1).max(64)
/**
 * A request to start paying an order. `save_card` asks to keep the card for automatic renewal and needs the form and the version of the
 * consent text the customer saw; the server records the moment itself and never takes it from the request.
 */
export const paymentAttemptRequestSchema = z.strictObject({
  method: paymentMethodChoiceSchema.default('form'),
  save_card: z.boolean().default(false),
  consent_text_version: CONSENT_TEXT_VERSION.optional(),
}).superRefine((request, ctx) => {
  if (request.save_card && request.method !== 'form') ctx.addIssue({ code: 'custom', path: ['save_card'], message: 'Only a card form payment can save the card' })
  if (request.save_card && !request.consent_text_version) ctx.addIssue({ code: 'custom', path: ['consent_text_version'], message: 'Saving the card needs the consent text version' })
  if (!request.save_card && request.consent_text_version) ctx.addIssue({ code: 'custom', path: ['consent_text_version'], message: 'A consent text version without saving the card' })
})
/** The key the local payment simulator serves. No provider accepts it, so the pay page shows a labelled stand-in for it and never loads the provider's form. */
export const SIMULATOR_PUBLISHABLE_KEY = 'pk_test_simulator'
/**
 * What the browser needs to show the card form: the intent it may fulfil with the publishable key (never the secret key), and the
 * amount it will be charged, which only the server decides. `expires_at` is when this form stops being usable.
 */
export const formPaymentSessionSchema = z.strictObject({
  attempt_id: z.string().min(1),
  intent: z.strictObject({ id: z.string().min(1), client_secret: z.string().min(1) }),
  publishable_key: z.string().min(1),
  amount: moneySchema,
  expires_at: z.string(),
})
/** Provider event ledger: (provider, provider_event_id) is unique; a verified signature alone never confirms payment. */
export const paymentEventRecordSchema = z.strictObject({
  id: z.string().min(1), provider: paymentProviderSchema, provider_event_id: z.string().min(1),
  attempt_id: z.string().nullable(), status: z.enum(['pending', 'succeeded', 'failed', 'refunded', 'canceled']),
  amount: moneySchema, verified: z.boolean(), confirmed: z.boolean(),
  outcome: z.enum(['accepted', 'rejected']), reason: z.string().nullable(), received_at: z.string(),
}).refine(e => e.outcome === 'accepted' ? e.reason === null || e.reason.length > 0 : Boolean(e.reason), { path: ['reason'], message: 'Rejected events need a reason' })

export type InvoiceKind = z.infer<typeof invoiceKindSchema>
export type InvoiceStatus = z.infer<typeof invoiceStatusSchema>
export type InvoiceLine = z.infer<typeof invoiceLineSchema>
export type Invoice = z.infer<typeof invoiceSchema>
export type CustomerInvoiceListQuery = z.infer<typeof customerInvoiceListQuerySchema>
export type BankTransferClaim = z.infer<typeof bankTransferClaimSchema>
export type BankTransferInstructions = z.infer<typeof bankTransferInstructionsSchema>
export type BankTransferClaimRequest = z.infer<typeof bankTransferClaimRequestSchema>
export type SellerIdentity = z.infer<typeof sellerIdentitySchema>
export type CreditNoteCause = z.infer<typeof creditNoteCauseSchema>
export type CustomerCreditNote = z.infer<typeof customerCreditNoteSchema>
/** One invoice as its own customer reads it. */
export type CustomerInvoice = Invoice & z.infer<typeof customerInvoiceExtrasSchema>
export type Adjustment = z.infer<typeof adjustmentSchema>
export type VoidRenewalOutcome = z.infer<typeof voidRenewalOutcomeSchema>
export type VoidRenewalInvoiceRequest = z.infer<typeof voidRenewalInvoiceRequestSchema>
export type InvoiceExport = z.infer<typeof invoiceExportSchema>
export type VoidBlock = z.infer<typeof voidBlockSchema>
export type RefundCreditNoteRequest = z.infer<typeof refundCreditNoteRequestSchema>
export type StuckRefundAction = z.infer<typeof stuckRefundActionSchema>
export type RefundConflict = z.infer<typeof refundConflictSchema>
export type StuckRefund = z.infer<typeof stuckRefundSchema>
export type RefundRecheck = z.infer<typeof refundRecheckSchema>
export type ReleaseRefundHoldRequest = z.infer<typeof releaseRefundHoldRequestSchema>
export type ReturnedRefundResolution = z.infer<typeof returnedRefundResolutionSchema>
export type RecordReturnedRefundRequest = z.infer<typeof recordReturnedRefundRequestSchema>
export type PaymentAttempt = z.infer<typeof paymentAttemptSchema>
export type PaymentMethodChoice = z.infer<typeof paymentMethodChoiceSchema>
export type PaymentAttemptRequest = z.infer<typeof paymentAttemptRequestSchema>
export type FormPaymentSession = z.infer<typeof formPaymentSessionSchema>
export type PaymentAttemptKind = z.infer<typeof paymentAttemptKindSchema>
export type PaymentAttemptStatus = z.infer<typeof paymentAttemptStatusSchema>
export type PaymentEventRecord = z.infer<typeof paymentEventRecordSchema>
