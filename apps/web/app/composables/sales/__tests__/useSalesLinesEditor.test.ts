import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { newSalesLine, type SalesLineDraft } from '../salesOrderDraft'
import { useSalesLinesEditor } from '../useSalesLinesEditor'

beforeEach(() => {
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: Vue.ref('en') }))
})

const product = (change: Partial<SalesLineDraft> = {}): SalesLineDraft => ({ ...newSalesLine(), productId: 1, productName: 'Oil', unitPrice: 10, currency: 'SAR', ...change })

function editor(lines: SalesLineDraft[], errors: Array<Record<string, true>> = [], refused: { index: number; field: any; message: string } | null = null, priced = true) {
  const list = Vue.ref(lines)
  return { list, ...useSalesLinesEditor(list, Vue.ref(errors) as any, Vue.ref(refused), priced) }
}

describe('useSalesLinesEditor', () => {
  it('turns local problems into the line messages', () => {
    const { editorProps } = editor([product(), product()], [{}, { quantity: true, discount: true }])
    expect(editorProps.value.errors).toEqual([{}, { quantity: 'sales.lines.errors.quantity', discount: 'sales.lines.errors.discount' }])
  })

  it('maps a server refusal to the field it names and replaces the local message there', () => {
    const refuse = (field: string) => editor([product(), product()], [{ quantity: true }, { discount: true }], { index: 1, field, message: 'refused' }).editorProps.value.errors
    expect(refuse('discount_percent')[1]).toEqual({ discount: 'refused' })
    expect(refuse('product_id')[1]).toEqual({ discount: 'sales.lines.errors.discount', product: 'refused' })
    expect(refuse('quantity')[1]).toEqual({ discount: 'sales.lines.errors.discount', quantity: 'refused' })
    expect(refuse('kind')[1]).toEqual({ discount: 'sales.lines.errors.discount' })
    expect(refuse('quantity')[0]).toEqual({ quantity: 'sales.lines.errors.quantity' })
  })

  it('shows the subtotal only for a priced editor with a product line', () => {
    expect(editor([product({ quantity: '2' })]).editorProps.value.totals).toEqual([{ id: 'subtotal', label: 'sales.lines.subtotal', amount: 20, strong: true }])
    expect(editor([newSalesLine('section')]).editorProps.value.totals).toEqual([])
    expect(editor([product()], [], null, false).editorProps.value.totals).toEqual([])
    expect(editor([product()], [], null, false).editorProps.value.hidePrice).toBe(true)
  })

  it('formats a line in its own currency, a plain number without one, and the subtotal in the first priced currency', () => {
    const { editorProps } = editor([product({ currency: null, unitPrice: null }), product({ currency: 'SAR' })])
    expect(editorProps.value.format(5, product({ currency: null }))).toBe('5')
    expect(editorProps.value.format(5, product({ currency: 'SAR' }))).not.toBe('5')
    expect(editorProps.value.format(5)).not.toBe('5')
  })

  it('replaces a picked product on its line only', () => {
    const { list, pick } = editor([newSalesLine(), newSalesLine()])
    pick(1, { id: 7, name: 'Gas', unit_price: 4, currency: { name: 'SAR' } })
    expect(list.value.map(line => line.productId)).toEqual([null, 7])
  })
})
