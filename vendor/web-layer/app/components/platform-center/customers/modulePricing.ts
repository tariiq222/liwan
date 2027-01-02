import { moduleChoice, moduleDraftLines } from './moduleChoices.ts'
import type { LimitMap } from './moduleLimits.ts'

export type PricingLine = { id: number; product_id: number; product_code: string | null; quantity: number; unit_price: number; free_until: string | null; options?: string[]; limits?: LimitMap }
export type PricingEntry = { line: PricingLine; application: { id: string; modules: { key: string }[] } | null }
export type PricingProduct = { id: number; code: string | null; type: string; amount_untaxed: number; currency: { name: string } }
export type PricingModule = { key: string; product: PricingProduct; existing: PricingLine | null; price: string }
export type PricingPlan = { modules: PricingModule[]; error: boolean }
const codeFor = (key: string) => `LIWAN-MOD-${key}`

export async function modulePricingProducts<T extends PricingProduct>(read: (offset: number) => Promise<{ items: T[]; total: number }>): Promise<T[]> {
  const products: T[] = []
  const ids = new Set<number>()
  let total: number | undefined
  for (let page = 0; page < 40; page++) {
    const result = await read(products.length)
    if (total !== undefined && total !== result.total) throw new Error('Product catalog changed during paging')
    total = result.total
    for (const product of result.items) {
      if (ids.has(product.id)) throw new Error('Duplicate product catalog row')
      ids.add(product.id)
      products.push(product)
    }
    if (products.length === total) return products
    if (!result.items.length || products.length > total) break
  }
  throw new Error('Incomplete module price catalog')
}

/** Seller-entered amounts are pre-tax, including zero. Currency precision is validated, never rounded silently. */
export function modulePrice(value: string, currency: string): number | null {
  let digits: number | undefined
  try {
    digits = new Intl.NumberFormat('en', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits
  } catch (error) {
    if (error instanceof RangeError) return null
    throw error
  }
  if (digits === undefined || !Number.isInteger(digits) || digits < 0) return null
  if (!/^\d+(?:\.\d+)?$/.test(value) || (value.split('.')[1]?.length ?? 0) > digits) return null
  const price = Number(value)
  return Number.isFinite(price) && price <= 1_000_000_000 ? price : null
}

/** A partial, ambiguous or remapped catalog never becomes permission to replace existing billing lines. */
export function modulePricingPlans(entries: PricingEntry[], products: PricingProduct[], currency: string, lines: PricingLine[]): Map<number, PricingPlan> {
  const plans = new Map<number, PricingPlan>()
  for (const entry of entries) {
    if (!entry.application?.modules.length) continue
    const keys = entry.application.modules.map(module => module.key)
    if (!keys.some(key => products.some(product => product.code === codeFor(key)) || lines.some(line => line.product_code === codeFor(key)))) continue
    const modules: PricingModule[] = []
    let error = new Set(keys).size !== keys.length
    for (const key of keys) {
      const matches = products.filter(product => product.code === codeFor(key))
      const existing = lines.filter(line => line.product_code === codeFor(key))
      if (matches.length !== 1 || existing.length > 1 || entries.filter(other => other.application?.modules.some(module => module.key === key)).length !== 1) { error = true; continue }
      const product = matches[0]!
      const agreed = existing[0] ?? null
      const price = String(agreed?.unit_price ?? product.amount_untaxed)
      if (product.type !== 'service' || product.currency.name !== currency || modulePrice(price, currency) === null || lines.some(line => line.product_id === product.id && line.product_code !== product.code) || (agreed && (agreed.product_id !== product.id || agreed.quantity !== 1 || agreed.options !== undefined))) error = true
      modules.push({ key, product, existing: agreed, price })
    }
    if (new Set(modules.map(module => module.product.id)).size !== modules.length) error = true
    plans.set(entry.line.id, { modules, error })
  }
  return plans
}

/** One native replacement body. Only affected app lines and their exact satellite products may change. */
export function modulePricingDraft(lines: PricingLine[], entries: PricingEntry[], plans: ReadonlyMap<number, PricingPlan>, changes: ReadonlyMap<number, string[]>, prices: ReadonlyMap<number, string>, currency: string, limitChanges: ReadonlyMap<number, LimitMap> = new Map()) {
  const selections = new Map(changes)
  const replacements = new Map<number, { product_id: number; quantity: number; unit_price: number; free_until: string | null } | null>()
  for (const entry of entries) {
    const plan = plans.get(entry.line.id)
    if (!plan || (!changes.has(entry.line.id) && !prices.has(entry.line.product_id) && !plan.modules.some(module => prices.has(module.product.id)))) continue
    if (plan.error) throw new Error('Module pricing catalog is incomplete or ambiguous')
    const choice = moduleChoice(entry.line)
    if (choice.mode === 'unsupported') throw new Error('Unsupported module choice')
    const selected = changes.get(entry.line.id) ?? (choice.mode === 'whole' ? entry.application!.modules.map(module => module.key) : choice.keys)
    if (selected.some(key => !plan.modules.some(module => module.key === key))) throw new Error('Module price product unavailable')
    selections.set(entry.line.id, [...selected])
    for (const module of plan.modules) {
      if (!selected.includes(module.key)) { replacements.set(module.product.id, null); continue }
      const amount = modulePrice(prices.get(module.product.id) ?? module.price, currency)
      if (amount === null) throw new Error('Invalid module price')
      replacements.set(module.product.id, { product_id: module.product.id, quantity: 1, unit_price: amount, free_until: module.existing?.free_until ?? null })
    }
  }
  const body = moduleDraftLines(lines, selections, limitChanges).flatMap(line => {
    if (replacements.has(line.product_id)) {
      const replacement = replacements.get(line.product_id)
      replacements.delete(line.product_id)
      return replacement ? [replacement] : []
    }
    if (prices.has(line.product_id)) {
      // Ordinary unrelated products are never a price target of this editor.
      if (!entries.some(entry => entry.line.product_id === line.product_id && plans.has(entry.line.id))) throw new Error('Unrelated product price')
      const amount = modulePrice(prices.get(line.product_id)!, currency)
      if (amount === null) throw new Error('Invalid base price')
      return [{ ...line, unit_price: amount }]
    }
    return [line]
  })
  for (const replacement of replacements.values()) if (replacement) body.push(replacement)
  if (new Set(body.map(line => line.product_id)).size !== body.length) throw new Error('Duplicate subscription product')
  return body
}
