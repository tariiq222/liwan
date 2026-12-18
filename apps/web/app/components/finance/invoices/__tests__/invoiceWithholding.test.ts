import type { FinanceInvoiceWithholdingOption, FinanceInvoiceWithholdingPreview } from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { buildLinePayload, handTaxesToServer, hasPendingTaxes, lineTaxIds, newLine } from '../invoiceLines'
import { applyLineWithholding, mergeResolvedVat, selectedWithholding, setLineNoTax, withholdingCategories, withholdingLineState, withholdingOption, withWithholdingTax } from '../invoiceWithholding'

const option = (id: number, kind: 'D' | 'G', category: FinanceInvoiceWithholdingOption['category'], active = true): FinanceInvoiceWithholdingOption =>
  ({ tax: { id, name: `WHT ${id}` }, kind, category, rate: 5, active })
const OPTIONS = [option(11, 'D', 'rental', false), option(12, 'G', 'rental'), option(21, 'D', 'royalties'), option(22, 'G', 'royalties')]
const prompt = (over: Partial<FinanceInvoiceWithholdingPreview> = {}): FinanceInvoiceWithholdingPreview => ({ mode: 'enforce', applicable: true, options: OPTIONS, missing_line_indexes: [], ...over })

describe('invoice withholding helpers', () => {
  it('lists each offered category once, in the server order, and finds an option by category and kind', () => {
    expect(withholdingCategories(OPTIONS)).toEqual(['rental', 'royalties'])
    expect(withholdingOption(OPTIONS, 'rental', 'D')?.tax.id).toBe(11)
    expect(withholdingOption(OPTIONS, 'rental', 'G')?.tax.id).toBe(12)
    expect(withholdingOption(OPTIONS.slice(1), 'rental', 'D')).toBeNull()
  })

  it('reads the offered tax a line carries from its tax ids', () => {
    expect(selectedWithholding(OPTIONS, [7, 21])?.tax.id).toBe(21)
    expect(selectedWithholding(OPTIONS, [7])).toBeNull()
    expect(selectedWithholding(OPTIONS, null)).toBeNull()
  })

  it('replaces the withholding tax among the line tax ids and keeps the others, ids only', () => {
    expect(withWithholdingTax(OPTIONS, [7, 21], OPTIONS[1]!)).toEqual([7, 12])
    expect(withWithholdingTax(OPTIONS, [7, 21], null)).toEqual([7])
    expect(withWithholdingTax(OPTIONS, [7], OPTIONS[2]!)).toEqual([7, 21])
  })

  it('marks service lines, the lines the server marked missing and covered lines, and nothing when no prompt applies', () => {
    expect(withholdingLineState(prompt({ applicable: false }), 0, 'service', null)).toBeNull()
    expect(withholdingLineState(prompt(), 0, 'service', [21])).toBe('covered')
    expect(withholdingLineState(prompt({ missing_line_indexes: [1] }), 1, null, [7])).toBe('missing')
    expect(withholdingLineState(prompt(), 2, 'service', [7])).toBe('open')
    expect(withholdingLineState(prompt(), 3, 'goods', [7])).toBeNull()
  })
})

// What the server said about each tax: 7 and 8 are VAT, 11 to 22 are the offered withholding taxes.
const KINDS: Record<number, 'D' | 'G' | 'vat'> = { 7: 'vat', 8: 'vat', 11: 'D', 12: 'G', 21: 'D', 22: 'G' }
const kindOf = (id: number) => KINDS[id]
const nothingKnown = () => undefined

