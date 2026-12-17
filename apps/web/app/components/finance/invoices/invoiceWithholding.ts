import type { FinanceInvoiceWithholdingOption, FinanceInvoiceWithholdingPreview, FinanceWithholdingCategory, FinanceWithholdingKind } from '@liwan/contracts'
import { lineTaxIds, type InvoiceLineDraft } from './invoiceLines'

/** The two ways a withholding tax is borne: deducted from the vendor's payment, or by the company on top of it. */
export const WITHHOLDING_KINDS: readonly FinanceWithholdingKind[] = ['D', 'G']

/** The categories the company can offer, each once, in the server's order. */
export function withholdingCategories(options: readonly FinanceInvoiceWithholdingOption[]): FinanceWithholdingCategory[] {
  return [...new Set(options.map(option => option.category))]
}

export function withholdingOption(options: readonly FinanceInvoiceWithholdingOption[], category: FinanceWithholdingCategory, kind: FinanceWithholdingKind): FinanceInvoiceWithholdingOption | null {
  return options.find(option => option.category === category && option.kind === kind) ?? null
}

/** The offered withholding tax a line already carries; null for a line without one. */
export function selectedWithholding(options: readonly FinanceInvoiceWithholdingOption[], taxIds: readonly number[] | null): FinanceInvoiceWithholdingOption | null {
  return taxIds ? options.find(option => taxIds.includes(option.tax.id)) ?? null : null
}

/** The line's tax ids with its withholding tax replaced by `chosen` (removed when null); ids only, the server owns the amounts. */
export function withWithholdingTax(options: readonly FinanceInvoiceWithholdingOption[], taxIds: readonly number[], chosen: FinanceInvoiceWithholdingOption | null): number[] {
  const offered = new Set(options.map(option => option.tax.id))
  const kept = taxIds.filter(id => !offered.has(id))
  return chosen ? [...kept, chosen.tax.id] : kept
}

export type WithholdingLineState = 'covered' | 'missing' | 'open'

/** Which lines carry the prompt: service lines (by the nature the user set), lines the server marked missing and lines that already carry a tax. */
export function withholdingLineState(
  prompt: FinanceInvoiceWithholdingPreview,
  index: number,
  nature: string | null,
  taxIds: readonly number[] | null,
): WithholdingLineState | null {
  if (!prompt.applicable) return null
  if (selectedWithholding(prompt.options, taxIds)) return 'covered'
  if (prompt.missing_line_indexes.includes(index)) return 'missing'
  return nature === 'service' ? 'open' : null
}

/**
 * The "No tax" switch of a line is about VAT only. Setting it keeps the withholding tax the line carries (it still reads and
 * sends it); clearing it hands the taxes back to the server, which resolves the VAT again.
 */
export function setLineNoTax(line: InvoiceLineDraft, noTax: boolean, options: readonly FinanceInvoiceWithholdingOption[]): void {
  const offered = new Set(options.map(option => option.tax.id))
  line.taxIds = noTax ? (line.taxIds ?? []).filter(id => offered.has(id)) : null
  line.noTax = noTax
}

/**
 * Writes the chosen withholding tax (or none) into the line's tax ids and returns whether it did. A line whose taxes the
 * server has not resolved (`resolved` null) cannot be written blind: the choice waits for the answer. A line left with no
 * tax at all reads and sends as "no tax".
 */
export function applyLineWithholding(
  line: InvoiceLineDraft,
  options: readonly FinanceInvoiceWithholdingOption[],
  chosen: FinanceInvoiceWithholdingOption | null,
  resolved: readonly number[] | null,
): boolean {
  const current = lineTaxIds(line) ?? resolved
  if (!current) return false
  line.taxIds = withWithholdingTax(options, current, chosen)
  if (!line.taxIds.length) line.noTax = true
  return true
}
