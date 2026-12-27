import type {
  FinanceAnalyticDistributionInput,
  FinanceInvoiceCreate,
  FinanceInvoiceDetail,
  FinanceInvoiceLine,
  FinanceInvoiceLineInput,
  FinanceInvoicePatch,
  FinanceInvoiceTaxPreviewLineInput,
  FinanceInvoiceTaxPreviewRequest,
  FinancePurchaseNature,
  FinanceWithholdingKind,
} from '@liwan/contracts'
import type { FinanceMoveType } from './invoiceKinds'
import { lineAmount, parseDecimal } from '../../shared/form/lineEditor'

export const PURCHASE_NATURES: readonly FinancePurchaseNature[] = ['goods', 'service', 'customs_vat']

/** Only a vendor bill or vendor refund line carries an explicit purchase supply nature. */
export function offersPurchaseNature(moveType: FinanceMoveType): boolean {
  return moveType === 'in_invoice' || moveType === 'in_refund'
}

/** Only a vendor bill line can capitalise into an asset, and only for a caller who manages fixed assets while the assets section is on. */
export function offersAssetProfile(moveType: FinanceMoveType, canManageAssets: boolean, assetsSectionOn: boolean): boolean {
  return moveType === 'in_invoice' && canManageAssets && assetsSectionOn
}

/** Only a customer invoice or credit note line may name a product: a service product is a thing the company sells. */
export function offersProduct(moveType: FinanceMoveType): boolean {
  return moveType === 'out_invoice' || moveType === 'out_refund'
}

/** What the server says a tax of a line is: a withholding tax (`D` deducted, `G` company-borne) or plain VAT. */
export type TaxKind = FinanceWithholdingKind | 'vat'
/** The kind of a tax id, or undefined while it is not known: an unknown tax is never dropped by the editor. */
export type TaxKindOf = (id: number) => TaxKind | undefined
/** Why a withholding tax the user had chosen left a line; the line says so until it is chosen again. */
export type LineNotice = 'vendor' | 'nature' | 'product' | 'defaults'

/** The kind the server states for a tax of a line (`withholding` is null for any tax that is not a withholding tax). */
export function taxKindOfTax(tax: { withholding: FinanceWithholdingKind | null }): TaxKind {
  return tax.withholding ?? 'vat'
}

/** One line of the editor as typed: numbers stay strings until they are validated. */
export interface InvoiceLineDraft {
  key: number
  name: string
  quantity: string
  priceUnit: string
  discount: string
  /** The product of the products service the line names, with its name for display (it may be archived since); null for none. */
  productId: number | null
  productName: string
  /** The taxes the line already has when it was loaded; null for a new line (the account's default taxes apply). */
  taxIds: number[] | null
  accountId: number | null
  /** Exact stored percentages; absent on a new line so Odoo may apply its defaults. */
  analyticDistribution?: FinanceAnalyticDistributionInput
  /** The asset profile a vendor-bill line capitalises into; kept as loaded so an edit never drops it. */
  assetProfileId: number | null
  /** Explicit supply nature on vendor bills/refunds (`goods`, `service`, `customs_vat`); null when unset or domestic default. */
  purchaseNature: FinancePurchaseNature | null
  noTax: boolean
  /** The kinds of the taxes the line was loaded with, so the editor never has to guess which of them is withholding. */
  taxKinds: Record<number, TaxKind>
  /** The line's taxes as they were when "No tax" went on, restored when it goes off. */
  taxMemory?: { taxIds: number[] | null }
  /** Withholding taxes to put back next to the VAT the server resolves for the line (it is not known yet). */
  pendingWithholding?: number[]
  /** A withholding tax the user chose was removed from the line for this reason. */
  notice?: LineNotice
}

export interface InvoiceFormDraft {
  /** The currency code of the document being edited; null for a new one, which is in the company currency. */
  currency: string | null
  partnerId: number | null
  invoiceDate: string | null
  invoiceDateDue: string | null
  paymentTermId: number | null
  ref: string
  lines: InvoiceLineDraft[]
}

export type InvoiceLineField = 'name' | 'quantity' | 'priceUnit' | 'discount'
export type InvoiceFormErrors = { partner: boolean; dueBeforeDate: boolean; lines: Array<Partial<Record<InvoiceLineField, true>>> }

let nextKey = 1
export function newLine(): InvoiceLineDraft {
  return { key: nextKey++, name: '', quantity: '1', priceUnit: '', discount: '0', productId: null, productName: '', taxIds: null, accountId: null, assetProfileId: null, purchaseNature: null, noTax: false, taxKinds: {} }
}

