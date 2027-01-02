import { describe, expect, it } from 'vitest'
import { PLATFORM_SUBSCRIPTION_MAX_RELEASES, platformSubscriptionApplicationSchema, platformSubscriptionStateInputSchema, platformSubscriptionStateSchema } from '../platform/read/subscriptions.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const unbound = {
  subscription_id: 41, revision: 1, status: 'active', hold: { reason: 'unbound', refusal: null, held_since: at }, source: null, workspace: null, entitlement: null, applied: null, usage: null,
  mapping_available: true, product_lines: [{ product_code: 'APP-CRM', quantity: 1, kind: 'app', application: 'crm' }],
  module_catalog: { catalog_release_id: id, catalog_version: 'v1', applications: [{ id: 'crm', name_ar: 'إدارة العملاء', name_en: 'CRM', modules: [{ key: 'crm.leads.enabled', parent: 'crm.enabled', requires: [] }], limits: [] }] },
  releases: [], releases_total: 0, first_applied_at: null,
}
const workspace = {
  id, name: 'Acme', commercial_mode: 'saas', hosting_model: 'shared_managed', inventory_target: 'shared-a', catalog_version: null, catalog_tier: null,
  status: 'active', desired_policy: null, observed_policy: null, policy_revision: null, health_checked_at: null, operations_enabled: true, created_at: at, customer_id: null, host: 'acme.example.test',
}
const bound = {
  ...unbound, hold: null, source: 'billing_source', workspace, entitlement: { status: 'active', suspension_reason: null },
  applied: { release_id: id, applied_at: at, features: { 'crm.enabled': true, 'users.limit': 5, 'storage.limit_mb': null } },
  usage: { observed_at: at, metrics: { 'users.limit': 2, attachment_bytes: 10 } },
  releases: [{ release_id: id, source: 'billing_source', created_at: at, applied_at: at }], releases_total: 1, first_applied_at: at,
}

describe('platform read contracts: subscriptions', () => {
  it('takes no input', () => {
    expect(platformSubscriptionStateInputSchema.safeParse({}).success).toBe(true)
    expect(platformSubscriptionStateInputSchema.safeParse({ extra: 1 }).success).toBe(false)
  })
  it('accepts a subscription with and without a bound workspace', () => {
    for (const value of [unbound, bound, { ...bound, hold: { reason: 'delivery_failed', refusal: 'downgrade_below_usage', held_since: at } }]) expect(platformSubscriptionStateSchema.safeParse(value).error).toBeUndefined()
  })
  it('requires the limit keys of each application, as policy keys', () => {
    const application = { id: 'inbox', name_ar: 'الوارد', name_en: 'Inbox', modules: [] }
    expect(platformSubscriptionApplicationSchema.safeParse({ ...application, limits: ['inbox.channels'] }).success).toBe(true)
    for (const bad of [application, { ...application, limits: ['Bad Key'] }]) expect(platformSubscriptionApplicationSchema.safeParse(bad).success).toBe(false)
  })
  it('caps the listed releases and takes a larger total', () => {
    const releases = (count: number) => ({ ...bound, releases: Array.from({ length: count }, () => bound.releases[0]), releases_total: 40 })
    expect(platformSubscriptionStateSchema.safeParse(releases(PLATFORM_SUBSCRIPTION_MAX_RELEASES)).success).toBe(true)
    expect(platformSubscriptionStateSchema.safeParse(releases(PLATFORM_SUBSCRIPTION_MAX_RELEASES + 1)).success).toBe(false)
  })
  it('refuses an extra key, anywhere the snapshot could leak into, and an unknown hold, source or usage value', () => {
    for (const bad of [
      { ...bound, snapshot: {} }, { ...bound, workspace: { ...workspace, database_name: 'x' } },
      { ...bound, product_lines: [{ ...unbound.product_lines[0], free_until: null }] },
      { ...bound, hold: { reason: 'other', refusal: null, held_since: at } }, { ...bound, hold: { reason: 'delivery_failed', refusal: 'effect_timeout', held_since: at } }, { ...bound, source: 'console' },
      { ...bound, usage: { observed_at: at, metrics: { 'users.limit': -1 } } },
    ]) expect(platformSubscriptionStateSchema.safeParse(bad).success).toBe(false)
  })
})
