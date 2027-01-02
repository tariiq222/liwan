import { describe, expect, it } from 'vitest'
import assert from 'node:assert/strict'
import { profileDeliveryConfirmed } from '../app/components/platform-center/customers/profile'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { profileFilters, profileId, profileMetrics, profileRecordTo, profileOwnedRows, profileSourceStatus } from '../app/components/platform-center/customers/profile'

describe('customer profile addresses', () => {
  it('rejects aliases and unsafe numeric ids rather than opening a different customer', () => {
    expect(profileId('42')).toBe(42)
    for (const raw of ['0', '-1', '01', '1e2', '1.0', '9007199254740992', ['42'], undefined]) expect(profileId(raw)).toBeNull()
  })
  it('normalizes list filters and does not send unsupported owner filters', () => {
    expect(profileFilters({ q: '  Ahmad  ', owner: '42', archived: '1' }, true)).toEqual({ q: 'Ahmad', owner_id: 42, archived: '1' })
    expect(profileFilters({ owner: 'none' }, true)).toEqual({ q: undefined, owner_id: 'none', archived: undefined })
    expect(profileFilters({ owner: '42' }, false).owner_id).toBeUndefined()
    expect(profileFilters({ owner: '01' }, true).owner_id).toBeUndefined()
  })
  it('uses a local directory fallback for an unsafe return address', () => {
    const fallback = '/platform-center/customers'
    expect(safeReturnTo('//other.example/customers', fallback, [fallback])).toBe(fallback)
    expect(safeReturnTo('/platform-center/customers?q=Ali&page=2', fallback, [fallback])).toBe('/platform-center/customers?q=Ali&page=2')
  })
  it('preserves the filtered directory when opening a record', () => {
    expect(profileRecordTo(42, '/platform-center/customers?q=Ali&owner=7&page=2')).toEqual({ path: '/platform-center/customers/42', query: { returnTo: '/platform-center/customers?q=Ali&owner=7&page=2' } })
  })
})

describe('customer profile source isolation', () => {
  it('refuses an entire source containing another customer', () => {
    expect(() => profileOwnedRows([{ id: 1, partner: { id: 42 } }, { id: 2, partner: { id: 43 } }], 42, row => row.partner.id)).toThrow()
    expect(profileOwnedRows([{ id: 1, partner: { id: 42 } }], 42, row => row.partner.id)).toEqual([{ id: 1, partner: { id: 42 } }])
  })
})

describe('customer metrics', () => {
  const subscriptions = [{ id: 1, status: 'active', charges: [{ due_on: '2026-12-30', invoice_id: null, settlement: null }] }, { id: 2, status: 'ended', charges: [] }]
  const states = [{ subscription_id: 1, applied: { features: { 'users.limit': 10, 'crm.enabled': true } }, usage: { metrics: { 'users.limit': 3 } }, mapping_available: true, product_lines: [{ application: 'crm' }], module_catalog: { applications: [{ id: 'crm', modules: [] }] } }]
  it('derives the four metrics from complete, matching sources', () => {
    expect(profileMetrics(subscriptions, states, true, [{ state: 'posted', amount_residual: 15 }, { state: 'draft', amount_residual: 10 }], true)).toEqual({ users: 3, limit: 10, applications: 1, nextInvoice: '2026-12-30', unpaid: 1 })
  })
  it('uses unknown instead of zero for missing and partial sources', () => {
    expect(profileMetrics(subscriptions, [], true, [], false)).toEqual({ users: undefined, limit: undefined, applications: undefined, nextInvoice: '2026-12-30', unpaid: undefined })
    expect(profileMetrics(subscriptions, states, false, [], true)).toEqual({ users: undefined, limit: undefined, applications: undefined, nextInvoice: undefined, unpaid: 0 })
  })
  it('keeps users and limits unknown without a live subscription while confirming no applications or next invoice', () => {
    const empty = { users: undefined, limit: undefined, applications: 0, nextInvoice: null, unpaid: 0 }
    expect(profileMetrics([], [], true, [], true)).toEqual(empty)
    expect(profileMetrics(subscriptions.filter(row => row.status === 'ended'), states, true, [], true)).toEqual(empty)
  })
  it('does not count another subscription state and preserves unlimited limits', () => {
    expect(profileMetrics(subscriptions, [{ ...states[0]!, subscription_id: 99 }], true, [], true).users).toBeUndefined()
    expect(profileMetrics(subscriptions, [{ ...states[0]!, applied: { features: { 'users.limit': null, 'crm.enabled': true } } }], true, [], true).limit).toBeNull()
  })
  it('uses catalog module parents for application counts without counting duplicate product lines', () => {
    const state = { ...states[0]!, applied: { features: { 'hr.enabled': true } }, product_lines: [{ application: 'people' }, { application: 'people' }], module_catalog: { applications: [{ id: 'people', modules: [{ key: 'hr.payroll', parent: 'hr.enabled' }] }] } }
    expect(profileMetrics(subscriptions, [state], true, [], true).applications).toBe(1)
    expect(profileMetrics(subscriptions, [{ ...state, module_catalog: null }], true, [], true).applications).toBeUndefined()
  })
  it('uses the server renewal date only for active renewable subscriptions without unbilled charges', () => {
    const renewable = { ...subscriptions[0]!, charges: [], renewal_date: '2027-01-30', renewal_stopped: false }
    expect(profileMetrics([renewable], [], true, [], true).nextInvoice).toBe('2027-01-30')
    expect(profileMetrics([{ ...renewable, renewal_stopped: true }], [], true, [], true).nextInvoice).toBeNull()
    expect(profileMetrics([{ ...renewable, status: 'ended' }], [], true, [], true).nextInvoice).toBeNull()
    expect(profileMetrics([renewable], [], false, [], true).nextInvoice).toBeUndefined()
  })
})