export function emptyInvoiceDraft(): InvoiceFormDraft {
  return { currency: null, partnerId: null, invoiceDate: null, invoiceDateDue: null, paymentTermId: null, ref: '', lines: [newLine()] }
}

function lineFromRecord(line: FinanceInvoiceLine): InvoiceLineDraft {
  const kinds = line.taxes.map(tax => [tax.id, taxKindOfTax(tax)] as const)
  return {
    key: nextKey++,
    name: line.name,
    quantity: String(line.quantity),
    priceUnit: String(line.price_unit),
    discount: String(line.discount),
    productId: line.product?.id ?? null,
    productName: line.product?.name ?? '',
    taxIds: line.taxes.map(tax => tax.id),
    accountId: line.account?.id ?? null,
    analyticDistribution: Object.fromEntries(line.analytic_distribution.map(share => [String(share.account.id), share.percent])),
    assetProfileId: line.asset_profile?.id ?? null,
    purchaseNature: line.purchase_nature,
    // "No tax" is about VAT: a line whose only taxes are withholding reopens as a no-VAT line that still carries them.
    noTax: line.taxes.every(tax => tax.withholding !== null),
    taxKinds: Object.fromEntries(kinds),
  }
}

/** The editor state of a draft document: the lines keep their taxes and account when saved back. */
export function invoiceDraftFromRecord(invoice: FinanceInvoiceDetail): InvoiceFormDraft {
  return {
    currency: invoice.currency,
    partnerId: invoice.partner?.id ?? null,
    invoiceDate: invoice.invoice_date,
    invoiceDateDue: invoice.invoice_date_due,
    paymentTermId: invoice.payment_term?.id ?? null,
    ref: invoice.ref,
    lines: invoice.lines.length ? invoice.lines.map(lineFromRecord) : [newLine()],
  }
}

function lineProblems(line: InvoiceLineDraft): Partial<Record<InvoiceLineField, true>> {
  const quantity = parseDecimal(line.quantity)
  const price = parseDecimal(line.priceUnit)
  const discount = parseDecimal(line.discount)
  return {
    ...(line.name.trim() ? {} : { name: true as const }),
    ...(Number.isFinite(quantity) && quantity >= 0 ? {} : { quantity: true as const }),
    // A product line may leave the price blank: the server defaults it from the product.
    ...(Number.isFinite(price) || (line.productId && line.priceUnit.trim() === '') ? {} : { priceUnit: true as const }),
    ...(Number.isFinite(discount) && discount >= 0 && discount <= 100 ? {} : { discount: true as const }),
  }
}

export function validateInvoiceDraft(draft: InvoiceFormDraft): InvoiceFormErrors {
  return {
    partner: !draft.partnerId,
    // With a payment term the server derives the due date, so a stale typed one is neither sent nor validated.
    dueBeforeDate: !draft.paymentTermId && !!draft.invoiceDate && !!draft.invoiceDateDue && draft.invoiceDateDue < draft.invoiceDate,
    lines: draft.lines.map(lineProblems),
  }
}

export function hasInvoiceErrors(errors: InvoiceFormErrors): boolean {
  return errors.partner || errors.dueBeforeDate || errors.lines.some(line => Object.keys(line).length > 0)
}

/** True while a line still waits for the server's VAT to put a withholding tax back beside it: the bill cannot be saved as it is. */
export function hasPendingTaxes(draft: Pick<InvoiceFormDraft, 'lines'>): boolean {
  return draft.lines.some(line => (line.pendingWithholding?.length ?? 0) > 0)
}

/** The ids of a line's taxes that are known to be withholding taxes. */
export function withholdingTaxIds(line: Pick<InvoiceLineDraft, 'taxIds'>, kindOf: TaxKindOf): number[] {
  return (line.taxIds ?? []).filter((id) => { const kind = kindOf(id); return kind === 'D' || kind === 'G' })
}

/**
 * Hands a line's taxes back to the server's resolver and forgets what was remembered for "No tax". A withholding tax the
 * user had chosen goes with them, so the line says why (`notice`) instead of losing it silently.
 */
export function handTaxesToServer(line: InvoiceLineDraft, reason: LineNotice, kindOf: TaxKindOf): void {
  const hadWithholding = withholdingTaxIds(line, kindOf).length > 0 || (line.pendingWithholding?.length ?? 0) > 0
  line.taxIds = null
  delete line.taxMemory
  delete line.pendingWithholding
  if (hadWithholding) line.notice = reason
}

/**
 * Picking a product fills the label and the unit price as typed on it, and hands the taxes back to the server (the
 * product's own); the line stays editable. The pick's price is in the company currency: on a document in another
 * currency it is not copied, the price is left blank and the server defaults it (converted at the invoice's rate) when
 * the draft is saved. Dropping the product keeps the label and the price and hands the taxes back to the server, so
 * the line takes the plain-line default (the account's taxes), which the hint says.
 */
