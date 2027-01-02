import { describe, expect, it } from 'vitest'
import { deriveCustomerCapabilities, isRootCompanySession, isVendorSupportSession, maySendTeamRequest, sessionCustomerCapabilities } from '../customerCapabilities'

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
  const admin = { capabilities: ['settings.subscription.manage', 'settings.company.vat.manage'] }

  it('keeps every write for the root company and the reads and branch quoting elsewhere', () => {
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: true })).toEqual(['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read', 'tenant.delete'])
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: false })).toEqual(['subscription.read', 'branches.manage', 'billing.read'])
    expect(sessionCustomerCapabilities(admin)).toEqual(['subscription.read', 'branches.manage', 'billing.read'])
  })

  it('gives a demo workspace none, whoever is signed in', () => {
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: true, platform: { is_demo: true } })).toEqual([])
  })

  it('gives a settings reader the plan read only, and a read-only account no write', () => {
    expect(sessionCustomerCapabilities({ capabilities: ['access.users.read'], is_root_company: true })).toEqual(['subscription.read'])
    expect(sessionCustomerCapabilities({ ...admin, is_root_company: true, read_only: true })).toEqual(['subscription.read', 'billing.read'])
  })
})

describe('the capability that manages the subscription', () => {
  const derive = (capabilities: string[]) => deriveCustomerCapabilities({ role: 'employee', capabilities })

  it('derives nothing for a branding-only session, and none from access.roles.manage', () => {
    expect(derive(['settings.branding.manage'])).toEqual([])
    expect(derive(['access.roles.manage'])).toEqual([])
  })

  it('derives the four capabilities from settings.subscription.manage', () => {
    expect(derive(['settings.subscription.manage'])).toEqual(['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read'])
  })

  it('adds tenant.delete only together with the VAT capability', () => {
    expect(derive(['settings.subscription.manage', 'settings.company.vat.manage'])).toContain('tenant.delete')
    expect(derive(['settings.subscription.manage'])).not.toContain('tenant.delete')
    expect(derive(['settings.company.vat.manage'])).toEqual([])
    expect(derive(['settings.branding.manage', 'settings.company.vat.manage'])).toEqual([])
  })

  it('still gives a settings reader subscription.read', () => {
    expect(derive(['access.users.read'])).toEqual(['subscription.read'])
  })
})

describe('the vendor support session', () => {
  const everything = ['settings.branding.manage', 'access.roles.manage', 'access.users.read', 'settings.company.vat.manage', 'settings.subscription.manage']

  it('is known by the role the server states, and by nothing else', () => {
    expect(isVendorSupportSession({ role: 'vendor' })).toBe(true)
    for (const session of [{ role: 'admin' }, { role: 'employee' }, {}, null, undefined]) expect(isVendorSupportSession(session)).toBe(false)
  })

  it('reads the subscription and its billing at most, whatever it holds and wherever it works', () => {
    expect(deriveCustomerCapabilities({ role: 'vendor', capabilities: everything })).toEqual(['subscription.read', 'billing.read'])
    expect(deriveCustomerCapabilities({ role: 'vendor', capabilities: ['access.users.read'] })).toEqual(['subscription.read'])
    expect(deriveCustomerCapabilities({ role: 'vendor', capabilities: ['pmo.tasks.read'] })).toEqual([])
    for (const is_root_company of [true, false]) {
      expect(sessionCustomerCapabilities({ role: 'vendor', capabilities: everything, is_root_company })).toEqual(['subscription.read', 'billing.read'])
    }
  })

  it('leaves a customer role with the same capabilities as it was', () => {
    for (const role of ['admin', 'employee']) {
      expect(sessionCustomerCapabilities({ role, capabilities: ['settings.subscription.manage'], is_root_company: true })).toEqual(['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read'])
      expect(sessionCustomerCapabilities({ role, capabilities: everything, is_root_company: true })).toContain('tenant.delete')
    }
  })
})

describe('the requests a session may send to the Liwan team', () => {
  const manager = { role: 'employee', capabilities: ['settings.subscription.manage'], is_root_company: true }
  const allowed = (session: Parameters<typeof maySendTeamRequest>[1]) =>
    (['feedback', 'issue', 'app_trial', 'subscription_change', 'subscription_cancel'] as const).filter(kind => maySendTeamRequest(kind, session))

  it.each([
    ['a manager of the root company', manager, ['feedback', 'issue', 'app_trial', 'subscription_change', 'subscription_cancel']],
    ['a manager in a branch', { ...manager, is_root_company: false }, ['feedback', 'issue', 'app_trial']],
    ['a plain employee', { role: 'employee', capabilities: [] }, ['feedback', 'issue', 'app_trial']],
    ['a read-only manager', { ...manager, read_only: true }, ['feedback', 'issue']],
    ['vendor support', { ...manager, role: 'vendor' }, ['feedback', 'issue']],
  ])('%s', (_who, session, kinds) => {
    expect(allowed(session)).toEqual(kinds)
  })
})
