import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { test } from 'vitest'
import assert from 'node:assert/strict'
import { limitChangeMaps, limitRows, limitsAmbiguous, limitsDraft, parseLimitInput } from '../app/components/platform-center/customers/moduleLimits.ts'

const limit = (key: string, label_ar: string | null = null, label_en: string | null = null) => ({ key, type: 'limit', label_ar, label_en })

test('only plain whole numbers in range are a limit and an empty field removes the override', () => {
  assert.deepEqual(parseLimitInput(''), { ok: true, value: null })
  assert.deepEqual(parseLimitInput('0'), { ok: true, value: 0 })
  assert.deepEqual(parseLimitInput('1000000000'), { ok: true, value: 1_000_000_000 })
  for (const text of ['١٠', '1.5', '-1', '1e3', ' 5 ', '1000000001', '+1', '1,000']) assert.deepEqual(parseLimitInput(text), { ok: false }, text)
})

test('rows come from the application data only and a limit without a registry label has none', () => {
  assert.deepEqual(limitRows({ limits: ['x.seats'] }, {}, null, []), [{ key: 'x.seats', label: null, stored: null, current: undefined, known: true }])
  const rows = limitRows({ limits: ['x.seats', 'x.sends', 'x.other'] }, { limits: { 'x.seats': 0 } }, { 'x.seats': 7, 'x.sends': null, 'x.other': true }, [limit('x.seats', 'المقاعد', 'Seats'), limit('x.sends', 'الإرسال')])
  assert.deepEqual(rows.map(row => [row.label, row.stored, row.current]), [[{ ar: 'المقاعد', en: 'Seats' }, 0, 7], [null, null, null], [null, null, undefined]])
  // A boolean feature or a repeated definition never names a limit.
  assert.equal(limitRows({ limits: ['x.seats'] }, {}, null, [{ ...limit('x.seats', 'أ', 'A'), type: 'boolean' }])[0]?.label, null)
  assert.equal(limitRows({ limits: ['x.seats'] }, {}, null, [limit('x.seats', 'أ', 'A'), limit('x.seats', 'ب', 'B')])[0]?.label, null)
})

test('the source names no application limit', () => {
  const folder = resolve(import.meta.dirname, '../app/components/platform-center/customers')
  for (const file of ['moduleLimits.ts', 'CustomerModuleLimits.vue']) assert.doesNotMatch(readFileSync(resolve(folder, file), 'utf8'), /\b(?:inbox|projects|telephony|hr|crm|pmo)\b/i, file)
})

test('a stored limit the catalog no longer lists follows the catalog keys and is shown by key', () => {
  const rows = limitRows({ limits: ['x.seats'] }, { limits: { 'x.gone': 4 } }, { 'x.gone': 4 }, [limit('x.gone', 'قديم', 'Old')])
  assert.deepEqual(rows.map(row => [row.key, row.known]), [['x.seats', true], ['x.gone', false]])
  assert.deepEqual(rows[1], { key: 'x.gone', label: null, stored: 4, current: 4, known: false })
})

test('the draft is the full replacement map and keeps what was not edited', () => {
  const stored = { a: 1, gone: 4 }
  assert.deepEqual(limitsDraft(stored, new Map([['a', null], ['b', 0]])), { b: 0, gone: 4 })
  assert.deepEqual(stored, { a: 1, gone: 4 })
  assert.deepEqual(limitsDraft(undefined, new Map([['b', 2]])), { b: 2 })
  assert.deepEqual(limitsDraft({ a: 1 }, new Map([['a', null]])), {})
})

test('typed text becomes one map per edited line and any invalid field refuses the whole draft', () => {
  const lines = [{ id: 1, limits: { 'x.a': 1 } }, { id: 2 }]
  assert.deepEqual(limitChangeMaps(lines, new Map()), new Map())
  assert.deepEqual(limitChangeMaps(lines, new Map([[1, new Map([['x.a', ''], ['x.b', '9']])]])), new Map([[1, { 'x.b': 9 }]]))
  for (const text of ['١٠', '1.5', '-1', '1e3', '1000000001']) assert.equal(limitChangeMaps(lines, new Map([[1, new Map([['x.b', '9']])], [2, new Map([['x.a', text]])]])), null, text)
})

test('limits are ambiguous when more than one line buys the application', () => {
  const entry = (id: string | null) => ({ application: id === null ? null : { id } })
  assert.equal(limitsAmbiguous([entry('x'), entry('y'), entry(null)], 'x'), false)
  assert.equal(limitsAmbiguous([entry('x'), entry('y'), entry('x')], 'x'), true)
  assert.equal(limitsAmbiguous([entry('x'), entry('y'), entry('x')], 'y'), false)
})
