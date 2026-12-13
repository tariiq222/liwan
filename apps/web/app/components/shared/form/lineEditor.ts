/**
 * The pure side of the shared line editor. Numbers stay strings while typed; none of these helpers knows an
 * application's line shape beyond the three typed numbers.
 */

/** The fields of one line a caller can attach a message to. */
export type LineEditorField = 'product' | 'name' | 'quantity' | 'priceUnit' | 'discount'

/** What the editor needs of any line; an application's own draft extends it with its own fields. */
export interface LineEditorLine {
  key: number
  name: string
  quantity: string
  discount: string
  /** The unit price as typed; unused while the application shows the price itself or hides it. */
  priceUnit?: string
  productId: number | null
  productName: string
}

/** The product a pick resolves to, as far as the editor looks at it. */
export interface LineEditorProduct {
  id: number
  name: string
  unit_price: number
  currency: { name: string }
}

/** A typed number: blank is not a number. */
export const parseDecimal = (value: string): number => value.trim() === '' ? Number.NaN : Number(value)

/** The line's amount before tax: quantity x price less the discount; zero while any of the three is not a number. */
export function lineAmount(line: Pick<LineEditorLine, 'quantity' | 'priceUnit' | 'discount'>): number {
  const quantity = parseDecimal(line.quantity)
  const price = parseDecimal(line.priceUnit ?? '')
  const discount = parseDecimal(line.discount)
  if (![quantity, price, discount].every(Number.isFinite)) return 0
  return quantity * price * (1 - discount / 100)
}

/** Half-up rounding to the cent, for an application that shows each line at its stored precision. */
export const roundToCents = (amount: number): number => Math.round(amount * 100) / 100

/** The lines with one moved by `delta` places; a move past either end changes nothing. */
export function moveLine<T>(lines: readonly T[], index: number, delta: number): readonly T[] {
  const target = index + delta
  if (index < 0 || index >= lines.length || target < 0 || target >= lines.length) return lines
  const moved = [...lines]
  const [line] = moved.splice(index, 1)
  moved.splice(target, 0, line!)
  return moved
}