export function applyLineProduct(
  line: InvoiceLineDraft,
  product: { id: number; name: string; unit_price: number; currency: { name: string } } | null,
  invoiceCurrency: string | null,
  kindOf: TaxKindOf,
): void {
  line.productId = product?.id ?? null
  line.productName = product?.name ?? ''
  handTaxesToServer(line, 'product', kindOf)
  line.noTax = false
  if (!product) return
  line.name = product.name
  line.priceUnit = invoiceCurrency && invoiceCurrency !== product.currency.name ? '' : String(product.unit_price)
}

/**
 * Changing purchase nature hands tax resolution back to the server so stale domestic or prior-nature tax IDs
 * never conflict with the required Saudi import VAT treatment.
 */
export function applyLinePurchaseNature(line: InvoiceLineDraft, nature: FinancePurchaseNature | null, kindOf: TaxKindOf): void {
  line.purchaseNature = nature
  handTaxesToServer(line, 'nature', kindOf)
  if (nature !== null) line.noTax = false
}

/**
 * Changing the partner may change the effective fiscal position or domestic vs cross-border treatment, so
 * previously loaded line tax IDs are handed back to the server resolver while explicit "no tax" flags stay intact
 * (a withholding tax chosen for the old vendor is dropped on every line, as it was offered by that vendor's prompt, and the
 * line says so).
 */
export function resetLineTaxesOnPartnerChange(lines: InvoiceLineDraft[], kindOf: TaxKindOf): void {
  for (const line of lines) {
    handTaxesToServer(line, 'vendor', kindOf)
    if (line.noTax) line.taxIds = []
  }
}

/**
 * The tax ids a line sends: null leaves the product's or the account's default to the server; an empty list is "no tax".
 * "No tax" is about VAT only, so on such a line `taxIds` holds the withholding tax alone (empty when it has none).
 */
export function lineTaxIds(line: Pick<InvoiceLineDraft, 'noTax' | 'taxIds'>): number[] | null {
  return line.noTax ? line.taxIds ?? [] : line.taxIds
}

/** The body of one line: an explicit empty tax list means "no tax", an absent one means the product's or the account's default. */
export function buildLinePayload(line: InvoiceLineDraft): FinanceInvoiceLineInput {
  const taxIds = lineTaxIds(line)
  return {
    name: line.name.trim(),
    quantity: parseDecimal(line.quantity),
    ...(line.productId && line.priceUnit.trim() === '' ? {} : { price_unit: parseDecimal(line.priceUnit) }),
    discount: parseDecimal(line.discount),
    ...(line.productId ? { product_id: line.productId } : {}),
    ...(taxIds ? { tax_ids: taxIds } : {}),
    ...(line.accountId ? { account_id: line.accountId } : {}),
    ...(line.analyticDistribution !== undefined ? { analytic_distribution: { ...line.analyticDistribution } } : {}),
    ...(line.assetProfileId ? { asset_profile_id: line.assetProfileId } : {}),
    ...(line.purchaseNature ? { purchase_nature: line.purchaseNature } : {}),
  }
}

/**
 * Builds a strict request for `POST /api/v1/finance/invoices/tax-preview` once a partner and parseable line
 * figures are present; returns null while the form lacks the minimum inputs required by the preview contract.
 */
export function buildTaxPreviewRequest(
  moveType: FinanceMoveType,
  draft: InvoiceFormDraft,
  recordId?: number,
): FinanceInvoiceTaxPreviewRequest | null {
  if (!draft.partnerId || !draft.lines.length) return null
  const previewLines: FinanceInvoiceTaxPreviewLineInput[] = []
  for (const line of draft.lines) {
    const quantity = parseDecimal(line.quantity)
    const discount = parseDecimal(line.discount)
    const priceBlank = line.priceUnit.trim() === ''
    const price = parseDecimal(line.priceUnit)
    if (!Number.isFinite(quantity) || quantity < 0) return null
    if (!Number.isFinite(discount) || discount < 0 || discount > 100) return null
    if (!line.productId && (!Number.isFinite(price) || priceBlank)) return null
    if (line.productId && !priceBlank && !Number.isFinite(price)) return null
    const taxIds = lineTaxIds(line)
    previewLines.push({
      ...(line.name.trim() ? { name: line.name.trim() } : {}),
      quantity,
      ...(line.productId && priceBlank ? {} : { price_unit: price }),
      discount,
      ...(line.productId ? { product_id: line.productId } : {}),
      ...(taxIds ? { tax_ids: taxIds } : {}),
      ...(line.accountId ? { account_id: line.accountId } : {}),
      ...(offersPurchaseNature(moveType) && line.purchaseNature ? { purchase_nature: line.purchaseNature } : {}),
    })
  }
  return {
    ...(recordId ? { invoice_id: recordId } : {}),
    move_type: moveType,
    partner_id: draft.partnerId,
    ...(draft.invoiceDate ? { invoice_date: draft.invoiceDate } : {}),
    ...(draft.currency ? { currency: draft.currency } : {}),
    lines: previewLines,
  }
}

