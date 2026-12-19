import { describe, expect, it } from 'vitest'
import { canRequestChange, isRootCompanySession, sessionCustomerCapabilities } from '../customerCapabilities'

describe('the company kind of a session', () => {
  it('takes only an explicit is_root_company: true as the root company', () => {
    expect(isRootCompanySession({ is_root_company: true })).toBe(true)
    expect(isRootCompanySession({ is_root_company: false })).toBe(false)
    // The `/me` contract defaults the flag to false: a session that never states it is a branch.
    expect(isRootCompanySession({})).toBe(false)
    expect(isRootCompanySession(null)).toBe(false)
    expect(isRootCompanySession(undefined)).toBe(false)
  })
})

describe('the commercial capabilities of a session', () => {
  const admin = { capabilities: ['settings.branding.manage', 'settings.company.vat.manage'] }

  it('keeps every write for the root company and the reads and branch quoting elsewhere', () => {
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: true })).toEqual(['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read', 'tenant.delete'])
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: false })).toEqual(['subscription.read', 'branches.manage', 'billing.read'])
    expect(sessionCustomerCapabilities(admin)).toEqual(['subscription.read', 'branches.manage', 'billing.read'])
  })

  it('gives a settings reader the plan read only, and a read-only account no write', () => {
    expect(sessionCustomerCapabilities({ capabilities: ['access.users.read'], is_root_company: true })).toEqual(['subscription.read'])
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: true, read_only: true })).toEqual(['subscription.read', 'billing.read'])
  })
})

describe('who may ask the sales team for a change', () => {
  const admin = { capabilities: ['settings.branding.manage'], is_root_company: true }

  it('is the root company subscription manager, whatever the state of the account', () => {
    expect(canRequestChange(admin)).toBe(true)
    // A trial that ended, an unpaid invoice and a cancelled subscription make the account read-only; the request is its way back to sales.
    expect(canRequestChange({ ...admin, read_only: true })).toBe(true)
    expect(canRequestChange({ ...admin, platform: { read_only: true } })).toBe(true)
    expect(sessionCustomerCapabilities({ ...admin, read_only: true })).not.toContain('subscription.manage')
  })

  it('is nobody else', () => {
    expect(canRequestChange({ ...admin, is_root_company: false })).toBe(false)
    expect(canRequestChange({ capabilities: ['access.users.read'], is_root_company: true })).toBe(false)
    expect(canRequestChange({ capabilities: [], is_root_company: true })).toBe(false)
    expect(canRequestChange(null)).toBe(false)
  })
})