describe('withholding and the "No tax" switch', () => {
  it('keeps the withholding tax when VAT goes off, so the line still reads and sends it, even with no options known', () => {
    const line = { ...newLine(), taxIds: [7, 21], noTax: false }
    setLineNoTax(line, true, kindOf)
    expect(line).toMatchObject({ noTax: true, taxIds: [21], taxMemory: { taxIds: [7, 21] } })
    expect(selectedWithholding(OPTIONS, lineTaxIds(line))?.tax.id).toBe(21)
    expect(buildLinePayload({ ...line, name: 'x', priceUnit: '1' }).tax_ids).toEqual([21])
  })

  it('restores the remembered taxes when VAT comes back, with the withholding the line carries by then', () => {
    const line = { ...newLine(), taxIds: [7, 21], noTax: false }
    setLineNoTax(line, true, kindOf)
    applyLineWithholding(line, OPTIONS, OPTIONS[3]!, null)
    expect(line.taxIds).toEqual([22])
    setLineNoTax(line, false, kindOf)
    expect(line).toMatchObject({ noTax: false, taxIds: [7, 22] })
    expect(line.taxMemory).toBeUndefined()
  })

  it('survives an accidental on and off on a zero-rated sale line or a line with the default taxes', () => {
    const zero = { ...newLine(), taxIds: [8], noTax: false }
    setLineNoTax(zero, true, kindOf)
    expect(zero.taxIds).toEqual([])
    setLineNoTax(zero, false, kindOf)
    expect(zero).toMatchObject({ noTax: false, taxIds: [8] })
    const fresh = newLine()
    setLineNoTax(fresh, true, nothingKnown)
    setLineNoTax(fresh, false, nothingKnown)
    expect(fresh).toMatchObject({ noTax: false, taxIds: null })
    expect(fresh.pendingWithholding).toBeUndefined()
  })

  it('with nothing to restore lets the server resolve VAT and puts the chosen withholding back beside it', () => {
    const line = { ...newLine(), taxIds: [21], noTax: true }
    setLineNoTax(line, false, kindOf)
    expect(line).toMatchObject({ noTax: false, taxIds: null, pendingWithholding: [21] })
    // The server's default for the line arrives: its VAT and the withholding the line kept.
    expect(mergeResolvedVat(line, [{ id: 7 }, { id: 11 }], kindOf)).toBe(true)
    expect(line.taxIds).toEqual([7, 21])
    expect(line.pendingWithholding).toBeUndefined()
    expect(mergeResolvedVat(line, [{ id: 7 }], kindOf)).toBe(false)
  })

  it('moves a withholding tax that is still waiting into the line when "No tax" goes on again, so nothing is lost before the answer', () => {
    const line = { ...newLine(), taxIds: [21], noTax: true }
    setLineNoTax(line, false, kindOf)
    expect(line).toMatchObject({ taxIds: null, pendingWithholding: [21] })
    expect(hasPendingTaxes({ lines: [line] })).toBe(true)
    setLineNoTax(line, true, kindOf)
    expect(line).toMatchObject({ noTax: true, taxIds: [21] })
    expect(line.pendingWithholding).toBeUndefined()
    expect(hasPendingTaxes({ lines: [line] })).toBe(false)
    expect(buildLinePayload({ ...line, name: 'x', priceUnit: '1' }).tax_ids).toEqual([21])
    // And off again still keeps it waiting for the server's VAT.
    setLineNoTax(line, false, kindOf)
    expect(line).toMatchObject({ taxIds: null, pendingWithholding: [21] })
  })

  it('has nothing pending for a line without a waiting withholding', () => {
    expect(hasPendingTaxes({ lines: [newLine(), { ...newLine(), pendingWithholding: [] }] })).toBe(false)
  })

  it('never drops a tax whose kind is not known yet', () => {
    const line = { ...newLine(), taxIds: [7, 21], noTax: false }
    setLineNoTax(line, true, nothingKnown)
    expect(line.taxIds).toEqual([7, 21])
    setLineNoTax(line, false, nothingKnown)
    expect(line.taxIds).toEqual([7, 21])
  })

  it('is a no-op when the switch is already in that position', () => {
    const line = { ...newLine(), taxIds: [7], noTax: false }
    setLineNoTax(line, false, kindOf)
    expect(line).toMatchObject({ taxIds: [7], noTax: false })
    expect(line.taxMemory).toBeUndefined()
  })

  it('picks a withholding on a "no tax" line without turning VAT back on, and choosing none returns to plain "no tax"', () => {
    const line = { ...newLine(), taxIds: [], noTax: true }
    expect(applyLineWithholding(line, OPTIONS, OPTIONS[3]!, null)).toBe(true)
    expect(line).toMatchObject({ noTax: true, taxIds: [22] })
    expect(applyLineWithholding(line, OPTIONS, null, null)).toBe(true)
    expect(line).toMatchObject({ noTax: true, taxIds: [] })
  })

  it('restores "no tax" when clearing the withholding leaves the line with no tax at all', () => {
    const line = { ...newLine(), taxIds: [21], noTax: false }
    applyLineWithholding(line, OPTIONS, null, null)
    expect(line).toMatchObject({ noTax: true, taxIds: [] })
  })

  it('writes nothing for a line whose taxes the server has not resolved for this request', () => {
    const line = { ...newLine(), taxIds: null, noTax: false }
    expect(applyLineWithholding(line, OPTIONS, OPTIONS[2]!, null)).toBe(false)
    expect(line.taxIds).toBeNull()
    expect(applyLineWithholding(line, OPTIONS, OPTIONS[2]!, [7])).toBe(true)
    expect(line.taxIds).toEqual([7, 21])
  })

  it('a new choice settles what the line was waiting to keep and clears the removed-notice', () => {
    const line = { ...newLine(), taxIds: null, noTax: false, pendingWithholding: [21], notice: 'vendor' as const }
    applyLineWithholding(line, OPTIONS, OPTIONS[3]!, [7])
    expect(line).toMatchObject({ taxIds: [7, 22] })
    expect(line.pendingWithholding).toBeUndefined()
    expect(line.notice).toBeUndefined()
  })
})

describe('taxes handed back to the server', () => {
  it('says so on the line when a chosen withholding tax goes with them, and only then', () => {
    const withTax = { ...newLine(), taxIds: [7, 21] }
    handTaxesToServer(withTax, 'nature', kindOf)
    expect(withTax).toMatchObject({ taxIds: null, notice: 'nature' })
    const vatOnly = { ...newLine(), taxIds: [7] }
    handTaxesToServer(vatOnly, 'nature', kindOf)
    expect(vatOnly.notice).toBeUndefined()
    const waiting = { ...newLine(), taxIds: null, pendingWithholding: [21], taxMemory: { taxIds: [7] } }
    handTaxesToServer(waiting, 'defaults', kindOf)
    expect(waiting).toMatchObject({ notice: 'defaults' })
    expect(waiting.pendingWithholding).toBeUndefined()
    expect(waiting.taxMemory).toBeUndefined()
  })
})