it('confirms delivered module choices rather than only the pulled subscription revision', () => {
  const subscription = { id: 1, revision: 3, status: 'active', lines: [{ product_code: 'HR', quantity: 1, options: ['hr.staff'] }] }
  const state = { subscription_id: 1, revision: 3, hold: null, source: 'billing_source', mapping_available: true, applied: { applied_at: '2026-12-28T12:00:00Z', features: { 'hr.enabled': true, 'hr.staff': true, 'hr.payroll': false } }, usage: null, product_lines: [{ product_code: 'HR', quantity: 1, kind: 'app', application: 'people' }], module_catalog: { applications: [{ id: 'people', modules: [{ key: 'hr.staff', parent: 'hr.enabled' }, { key: 'hr.payroll', parent: 'hr.enabled' }] }] } }
  assert.equal(profileDeliveryConfirmed(subscription, state), true)
  assert.equal(profileDeliveryConfirmed({ ...subscription, lines: [...subscription.lines, { product_code: 'BILLING', quantity: 1, options: ['not.a.module'] }] }, { ...state, product_lines: [...state.product_lines, { product_code: 'BILLING', quantity: 1, kind: null, application: null }] }), true)
  assert.equal(profileDeliveryConfirmed(subscription, { ...state, revision: 2 }), false)
  assert.equal(profileDeliveryConfirmed(subscription, { ...state, hold: { reason: 'delivery_in_flight' } }), false)
  assert.equal(profileDeliveryConfirmed(subscription, { ...state, applied: { ...state.applied, applied_at: null } }), false)
  assert.equal(profileDeliveryConfirmed(subscription, { ...state, applied: { ...state.applied, features: { ...state.applied.features, 'hr.payroll': true } } }), false)
  assert.equal(profileDeliveryConfirmed({ ...subscription, lines: [{ ...subscription.lines[0]!, options: [] }] }, state), false)
})

it('confirms delivered limits only when the applied policy runs each override of the line', () => {
  const line = { product_code: 'APP', quantity: 1, options: [], limits: { 'app.seats': 5, 'app.sends': 0 } }
  const subscription = { id: 1, revision: 3, status: 'active', lines: [line] }
  const state = { subscription_id: 1, revision: 3, hold: null, source: 'billing_source', mapping_available: true, applied: { applied_at: '2026-12-30T12:00:00Z', features: { 'app.enabled': true, 'app.seats': 5, 'app.sends': 0 } as Record<string, boolean | number | null> }, usage: null, product_lines: [{ product_code: 'APP', quantity: 1, kind: 'app', application: 'app' }], module_catalog: { applications: [{ id: 'app', modules: [] }] } }
  const running = (features: Record<string, boolean | number | null>) => ({ ...state, applied: { ...state.applied, features: { 'app.enabled': true, ...features } } })
  assert.equal(profileDeliveryConfirmed(subscription, state), true)
  assert.equal(profileDeliveryConfirmed(subscription, running({ 'app.seats': 4, 'app.sends': 0 })), false)
  assert.equal(profileDeliveryConfirmed(subscription, running({ 'app.seats': 5, 'app.sends': null })), false)
  assert.equal(profileDeliveryConfirmed(subscription, running({ 'app.seats': 5 })), false)
  assert.equal(profileDeliveryConfirmed({ ...subscription, lines: [{ ...line, limits: undefined }] }, running({ 'app.seats': null })), true)
})

describe('customer profile source status', () => {
  it('does not confuse an initial pending source with a settled failure or incomplete answer', () => {
    expect(profileSourceStatus(true, 'pending')).toEqual({ loading: true, partial: false })
    expect(profileSourceStatus(true, 'error')).toEqual({ loading: false, partial: true })
    expect(profileSourceStatus(true, 'success', false)).toEqual({ loading: false, partial: true })
    expect(profileSourceStatus(true, 'success', true)).toEqual({ loading: false, partial: false })
  })
  it('does not leave a disabled query loading or expose its cached failure as a partial source', () => {
    expect(profileSourceStatus(false, 'pending')).toEqual({ loading: false, partial: false })
    expect(profileSourceStatus(false, 'error')).toEqual({ loading: false, partial: false })
    expect(profileSourceStatus(false, 'success', false)).toEqual({ loading: false, partial: false })
  })
})
