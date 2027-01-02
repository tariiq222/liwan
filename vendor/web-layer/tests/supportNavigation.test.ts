import { describe, expect, it } from 'vitest'
import { customerSupportWorkspace, supportVisitAccess } from '../app/utils/supportNavigation'

const id = '11111111-2222-4333-8444-555555555555'
const workspace = { id, status: 'active', commercial_mode: 'saas', hosting_model: 'shared_managed', operations_enabled: true, host: 'customer.example.test' } as const
const customer = { id: 7, active: true, erased: false }
const subscription = { id: 19, revision: 3, status: 'active', customer: { id: 7 } } as const
const state = { subscription_id: 19, revision: 3, status: 'active', entitlement: { status: 'active' }, workspace, mapping_available: false } as const

describe('customer support workspace binding', () => {
  it('uses the current authoritative workspace binding even without a product-code map', () => {
    expect(customerSupportWorkspace(customer, subscription, state)).toEqual(workspace)
  })
  it('rejects another customer, subscription, revision and stale lifecycle state', () => {
    expect(customerSupportWorkspace({ ...customer, id: 8 }, subscription, state)).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, { ...state, subscription_id: 20 })).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, { ...state, revision: 2 })).toBeNull()
    expect(customerSupportWorkspace(customer, { ...subscription, status: 'ended' }, state)).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, { ...state, status: 'suspended' })).toBeNull()
    expect(customerSupportWorkspace({ ...customer, active: false }, subscription, state)).toBeNull()
    expect(customerSupportWorkspace({ ...customer, erased: true }, subscription, state)).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, { ...state, entitlement: { status: 'suspended' } })).toBeNull()
  })
  it('does not fabricate a workspace from a product map or a subscription URL', () => {
    expect(customerSupportWorkspace(customer, subscription, { ...state, workspace: null, mapping_available: true })).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, null)).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, { ...state, workspace: { ...workspace, host: null } })).toBeNull()
    expect(customerSupportWorkspace(customer, subscription, { ...state, workspace: { ...workspace, host: 'https://other.example/path' } })).toBeNull()
  })
})
describe('support visit navigation', () => {
  const context = { workspace, current: true, canRead: true, canEnter: true, expectedWorkspaceId: id }
  it('links only to the existing local support page', () => {
    expect(supportVisitAccess(context)).toEqual({ to: '/platform-center/workspaces/support/11111111-2222-4333-8444-555555555555', reason: null })
  })
  it('distinguishes missing grants from an unverified or unavailable workspace', () => {
    for (const permission of [{ canRead: false }, { canEnter: false }]) expect(supportVisitAccess({ ...context, ...permission })).toEqual({ to: null, reason: 'permission' })
    for (const value of [{ current: false }, { workspace: null }, { expectedWorkspaceId: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee' }]) expect(supportVisitAccess({ ...context, ...value })).toEqual({ to: null, reason: 'unavailable' })
  })
  it('does not link to disabled, retired, hosted elsewhere or malformed workspaces', () => {
    for (const value of [{ id: '42' }, { status: 'deleted' }, { status: 'provisioning' }, { operations_enabled: false }, { commercial_mode: 'non_saas' }, { hosting_model: 'dedicated_managed' }]) expect(supportVisitAccess({ ...context, expectedWorkspaceId: undefined, workspace: { ...workspace, ...value } }).to).toBeNull()
  })
})
