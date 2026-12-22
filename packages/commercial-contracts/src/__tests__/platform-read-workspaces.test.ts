import { describe, expect, it } from 'vitest'
import { PLATFORM_READ_PAGE_SIZE, platformListSchema, platformPageInputSchema } from '../platform/read/common.js'
import { platformDemoListSchema, platformDemoSchema } from '../platform/read/demos.js'
import { platformWorkspaceListInputSchema, platformWorkspaceListSchema, platformWorkspaceSchema, platformWorkspaceStateInputSchema, platformWorkspaceStateSchema } from '../platform/read/workspaces.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const workspace = {
  id, name: 'Acme', commercial_mode: 'saas', hosting_model: 'shared_managed', inventory_target: 'shared-a', catalog_version: null, catalog_tier: null,
  status: 'active', desired_policy: { 'crm.enabled': true }, observed_policy: null, policy_revision: 3, health_checked_at: at, operations_enabled: true, created_at: at, customer_id: null,
}
const operation = {
  id, workspace_id: id, workspace_name: 'Acme', customer_id: null, type: 'health', status: 'failed', stage: 'queued', request_id: id, reason: 'check',
  source: 'legacy', created_at: at, updated_at: at, last_event_at: null,
}
const demo = { slug: 'demo-0123456789ab', workspace_id: id, state: 'active', created_at: at, expires_at: at, extended_count: 0, lead_id: 7 }

describe('platform read contracts: common', () => {
  it('defaults the page and refuses an unknown key or a page out of range', () => {
    expect(platformPageInputSchema.parse({})).toEqual({ page: 1 })
    expect(platformPageInputSchema.safeParse({ page: 0 }).success).toBe(false)
    expect(platformPageInputSchema.safeParse({ page: 10_001 }).success).toBe(false)
    expect(platformPageInputSchema.safeParse({ page: 1, extra: 1 }).success).toBe(false)
  })
  it('caps a list at one page and refuses an extra key', () => {
    const list = platformListSchema(platformDemoSchema)
    const valid = { items: [demo], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }
    expect(list.safeParse(valid).success).toBe(true)
    expect(list.safeParse({ ...valid, extra: 1 }).success).toBe(false)
    expect(list.safeParse({ ...valid, items: Array.from({ length: PLATFORM_READ_PAGE_SIZE + 1 }, () => demo) }).success).toBe(false)
  })
})

describe('platform read contracts: workspaces', () => {
  it('accepts a workspace and refuses an extra key', () => {
    expect(platformWorkspaceSchema.safeParse(workspace).success).toBe(true)
    expect(platformWorkspaceSchema.safeParse({ ...workspace, extra: 1 }).success).toBe(false)
  })
  it('types the policies and the inventory target', () => {
    const policies = { 'crm.enabled': true, 'crm.users.limit': 5, 'crm.extra': null }
    expect(platformWorkspaceSchema.safeParse({ ...workspace, desired_policy: policies, observed_policy: policies }).success).toBe(true)
    for (const bad of [{ 'Not A Key': true }, { 'crm.enabled': 'yes' }, { 'crm.enabled': -1 }, { 'crm.enabled': 1.5 }, { 'crm.enabled': { nested: true } }]) {
      expect(platformWorkspaceSchema.safeParse({ ...workspace, desired_policy: bad }).success, JSON.stringify(bad)).toBe(false)
      expect(platformWorkspaceSchema.safeParse({ ...workspace, observed_policy: bad }).success, JSON.stringify(bad)).toBe(false)
    }
    for (const bad of ['Shared A', '1shared', '', 'a'.repeat(65)]) expect(platformWorkspaceSchema.safeParse({ ...workspace, inventory_target: bad }).success, bad).toBe(false)
  })
  it('accepts a list and refuses an extra key in an item', () => {
    const valid = { items: [workspace], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }
    expect(platformWorkspaceListSchema.safeParse(valid).success).toBe(true)
    expect(platformWorkspaceListSchema.safeParse({ ...valid, items: [{ ...workspace, extra: 1 }] }).success).toBe(false)
  })
  it('accepts the state and refuses an extra key, in the record or in its parts', () => {
    const valid = { ...workspace, available_operations: ['health'], provisioning: { job_id: null, status: 'active', stage: 'active', error_code: null }, recent_operations: [operation] }
    expect(platformWorkspaceStateSchema.safeParse(valid).success).toBe(true)
    expect(platformWorkspaceStateSchema.safeParse({ ...valid, extra: 1 }).success).toBe(false)
    expect(platformWorkspaceStateSchema.safeParse({ ...valid, provisioning: { ...valid.provisioning, host: 'h' } }).success).toBe(false)
    expect(platformWorkspaceStateSchema.safeParse({ ...valid, recent_operations: [{ ...operation, result: {} }] }).success).toBe(false)
  })
  it('checks the list input', () => {
    expect(platformWorkspaceListInputSchema.parse({ q: ' acme ', mode: 'saas' })).toEqual({ page: 1, q: 'acme', mode: 'saas' })
    expect(platformWorkspaceListInputSchema.safeParse({ q: '   ' }).success).toBe(false)
    expect(platformWorkspaceListInputSchema.safeParse({ q: 'x'.repeat(101) }).success).toBe(false)
    expect(platformWorkspaceListInputSchema.safeParse({ mode: 'other' }).success).toBe(false)
    expect(platformWorkspaceListInputSchema.safeParse({ extra: 1 }).success).toBe(false)
    expect(platformWorkspaceStateInputSchema.safeParse({ extra: 1 }).success).toBe(false)
  })
})

describe('platform read contracts: demos', () => {
  it('accepts the empty answer with its note and refuses an extra key or another note', () => {
    const valid = { items: [], total: 0, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, note: 'demo_workspaces_not_built' }
    expect(platformDemoListSchema.safeParse(valid).success).toBe(true)
    expect(platformDemoListSchema.safeParse({ ...valid, extra: 1 }).success).toBe(false)
    expect(platformDemoListSchema.safeParse({ ...valid, note: 'other' }).success).toBe(false)
  })
  it('refuses an extra key in a demo item', () => {
    expect(platformDemoSchema.safeParse(demo).success).toBe(true)
    expect(platformDemoSchema.safeParse({ ...demo, extra: 1 }).success).toBe(false)
  })
})
