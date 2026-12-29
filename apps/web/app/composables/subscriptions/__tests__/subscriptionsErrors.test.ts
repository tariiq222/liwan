import { describe, expect, it } from 'vitest'
import { ApiError } from '../../useApi'
import { subscriptionChangedPeriod, subscriptionFormField, subscriptionRefusalKey, subscriptionSettleRefusal } from '../subscriptionsErrors'

const conflict = (reason: string) => new ApiError(409, 'conflict', 'conflict', undefined, { reason })

describe('subscriptionRefusalKey', () => {
  it('explains an end or refund held for execution verification without implying permanent denial', () => {
    expect(subscriptionRefusalKey(conflict('founding_execution_held'))).toBe('subscriptions.errors.conflict.founding_execution_held')
  })

  it('words a state conflict by its reason, and any other conflict in general terms', () => {
    expect(subscriptionRefusalKey(conflict('revision_changed'))).toBe('subscriptions.errors.conflict.revision_changed')
    expect(subscriptionRefusalKey(conflict('nothing_due'))).toBe('subscriptions.errors.conflict.nothing_due')
    expect(subscriptionRefusalKey(conflict('customer_has_live_subscription'))).toBe('subscriptions.errors.conflict.customer_has_live_subscription')
    expect(subscriptionRefusalKey(conflict('illegal_transition'))).toBe('subscriptions.errors.conflict.other')
    expect(subscriptionRefusalKey(new ApiError(409, 'conflict', 'x'))).toBe('subscriptions.errors.conflict.other')
  })

  it('words a bad value by its reason when the reason says more than the field, else by its field', () => {
    expect(subscriptionRefusalKey(new ApiError(422, 'invalid', 'x', 'cycle', { reason: 'unchanged' }))).toBe('subscriptions.errors.invalid.unchanged')
    expect(subscriptionRefusalKey(new ApiError(422, 'invalid', 'x', 'lines', { reason: 'product_code_missing' }))).toBe('subscriptions.errors.invalid.product_code_missing')
    expect(subscriptionRefusalKey(new ApiError(422, 'invalid', 'x', 'admin_login'))).toBe('subscriptions.errors.field.admin_login')
    expect(subscriptionRefusalKey(new ApiError(422, 'invalid', 'x', 'workspace_slug'))).toBe('subscriptions.errors.field.workspace_slug')
    expect(subscriptionRefusalKey(new ApiError(422, 'invalid', 'x', 'something_else'))).toBeNull()
  })

  it('words a refused right, a missing feature and a missing record', () => {
    expect(subscriptionRefusalKey(new ApiError(403, 'forbidden', 'x'))).toBe('subscriptions.errors.forbidden')
    expect(subscriptionRefusalKey(new ApiError(403, 'feature_not_included', 'x'))).toBe('subscriptions.errors.featureNotIncluded')
    expect(subscriptionRefusalKey(new ApiError(404, 'not_found', 'x'))).toBe('subscriptions.errors.notFound')
  })

  it('leaves any other failure to the generic message', () => {
    expect(subscriptionRefusalKey(new ApiError(503, 'unavailable', 'x'))).toBeNull()
    expect(subscriptionRefusalKey(null)).toBeNull()
  })
})

describe('subscriptionChangedPeriod', () => {
  it('reads the period the server reports, only from a period_changed conflict', () => {
    const named = { requested_period_start: '2026-12-01', requested_period_end: '2026-12-31' }
    const nothingDue = new ApiError(409, 'conflict', 'x', undefined, { reason: 'nothing_due', ...named, period_start: null, period_end: null })
    expect(subscriptionSettleRefusal(nothingDue)).toMatchObject(named)
    expect(subscriptionChangedPeriod(nothingDue)).toBeNull()
    expect(subscriptionSettleRefusal(conflict('nothing_due'))).toBeNull()
    const changed = new ApiError(409, 'conflict', 'x', undefined, { reason: 'period_changed', ...named, period_start: '2027-01-01', period_end: '2027-01-31' })
    expect(subscriptionRefusalKey(changed)).toBe('subscriptions.errors.conflict.period_changed')
    expect(subscriptionChangedPeriod(changed)).toEqual({ period_start: '2027-01-01', period_end: '2027-01-31' })
    expect(subscriptionChangedPeriod(conflict('nothing_due'))).toBeNull()
    expect(subscriptionChangedPeriod(null)).toBeNull()
    const nameless = new ApiError(409, 'conflict', 'x', undefined, { reason: 'period_changed', ...named, period_start: null, period_end: null })
    for (const empty of [conflict('period_changed'), nameless]) {
      expect(subscriptionChangedPeriod(empty)).toBeNull()
      expect(subscriptionRefusalKey(empty)).toBe('subscriptions.errors.conflict.other')
    }
  })
})

describe('subscriptionFormField', () => {
  it('names the field of a 422 only, and only a field of this application', () => {
    expect(subscriptionFormField(new ApiError(422, 'invalid', 'x', 'customer_id'))).toBe('customer_id')
    expect(subscriptionFormField(new ApiError(422, 'invalid', 'x', 'nothing'))).toBeNull()
    expect(subscriptionFormField(new ApiError(409, 'conflict', 'x', 'customer_id'))).toBeNull()
    expect(subscriptionFormField(undefined)).toBeNull()
  })
})
