import type { FinanceInvoiceWithholdingOption, FinanceInvoiceWithholdingPreview, FinanceWithholdingCategory, FinanceWithholdingKind } from '@liwan/contracts'
import { lineTaxIds, withholdingTaxIds, type InvoiceLineDraft, type TaxKindOf } from './invoiceLines'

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
 * The "No tax" switch of a line is about VAT only, and it can be switched back.
 * - On: the line's taxes are remembered and every tax that is not known to be VAT stays (a withholding tax is kept, and so is
 *   a tax whose kind is not known yet, because dropping it would be a guess). A withholding tax the line was still waiting
 *   to keep (`pendingWithholding`) becomes one of its taxes at once, so switching on again before the answer loses nothing.
 * - Off: the remembered taxes come back with the withholding tax the line carries now. With nothing remembered the server
 *   resolves the VAT again and the withholding tax is put back beside it when that answer arrives (`pendingWithholding`).
 */
export function setLineNoTax(line: InvoiceLineDraft, noTax: boolean, kindOf: TaxKindOf): void {
  if (noTax === line.noTax) return
  if (noTax) {
    line.taxMemory = { taxIds: line.taxIds === null ? null : [...line.taxIds] }
    line.taxIds = [...(line.taxIds ?? []).filter(id => kindOf(id) !== 'vat'), ...(line.pendingWithholding ?? [])]
    delete line.pendingWithholding
    line.noTax = true
    return
  }
  const kept = withholdingTaxIds(line, kindOf)
  const unknown = (line.taxIds ?? []).filter(id => kindOf(id) === undefined)
  const remembered = line.taxMemory?.taxIds ?? null
  delete line.taxMemory
  line.noTax = false
  if (remembered === null) {
    line.taxIds = null
    if (kept.length || unknown.length) line.pendingWithholding = [...kept, ...unknown]
    return
  }
  const now = new Set([...kept, ...unknown])
  line.taxIds = [...remembered.filter(id => !now.has(id) && !isWithholding(kindOf(id))), ...now]
}

const isWithholding = (kind: ReturnType<TaxKindOf>) => kind === 'D' || kind === 'G'

/**
 * Puts back, beside the VAT the server just resolved for a line, the withholding tax it was waiting to keep. The answer is
 * for the request the line sent without tax ids, so its taxes are exactly the server's default.
 */
export function mergeResolvedVat(line: InvoiceLineDraft, resolved: readonly { id: number }[], kindOf: TaxKindOf): boolean {
  if (!line.pendingWithholding?.length || line.taxIds !== null || line.noTax) return false
  line.taxIds = [...resolved.map(tax => tax.id).filter(id => !isWithholding(kindOf(id))), ...line.pendingWithholding]
  delete line.pendingWithholding
  return true
}

/**
 * Writes the chosen withholding tax (or none) into the line's tax ids and returns whether it did. A line whose taxes the
 * server has not resolved for this request (`resolved` null) cannot be written blind: the choice waits for the answer. A line
 * left with no tax at all reads and sends as "no tax". Choosing settles any withholding the line was waiting to keep and
 * clears the notice that one was removed.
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
  delete line.pendingWithholding
  delete line.notice
  if (!line.taxIds.length) line.noTax = true
  return true
}
