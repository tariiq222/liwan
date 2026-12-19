import { describe, expect, it } from 'vitest'
import { canReachPath } from '../../../utils/accessPolicy'
import { useNav, visibleSettingsPages } from '../../../composables/nav/shellModules'
import { hrSectionOf } from '../routes'

// Expense claims open to everyone who works with them (the claimant, an approver, a poster, a configurer); custody to its
// manager and to the employee who holds one; the policy card only to the configurer. Each needs its sub-feature on.
const FEATURES = ['hr.enabled', 'hr.expenses', 'hr.custody']
const identity = (capabilities: string[], features = FEATURES) => ({ capabilities, platform: { readable_features: features, writable_features: features } })
const hrParts = (id: ReturnType<typeof identity>) => visibleSettingsPages(id).find(({ page }) => page.id === 'hr')?.parts.map(part => part.id) ?? []
const navTargets = (id: ReturnType<typeof identity>) => useNav(id).map(item => item.to)

describe('expense claim routes', () => {
  it('open to the claimant, an approver, a poster and a configurer', () => {
    for (const capability of ['hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.expenses.config']) {
      const reader = identity([capability])
      expect(canReachPath(reader, '/hr/expenses')).toBe(true)
      expect(canReachPath(reader, '/hr/expenses/7')).toBe(true)
      expect(navTargets(reader)).toContain('/hr/expenses')
    }
  })

  it('create a claim only for a submitter', () => {
    expect(canReachPath(identity(['hr.expenses.submit']), '/hr/expenses/new')).toBe(true)
    expect(canReachPath(identity(['hr.expenses.approve']), '/hr/expenses/new')).toBe(false)
  })

  it('stay closed without a claims capability or with the hr.expenses sub-feature off', () => {
    expect(canReachPath(identity(['hr.employees.read']), '/hr/expenses')).toBe(false)
    expect(navTargets(identity(['hr.employees.read']))).not.toContain('/hr/expenses')
    expect(canReachPath(identity(['hr.expenses.submit'], ['hr.enabled']), '/hr/expenses')).toBe(false)
  })
})

describe('custody routes', () => {
  it('open to the custody manager and to a submitter who holds one, and create only for the manager', () => {
    expect(canReachPath(identity(['hr.custody.manage']), '/hr/custody/3')).toBe(true)
    expect(canReachPath(identity(['hr.expenses.submit']), '/hr/custody')).toBe(true)
    expect(canReachPath(identity(['hr.expenses.submit']), '/hr/custody/new')).toBe(false)
    expect(canReachPath(identity(['hr.custody.manage']), '/hr/custody/new')).toBe(true)
  })

  it('stay closed when the hr.custody sub-feature is off', () => {
    expect(canReachPath(identity(['hr.custody.manage'], ['hr.enabled', 'hr.expenses']), '/hr/custody')).toBe(false)
  })
})

describe('expense policy card', () => {
  it('opens only to the configurer, with the hr.expenses sub-feature on', () => {
    expect(hrParts(identity(['hr.expenses.config']))).toEqual(['expenses'])
    expect(hrParts(identity(['hr.expenses.approve']))).toEqual([])
    expect(hrParts(identity(['hr.expenses.config'], ['hr.enabled']))).toEqual([])
  })
})

describe('the expenses sidebar section', () => {
  it('holds claims and custody pages, and nothing else in /hr', () => {
    expect(hrSectionOf('/hr/expenses')).toBe('expenses')
    expect(hrSectionOf('/hr/expenses/4?returnTo=%2Fhr%2Fexpenses')).toBe('expenses')
    expect(hrSectionOf('/hr/custody/new')).toBe('expenses')
    expect(hrSectionOf('/hr/payroll')).toBe('pay')
    expect(hrSectionOf('/hr/expensesx')).toBe('people')
  })
})
