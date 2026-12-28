import { test } from 'vitest'
import assert from 'node:assert/strict'
import { modulePrice, modulePricingPlans, modulePricingDraft, modulePricingProducts } from '../app/components/platform-center/customers/modulePricing.ts'

const base = { id: 1, product_id: 10, product_code: 'APP', quantity: 2, unit_price: 50, free_until: '2027-01-15', options: ['app.a'] }
const entries = [{ line: base, application: { id: 'app', modules: [{ key: 'app.a' }, { key: 'app.b' }] } }]
const products = ['app.a', 'app.b'].map((key, i) => ({ id: 20 + i, code: `LIWAN-MOD-${key}`, type: 'service', amount_untaxed: 15 + i, currency: { name: 'SAR' } }))
const agreed = { id: 2, product_id: 20, product_code: 'LIWAN-MOD-app.a', quantity: 1, unit_price: 7, free_until: '2027-02-01' }

test('seller prices allow zero and reject blank, negative, nonfinite and excess currency precision', () => {
  assert.equal(modulePrice('0', 'SAR'), 0)
  assert.equal(modulePrice('12.50', 'SAR'), 12.5)
  for (const value of ['', ' ', '-1', 'NaN', 'Infinity', '1.001']) assert.equal(modulePrice(value, 'SAR'), null)
  assert.equal(modulePrice('1.5', 'JPY'), null)
})
test('agreed satellite prices override catalog defaults and unrelated ignored lines remain untouched', () => {
  const unrelated = { id: 3, product_id: 99, product_code: 'LIWAN-MOD-other.key', quantity: 4, unit_price: 99, free_until: null }
  const lines = [base, agreed, unrelated]
  const plans = modulePricingPlans(entries, products, 'SAR', lines)
  assert.equal(plans.get(1)?.modules[0]?.price, '7')
  const draft = modulePricingDraft(lines, entries, plans, new Map([[1, ['app.b']]]), new Map([[21, '0']]), 'SAR')
  assert.deepEqual(draft, [{ product_id: 10, quantity: 2, unit_price: 50, free_until: '2027-01-15', options: ['app.b'] }, { product_id: 99, quantity: 4, unit_price: 99, free_until: null }, { product_id: 21, quantity: 1, unit_price: 0, free_until: null }])
  assert.equal(lines[1]?.unit_price, 7)
})
test('price-only edits keep explicit options and existing satellite identities and trials', () => {
  const lines = [base, agreed]
  const plans = modulePricingPlans(entries, products, 'SAR', lines)
  const draft = modulePricingDraft(lines, entries, plans, new Map(), new Map([[10, '0'], [20, '3.25']]), 'SAR')
  assert.deepEqual(draft, [{ product_id: 10, quantity: 2, unit_price: 0, free_until: '2027-01-15', options: ['app.a'] }, { product_id: 20, quantity: 1, unit_price: 3.25, free_until: '2027-02-01' }])
})
test('unconfigured applications retain selection-only behavior; partial, duplicate and wrong-currency catalogs are refused', () => {
  assert.equal(modulePricingPlans(entries, [], 'SAR', [base]).size, 0)
  for (const catalog of [products.slice(0, 1), [...products, products[0]!], products.map(product => ({ ...product, currency: { name: 'USD' } })), products.map(product => ({ ...product, type: 'goods' }))]) {
    const plans = modulePricingPlans(entries, catalog, 'SAR', [base])
    assert.ok(plans.get(1)?.error)
    assert.throws(() => modulePricingDraft([base], entries, plans, new Map([[1, []]]), new Map(), 'SAR'))
  }
})
test('retained draft prices survive deselection and reselect without changing unaffected app lines', () => {
  const lines = [base, agreed]
  const plans = modulePricingPlans(entries, products, 'SAR', lines)
  const prices = new Map([[20, '0']])
  assert.equal(modulePricingDraft(lines, entries, plans, new Map([[1, []]]), prices, 'SAR').length, 1)
  assert.equal(modulePricingDraft(lines, entries, plans, new Map([[1, ['app.a']]]), prices, 'SAR')[1]?.unit_price, 0)
  assert.deepEqual(modulePricingDraft(lines, entries, plans, new Map(), new Map(), 'SAR'), [{ product_id: 10, quantity: 2, unit_price: 50, free_until: '2027-01-15', options: ['app.a'] }, { product_id: 20, quantity: 1, unit_price: 7, free_until: '2027-02-01' }])
})
test('catalog paging reads all authorized products, including rows whose names do not contain their internal code', async () => {
  const offsets: number[] = []
  const unrelated = { ...products[0]!, id: 99, code: 'OTHER' }
  const rows = await modulePricingProducts(async offset => {
    offsets.push(offset)
    return offset === 0 ? { items: [unrelated], total: 3 } : { items: products, total: 3 }
  })
  assert.deepEqual(offsets, [0, 1])
  assert.equal(modulePricingPlans(entries, rows, 'SAR', [base]).get(1)?.error, false)
  await assert.rejects(modulePricingProducts(async () => ({ items: [products[0]!], total: 3 })), /Duplicate/)
  await assert.rejects(modulePricingProducts(async () => ({ items: [], total: 1 })), /Incomplete/)
})
test('editing one app preserves other apps and refuses shared module products rather than cross-app remapping', () => {
  const other = { ...base, id: 3, product_id: 30, product_code: 'OTHER', options: ['other.a'], unit_price: 43 }
  const otherEntry = { line: other, application: { id: 'other', modules: [{ key: 'other.a' }] } }
  const catalog = [...products, { ...products[0]!, id: 31, code: 'LIWAN-MOD-other.a' }]
  const lines = [base, agreed, other]
  const all = [...entries, otherEntry]
  const draft = modulePricingDraft(lines, all, modulePricingPlans(all, catalog, 'SAR', lines), new Map([[1, []]]), new Map(), 'SAR')
  assert.deepEqual(draft[1], { product_id: 30, quantity: 2, unit_price: 43, free_until: '2027-01-15', options: ['other.a'] })
  const shared = [...entries, { ...otherEntry, application: { id: 'other', modules: [{ key: 'app.a' }] } }]
  assert.equal(modulePricingPlans(shared, products, 'SAR', lines).get(1)?.error, true)
})
