import { test } from 'vitest'
import { SubscriptionLineSchema, SubscriptionSetLinesSchema } from '@liwan/contracts'
import assert from 'node:assert/strict'
import { moduleChoice, moduleClosure, moduleChange, moduleRows, moduleReadOnlyReason, moduleDraftLines, moduleContractSupported, moduleRegistry } from '../app/components/platform-center/customers/moduleChoices.ts'

const review = { expected_revision: 2, expected_lines: [{ id: 1, product_id: 8, quantity: 1, unit_price: 0, free_until: null, options: null }] }

const modules = [{ key: 'test.a', parent: 'test.enabled', requires: [] }, { key: 'test.b', parent: 'test.enabled', requires: ['test.a'] }]

test('omitted and null mean whole application while an empty list is explicit base only', () => {
  assert.deepEqual(moduleChoice({}), { mode: 'whole', keys: [] })
  assert.deepEqual(moduleChoice({ options: null }), { mode: 'whole', keys: [] })
  assert.deepEqual(moduleChoice({ options: [] }), { mode: 'selected', keys: [] })
  assert.equal(moduleChoice({ options: 'bad' }).mode, 'unsupported')
})
test('dependency closure enables required modules without adding parent feature keys', () => {
  assert.deepEqual(moduleClosure(['test.b'], modules), ['test.a', 'test.b'])
  assert.equal(moduleClosure(['unknown'], modules), null)
  assert.equal(moduleClosure(['test.b'], [{ ...modules[1]!, requires: ['absent'] }]), null)
})
test('disabling a dependency also names its dependent modules', () => {
  assert.deepEqual(moduleChange(['test.a', 'test.b'], 'test.a', false, modules), [])
  assert.deepEqual(moduleChange([], 'test.b', true, modules), ['test.a', 'test.b'])
})
test('whole and base-only chosen state are compared to delivered booleans without guessing missing observations', () => {
  assert.deepEqual(moduleRows({}, modules, { 'test.a': true }).map(row => [row.chosen, row.delivered]), [[true, true], [true, null]])
  assert.deepEqual(moduleRows({ options: [] }, modules, null).map(row => row.chosen), [false, false])
})
test('read-only gating rejects another subscription, revision mismatch, unavailable mapping and source', () => {
  const subscription = { id: 4, revision: 2, status: 'active', charges: [] }
  const state = { subscription_id: 4, revision: 2, source: 'billing_source', mapping_available: true, module_catalog: {} }
  assert.equal(moduleReadOnlyReason(subscription, state, true, true), null)
  assert.equal(moduleReadOnlyReason(subscription, { ...state, subscription_id: 5 }, true, true), 'mismatch')
  assert.equal(moduleReadOnlyReason(subscription, { ...state, revision: 1 }, true, true), 'mismatch')
  assert.equal(moduleReadOnlyReason(subscription, { ...state, source: 'manual' }, true, true), 'source')
  assert.equal(moduleReadOnlyReason(subscription, state, false, true), 'permission')
  assert.equal(moduleReadOnlyReason(subscription, state, true, false), 'contract')
  assert.equal(moduleReadOnlyReason(subscription, null, true, true), 'unavailable')
})
test('founding module choices remain editable after an invoice while suspended and ended stay read-only', () => {
  const subscription = { id: 4, revision: 2, status: 'founding', charges: [{ invoice_id: 19 }] }
  const state = { subscription_id: 4, revision: 2, source: 'billing_source', mapping_available: true, module_catalog: {} }
  assert.equal(moduleReadOnlyReason(subscription, state, true, true), null)
  for (const status of ['suspended', 'ended']) assert.equal(moduleReadOnlyReason({ ...subscription, status }, state, true, true), 'status')
})
test('replacing lines preserves prices, trials and untouched existing choices including omitted options', () => {
  const lines = [{ id: 1, product_id: 8, quantity: 2, unit_price: 14, free_until: '2026-12-31', options: ['test.a'] }, { id: 2, product_id: 9, quantity: 1, unit_price: 5, free_until: null }, { id: 3, product_id: 10, quantity: 3, unit_price: 7.5, free_until: '2027-01-15', options: ['test.a', 'test.b'] }]
  const original = structuredClone(lines)
  const result = moduleDraftLines(lines, new Map([[1, []]]))
  assert.deepEqual(result, [{ product_id: 8, quantity: 2, unit_price: 14, free_until: '2026-12-31', options: [] }, { product_id: 9, quantity: 1, unit_price: 5, free_until: null }, { product_id: 10, quantity: 3, unit_price: 7.5, free_until: '2027-01-15', options: ['test.a', 'test.b'] }])
  assert.deepEqual(lines, original)
})
test('unknown pre-existing choices survive unrelated line changes', () => {
  const lines = [{ id: 1, product_id: 8, quantity: 1, unit_price: 0, free_until: null, options: ['future.option'] }]
  assert.deepEqual(moduleDraftLines(lines, new Map())[0]?.options, ['future.option'])
})
test('schema support requires options to survive parsing rather than being silently stripped', () => {
  const accepts = { safeParse: (value: unknown) => ({ success: true, data: value }) }
  const strips = { safeParse: () => ({ success: true, data: {} }) }
  assert.equal(moduleContractSupported(accepts, accepts, { product_id: 8, quantity: 1, unit_price: 0, free_until: null }, review), true)
  assert.equal(moduleContractSupported(strips, accepts, {}, review), false)
  assert.equal(moduleContractSupported(accepts, strips, {}, review), false)
})