function headerPayload(draft: InvoiceFormDraft) {
  return {
    partner_id: draft.partnerId!,
    invoice_date: draft.invoiceDate,
    // With a payment term the server derives the due date from the invoice date; a typed date is sent only without one.
    ...(draft.paymentTermId ? {} : { invoice_date_due: draft.invoiceDateDue }),
    payment_term_id: draft.paymentTermId,
    ref: draft.ref.trim(),
    lines: draft.lines.map(buildLinePayload),
  }
}

export function buildInvoiceCreate(moveType: FinanceMoveType, draft: InvoiceFormDraft): FinanceInvoiceCreate {
  return { move_type: moveType, ...headerPayload(draft) }
}

/** A patch always carries the whole editor: the lines in it replace the draft's lines. */
export function buildInvoicePatch(draft: InvoiceFormDraft): FinanceInvoicePatch {
  return headerPayload(draft)
}

export interface InvoiceTaxEstimateInput {
  id: number
  amount: number
  amount_type: 'percent' | 'fixed' | 'division'
  price_include: boolean
  active: boolean
  type_tax_use: 'sale' | 'purchase'
}

export interface InvoiceTotalsEstimate {
  untaxed: number
  tax: number
  total: number
  /** Single effective percentage rate when uniform across taxed lines, else null. */
  rate: number | null
}

/**
 * Live VAT preview for the invoice editor. Respects `noTax`, explicit per-line `taxIds` (loaded drafts),
 * and `price_include` (tax-inclusive vs tax-exclusive). Returns `null` when any line references an unknown,
 * fixed, or mixed-mode tax (or needs a default tax when none is loaded) so the form never displays a wrong figure.
 */
export function estimateInvoiceTotals(
  lines: readonly (Pick<InvoiceLineDraft, 'quantity' | 'priceUnit' | 'discount' | 'noTax' | 'taxIds'> & { purchaseNature?: FinancePurchaseNature | null })[],
  taxes: readonly InvoiceTaxEstimateInput[],
  taxUse: 'sale' | 'purchase',
): InvoiceTotalsEstimate | null {
  if (lines.some(line => line.purchaseNature)) return null
  const taxById = new Map(taxes.map(tax => [tax.id, tax]))
  const defaultTax = taxes.find(tax => tax.active && tax.type_tax_use === taxUse && tax.amount_type === 'percent' && tax.amount > 0) ?? null

  let untaxed = 0
  let tax = 0
  let total = 0
  const appliedRates = new Set<number>()

  for (const line of lines) {
    const raw = lineAmount(line)
    if (line.noTax) {
      untaxed += raw
      total += raw
      continue
    }

    let resolved: InvoiceTaxEstimateInput[]
    if (line.taxIds !== null) {
      if (line.taxIds.length === 0) {
        untaxed += raw
        total += raw
        continue
      }
      resolved = []
      for (const id of line.taxIds) {
        const match = taxById.get(id)
        if (!match || match.amount_type !== 'percent') return null
        resolved.push(match)
      }
    } else {
      if (!defaultTax) return null
      resolved = [defaultTax]
    }

    const inclusive = resolved[0]!.price_include
    if (resolved.some(item => item.price_include !== inclusive)) return null
    const rate = resolved.reduce((sum, item) => sum + item.amount, 0)
    if (rate === 0) {
      untaxed += raw
      total += raw
      continue
    }

    appliedRates.add(rate)
    if (inclusive) {
      const lineUntaxed = raw / (1 + rate / 100)
      untaxed += lineUntaxed
      tax += raw - lineUntaxed
      total += raw
    } else {
      const lineTax = raw * (rate / 100)
      untaxed += raw
      tax += lineTax
      total += raw + lineTax
    }
  }

  return { untaxed, tax, total, rate: appliedRates.size === 1 ? [...appliedRates][0]! : null }
}

export function invoiceDraftDirty(draft: InvoiceFormDraft, initial: InvoiceFormDraft): boolean {
  const flat = (value: InvoiceFormDraft) => JSON.stringify({ ...value, lines: value.lines.map(({ key: _key, ...line }) => line) })
  return flat(draft) !== flat(initial)
}
