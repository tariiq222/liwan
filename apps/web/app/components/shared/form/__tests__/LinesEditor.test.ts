import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { setupSfc } from '../../../access/__tests__/sfcSetup'
import { lineAmount, moveLine } from '../lineEditor'

const FILE = new URL('../LinesEditor.vue', import.meta.url).pathname
const line = (key: number, change: Record<string, unknown> = {}) => ({ key, name: '', quantity: '1', discount: '0', priceUnit: '', productId: null, productName: '', ...change })

function editor(lines: ReturnType<typeof line>[], props: Record<string, unknown> = {}) {
  const { state, emit } = setupSfc(FILE, { modelValue: lines, idPrefix: 'x', addActions: [], createLine: () => line(9), format: String, minLines: 0, errors: [], ...props }, { lineAmount, moveLine })
  return { state: Vue.proxyRefs(state), emit }
}

describe('LinesEditor optional product picker', () => {
  it('stays closed until opened, then closes on cancel', () => {
    const first = line(1)
    const { state } = editor([first, line(2)], { productMode: 'optional' })
    expect(state.isPicking(first)).toBe(false)
    state.openPicker(first)
    expect(state.isPicking(first)).toBe(true)
    expect(state.isPicking(line(2))).toBe(false)
    state.closePicker(first)
    expect(state.isPicking(first)).toBe(false)
  })

  it('reports a pick and closes the picker; a change opens it again on a line that has a product', () => {
    const first = line(1, { productId: 4, productName: 'Oil' })
    const { state, emit } = editor([first], { productMode: 'optional' })
    state.openPicker(first)
    const product = { id: 5, name: 'Gas', unit_price: 3, currency: { name: 'SAR' } }
    state.resolveProduct(0, first, product)
    expect(emit).toHaveBeenCalledWith('pick', 0, product)
    expect(state.isPicking(first)).toBe(false)
    state.openPicker(first)
    expect(state.isPicking(first)).toBe(true)
  })

  it('drops the product without opening the picker', () => {
    const first = line(1, { productId: 4, productName: 'Oil' })
    const { state, emit } = editor([first], { productMode: 'optional' })
    state.resolveProduct(0, first, null)
    expect(emit).toHaveBeenCalledWith('pick', 0, null)
    expect(state.isPicking(first)).toBe(false)
  })
})

describe('LinesEditor typing', () => {
  it('writes a typed value into its own line as text and leaves the others alone', () => {
    const { state, emit } = editor([line(1), line(2)])
    state.edit(1, 'name', 'Services')
    state.edit(1, 'quantity', 3)
    expect(emit).toHaveBeenNthCalledWith(1, 'update:modelValue', [line(1), line(2, { name: 'Services' })])
    expect(emit).toHaveBeenNthCalledWith(2, 'update:modelValue', [line(1), line(2, { quantity: '3' })])
  })
})