test('mapping requires one exact code and quantity and a unique application catalog entry', async () => {
  const { moduleApplication } = await import('../app/components/platform-center/customers/moduleChoices.ts')
  const line = { product_code: 'TEST', quantity: 1 }
  const application = { id: 'test', name_ar: 'تجربة', name_en: 'Test', modules }
  const state = { product_lines: [{ product_code: 'TEST', quantity: 1, kind: 'app', application: 'test' }], module_catalog: { applications: [application] } }
  assert.equal(moduleApplication(line, state), application)
  assert.equal(moduleApplication({ ...line, quantity: 2 }, state), null)
  assert.equal(moduleApplication(line, { ...state, product_lines: [...state.product_lines, ...state.product_lines] }), null)
  assert.equal(moduleApplication(line, { ...state, product_lines: [{ ...state.product_lines[0]!, kind: 'users' }] }), null)
  assert.equal(moduleApplication(line, null), null)
})

test('registry labels and presets are shown only when keys and dependencies match the delivered catalog', async () => {
  const { moduleRegistry } = await import('../app/components/platform-center/customers/moduleChoices.ts')
  const registry = [{ key: 'test.enabled', type: 'boolean', parent: null, requires: [], label_ar: null, label_en: null, presets: [{ id: 'small', label_ar: 'صغيرة', label_en: 'Small', features: ['test.b'] }] }, ...modules.map(module => ({ ...module, type: 'boolean', label_ar: 'وحدة', label_en: 'Module', presets: [] }))]
  assert.equal(moduleRegistry(modules, registry).presets[0]?.id, 'small')
  assert.equal(moduleRegistry(modules, registry).labels['test.b']?.en, 'Module')
  assert.equal(moduleRegistry(modules, [{ ...registry[0]!, presets: [{ id: 'bad', label_ar: '', label_en: '', features: ['unknown'] }] }]).presets.length, 0)
  assert.equal(moduleRegistry(modules, registry.map(feature => feature.key === 'test.b' ? { ...feature, requires: [] } : feature)).labels['test.b'], undefined)
})

test('an explicitly undefined option is preserved as omission rather than destructive base-only', () => {
  const body = moduleDraftLines([{ id: 1, product_id: 8, quantity: 1, unit_price: 0, free_until: null, options: undefined }], new Map())
  assert.equal(Object.hasOwn(body[0]!, 'options'), false)
})
test('the preflight detects changed owner revision or line values even if the old page remains mounted', async () => {
  const { moduleSubscriptionCurrent } = await import('../app/components/platform-center/customers/moduleChoices.ts')
  const captured = { id: 8, revision: 3, customer: { id: 5 }, lines: [{ quantity: 1, unit_price: 10 }] }
  assert.equal(moduleSubscriptionCurrent(captured, { ...captured }), true)
  assert.equal(moduleSubscriptionCurrent(captured, { ...captured, revision: 4 }), false)
  assert.equal(moduleSubscriptionCurrent(captured, { ...captured, customer: { id: 6 } }), false)
  assert.equal(moduleSubscriptionCurrent(captured, { ...captured, lines: [{ quantity: 1, unit_price: 20 }] }), false)
})

test('ambiguous duplicate module keys cannot become an editable replacement', () => {
  assert.equal(moduleClosure(['test.a'], [modules[0]!, modules[0]!]), null)
})

test('schema support also rejects a parser that discards nonempty module choices', () => {
  const accepts = { safeParse: (value: unknown) => ({ success: true, data: value }) }
  const emptiesRead = { safeParse: (value: unknown) => ({ success: true, data: { ...(value as object), options: [] } }) }
  assert.equal(moduleContractSupported(emptiesRead, accepts, {}, review), false)
})


test('the real strict contract permits an eligible editor with the full reviewed subscription state', () => {
  const line = { id: 1, product_id: 8, product_code: 'APP', product_name: 'Application', quantity: 1, unit_price: 0, free_until: null, usage_used: 0, usage_limit: 0 }
  const fullReview = { ...review, expected_lines: [...review.expected_lines, { id: 2, product_id: 9, quantity: 3, unit_price: 12.34567, free_until: '2027-01-01', options: [] }] }
  const submitted: unknown[] = []
  const realWrite = { safeParse: (value: unknown) => { submitted.push(value); return SubscriptionSetLinesSchema.safeParse(value) } }
  const supported = moduleContractSupported(SubscriptionLineSchema, realWrite, line, fullReview)
  assert.equal(supported, true)
  assert.equal(moduleReadOnlyReason({ id: 4, revision: 2, status: 'active', charges: [] }, { subscription_id: 4, revision: 2, source: 'billing_source', mapping_available: true, module_catalog: {} }, true, supported), null)
  assert.equal(submitted.length, 2)
  for (const value of submitted) {
    const body = SubscriptionSetLinesSchema.parse(value)
    assert.equal(body.expected_revision, 2)
    assert.deepEqual(body.expected_lines, fullReview.expected_lines)
  }
})
test('the real contract deliberately refuses a malformed review and a parser that strips the review', () => {
  const line = { id: 1, product_id: 8, product_code: 'APP', product_name: 'Application', quantity: 1, unit_price: 0, free_until: null, usage_used: 0, usage_limit: 0 }
  for (const malformed of [{ ...review, expected_revision: 0 }, { ...review, expected_lines: [] }, { ...review, expected_lines: [{ ...review.expected_lines[0]!, id: 0 }] }]) {
    assert.equal(moduleContractSupported(SubscriptionLineSchema, SubscriptionSetLinesSchema, line, malformed), false)
  }
  const stripsReview = { safeParse: (value: unknown) => {
    const parsed = SubscriptionSetLinesSchema.safeParse(value)
    return parsed.success ? { success: true, data: { reason: parsed.data.reason, lines: parsed.data.lines } } : parsed
  } }
  assert.equal(moduleContractSupported(SubscriptionLineSchema, stripsReview, line, review), false)
})

test('limits are sent only for a line whose map changed and clearing the last override sends an empty map', () => {
  const lines = [{ id: 1, product_id: 8, quantity: 1, unit_price: 0, free_until: null, options: ['test.a'], limits: { 'test.seats': 3, 'test.gone': 4 } }, { id: 2, product_id: 9, quantity: 1, unit_price: 0, free_until: null, limits: { 'other.seats': 1 } }]
  assert.ok(moduleDraftLines(lines, new Map([[1, []]]), new Map()).every(line => !Object.hasOwn(line, 'limits')))
  const changed = moduleDraftLines(lines, new Map(), new Map([[1, { 'test.seats': 5, 'test.gone': 4 }]]))
  assert.deepEqual(changed[0]?.limits, { 'test.seats': 5, 'test.gone': 4 })
  assert.deepEqual(changed[0]?.options, ['test.a'])
  assert.equal(Object.hasOwn(changed[1]!, 'limits'), false)
  assert.deepEqual(moduleDraftLines(lines, new Map(), new Map([[2, {}]]))[1]?.limits, {})
  // The same numbers in another order, or an empty map over no overrides, are no change.
  assert.equal(Object.hasOwn(moduleDraftLines(lines, new Map(), new Map([[1, { 'test.gone': 4, 'test.seats': 3 }]]))[0]!, 'limits'), false)
  assert.equal(Object.hasOwn(moduleDraftLines([{ ...lines[0]!, limits: undefined }], new Map(), new Map([[1, {}]]))[0]!, 'limits'), false)
})
test('a limit survives switching a module off in the same save', () => {
  const lines = [{ id: 1, product_id: 8, quantity: 1, unit_price: 0, free_until: null, options: ['test.a'], limits: { 'test.seats': 3 } }]
  const [off] = moduleDraftLines(lines, new Map([[1, []]]), new Map())
  assert.deepEqual([off?.options, Object.hasOwn(off!, 'limits')], [[], false])
  const [both] = moduleDraftLines(lines, new Map([[1, []]]), new Map([[1, { 'test.seats': 2 }]]))
  assert.deepEqual([both?.options, both?.limits], [[], { 'test.seats': 2 }])
})
test('schema support requires limits to survive both schemas', () => {
  const line = { id: 1, product_id: 8, product_code: 'APP', product_name: 'Application', quantity: 1, unit_price: 0, free_until: null, usage_used: 0, usage_limit: 0 }
  const without = (value: unknown) => { const { limits: _limits, ...rest } = value as Record<string, unknown>; return rest }
  const stripsWrite = { safeParse: (value: unknown) => {
    const parsed = SubscriptionSetLinesSchema.safeParse(value)
    return parsed.success ? { success: true, data: { ...parsed.data, lines: parsed.data.lines.map(without) } } : parsed
  } }
  const stripsRead = { safeParse: (value: unknown) => {
    const parsed = SubscriptionLineSchema.safeParse(value)
    return parsed.success ? { success: true, data: without(parsed.data) } : parsed
  } }
  assert.equal(moduleContractSupported(SubscriptionLineSchema, SubscriptionSetLinesSchema, line, review), true)
  assert.equal(moduleContractSupported(SubscriptionLineSchema, stripsWrite, line, review), false)
  assert.equal(moduleContractSupported(stripsRead, SubscriptionSetLinesSchema, line, review), false)
})
test('the registry gives a warning only for a matched module that declares one', () => {
  const feature = (module: typeof modules[number], ar: string | null, en: string | null) => ({ ...module, type: 'boolean', label_ar: 'وحدة', label_en: 'Module', off_warning_ar: ar, off_warning_en: en, presets: [] })
  const { warnings } = moduleRegistry(modules, [feature(modules[0]!, 'يتوقف', 'It stops'), feature(modules[1]!, null, null)])
  assert.deepEqual({ ...warnings }, { 'test.a': { ar: 'يتوقف', en: 'It stops' } })
  assert.deepEqual({ ...moduleRegistry(modules, []).warnings }, {})
  assert.deepEqual({ ...moduleRegistry(modules, [feature({ ...modules[0]!, requires: ['other'] }, 'يتوقف', 'It stops')]).warnings }, {})
})
