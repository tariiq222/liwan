import { describe, expect, it } from 'vitest'
import { activeManifests } from '../../modules/manifests'
import { appRootFallback, canReach, canReachPath, hasCapability, firstAllowedPath, isNavPathActive, mayDecide, requiredCapabilityForPath, requiredFeatureForPath, postLoginPath, planDenialCode } from '../accessPolicy'

describe('access policy navigation', () => {
  it('closes administrative and identity pages in a demo while preserving business pages', () => {
    const identity = { capabilities: ['settings.branding.manage', 'access.users.read', 'pmo.settings.manage', 'pmo.projects.read', 'pmo.projects.create'], platform: { is_demo: true, readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] } }
    for (const path of ['/settings', '/settings/company', '/settings/team/users', '/settings/apps/projects', '/account/settings', '/account/mobile', '/SETTINGS/team/users/', '/ACCOUNT/Settings?next=1']) {
      expect(canReachPath(identity, path), path).toBe(false)
    }
    for (const path of ['/', '/account', '/projects', '/projects/new']) expect(canReachPath(identity, path), path).toBe(true)
    expect(canReach(identity, 'pmo.settings.manage', '/settings/apps/projects')).toBe(false)
    expect(canReachPath({ ...identity, platform: { ...identity.platform, is_demo: false } }, '/settings/apps/projects')).toBe(true)
  })

  it('keeps SaaS settings access bound to each identity when requests interleave', async () => {
    const saas = { capabilities: ['mail.domain.manage'], customerCommercialEnabled: true, commercial: { mode: 'saas' as const } }
    const dedicated = { ...saas, customerCommercialEnabled: false }
    const denied = { ...saas, capabilities: [] }
    const check = async (identity: typeof saas, expected: boolean) => {
      await Promise.resolve()
      expect(canReachPath(identity, '/settings/messaging')).toBe(expected)
      expect(postLoginPath(identity, '/settings/messaging')).toBe(expected ? '/settings/messaging' : '/')
      expect(firstAllowedPath(identity)).toBe(expected ? '/settings/messaging' : '/account')
      expect(canReachPath(identity, '/settings/team/users')).toBe(false)
    }
    await Promise.all([check(saas, true), check(dedicated, false), check(denied, false), check(saas, true)])
  })
  it('offers the SaaS-only mail part to no non_saas tenant of a commercial deployment', () => {
    const tenant = { capabilities: ['mail.domain.manage'], customerCommercialEnabled: true, commercial: { mode: 'non_saas' as const } }
    expect(canReachPath(tenant, '/settings/messaging')).toBe(false)
    expect(firstAllowedPath(tenant)).toBe('/account')
  })
  it('fails closed for legacy role names without server capabilities', () => {
    expect(hasCapability({ role: 'admin' }, 'access.users.read')).toBe(false)
    expect(hasCapability(null, 'hr.employees.read')).toBe(false)
  })
  it('lets everyone but the vendor support account decide', () => {
    expect(mayDecide({ role: 'vendor', capabilities: ['hr.leave.manage'] })).toBe(false)
    expect(mayDecide({ role: 'admin' })).toBe(true)
    expect(mayDecide({ role: 'employee' })).toBe(true)
  })
  it('opens the bell for a project reader without tasks.read (charter rows are delivered on projects.read)', () => {
    expect(hasCapability({ capabilities: ['pmo.projects.read'] }, 'liwan.notifications')).toBe(true)
    expect(hasCapability({ capabilities: ['hr.employees.read'] }, 'liwan.notifications')).toBe(true)
    expect(hasCapability({ capabilities: ['documents.items.read'] }, 'liwan.notifications')).toBe(false)
  })
  it('opens the bell for tenant administrators (platform storage warning) and AI settings managers only', () => {
    expect(hasCapability({ capabilities: ['settings.subscription.manage'] }, 'liwan.notifications')).toBe(true)
    expect(hasCapability({ capabilities: ['settings.branding.manage'] }, 'liwan.notifications')).toBe(false)
    expect(hasCapability({ capabilities: ['access.roles.manage'] }, 'liwan.notifications')).toBe(false)
    expect(hasCapability({ capabilities: ['ai.settings.manage'] }, 'liwan.notifications')).toBe(true)
    expect(hasCapability({ capabilities: ['access.users.read'] }, 'liwan.notifications')).toBe(false)
  })
  it('checks the named capability without elevating other domains', () => {
    const hr = { capabilities: ['hr.employees.read', 'hr.employees.manage'] }
    expect(hasCapability(hr, 'hr.employees.manage')).toBe(true)
    expect(hasCapability(hr, 'access.users.grant')).toBe(false)
  })
  it('chooses an accessible home and has an account-only fallback', () => {
    expect(firstAllowedPath({ capabilities: ['meetings.read'] })).toBe('/meetings')
    expect(firstAllowedPath({ capabilities: ['pmo.projects.read', 'pmo.tasks.read'] })).toBe('/projects/dashboard')
    expect(firstAllowedPath({ capabilities: ['pmo.projects.read'] })).toBe('/projects/dashboard')
    expect(firstAllowedPath({ capabilities: ['pmo.tasks.read'] })).toBe('/tasks')
    expect(firstAllowedPath({ capabilities: ['tasks.tasks.read'] })).toBe('/work')
    expect(firstAllowedPath({ capabilities: ['hr.employees.read'] })).toBe('/hr')
    expect(firstAllowedPath({ capabilities: ['access.users.read'] })).toBe('/settings/team/users')
    expect(firstAllowedPath({ capabilities: [] })).toBe('/account')
    expect(requiredCapabilityForPath('/projects/dashboard')).toBe('pmo.projects.read')
    expect(isNavPathActive('/projects/dashboard', '/projects')).toBe(false)
    expect(postLoginPath({ capabilities: ['pmo.projects.read', 'pmo.tasks.read'] }, undefined)).toBe('/')
  })
  it('returns to «مهامي» (with its tab) for a task reader and to «خدماتي» for anyone signed in', () => {
    const taskReader = { capabilities: ['tasks.tasks.read'], platform: { readable_features: ['tasks.enabled'], writable_features: ['tasks.enabled'] } }
    expect(postLoginPath(taskReader, '/work?tab=decide')).toBe('/work?tab=decide')
    expect(postLoginPath({ capabilities: [] }, '/work?tab=decide')).toBe('/')
    expect(postLoginPath({ capabilities: [] }, '/account')).toBe('/account')
  })
  it('opens the shared inbox for task or meeting readers without granting the other domain', () => {
    const meetingReader = { capabilities: ['meetings.read'] }
    const taskReader = { capabilities: ['pmo.tasks.read'] }
    expect(postLoginPath(meetingReader, '/notifications')).toBe('/notifications')
    expect(postLoginPath(taskReader, '/notifications')).toBe('/notifications')
    expect(postLoginPath({ capabilities: [] }, '/notifications')).toBe('/')
    expect(postLoginPath({ role: 'admin' }, '/notifications')).toBe('/account')
    expect(postLoginPath(meetingReader, '/tasks?scope=archived')).toBe('/')
    expect(postLoginPath(taskReader, '/meetings')).toBe('/')
  })
  it('honors only local, accessible post-login destinations', () => {
    const admin = { capabilities: ['access.users.read'] }
    expect(postLoginPath(admin, undefined)).toBe('/')
    expect(postLoginPath(admin, '/tasks')).toBe('/')
    expect(postLoginPath(admin, '/settings/team/users?q=ali')).toBe('/settings/team/users?q=ali')
    expect(postLoginPath(admin, '/settings/team/users/new')).toBe('/')
    expect(postLoginPath(admin, '//example.test')).toBe('/')
    expect(postLoginPath(admin, '/login')).toBe('/')
    expect(postLoginPath({ capabilities: [] }, '/account')).toBe('/account')
    expect(postLoginPath({ capabilities: [] }, '/settings/appearance')).toBe('/')
    expect(postLoginPath({ capabilities: [] }, '/settings/company')).toBe('/')
  })
  it('lands on / for a forbidden next while the identity is not loaded yet', () => {
    expect(postLoginPath(null, '/finance/partners')).toBe('/')
    expect(postLoginPath(undefined, undefined)).toBe('/')
  })
  it('sends a user to a settings page when any of its cards is theirs, not only the first', () => {
    expect(postLoginPath({ capabilities: ['settings.branding.manage'] }, '/settings/company')).toBe('/settings/company')
    expect(postLoginPath({ capabilities: ['settings.maintenance.manage'] }, '/settings/system')).toBe('/settings/system')
    expect(postLoginPath({ capabilities: ['finance.analytic.read'] }, '/settings/apps/finance')).toBe('/settings/apps/finance')
    expect(postLoginPath({ capabilities: ['settings.maintenance.manage'] }, '/settings/company')).toBe('/')
  })
  it('does not activate the employee item for departments or documents', () => {
    expect(isNavPathActive('/hr/employees/7/edit', '/hr')).toBe(true)
    expect(isNavPathActive('/hr/departments/7', '/hr')).toBe(false)
    expect(isNavPathActive('/hr/documents', '/hr')).toBe(false)
    expect(isNavPathActive('/documents/2', '/documents')).toBe(true)
    expect(isNavPathActive('/documents/2', '/hr/departments')).toBe(false)
  })
  it('distinguishes route permissions and rejects unrelated prefix matches', () => {
    expect(requiredCapabilityForPath('/settings/team/users/new')).toBe('access.users.grant')
    expect(requiredCapabilityForPath('/settings/team/roles/4/edit')).toBe('access.roles.manage')
    expect(requiredCapabilityForPath('/settings/team/roles/4')).toBe('access.roles.read')
    expect(requiredCapabilityForPath('/hr/employees/2/edit')).toBe('hr.employees.manage')
    expect(requiredCapabilityForPath('/documents/7/edit')).toBe('documents.items.manage')
    expect(requiredCapabilityForPath('/documents/new')).toBe('documents.items.manage')
    expect(requiredCapabilityForPath('/tasks/new')).toBe('pmo.tasks.create')
    expect(requiredCapabilityForPath('/projects/7/tasks/new')).toBe('pmo.tasks.create')
    expect(requiredCapabilityForPath('/projects/new')).toBe('pmo.projects.create')
    expect(requiredCapabilityForPath('/meetings/calendar')).toBe('meetings.read')
    expect(requiredCapabilityForPath('/meetings/series/new')).toBe('meetings.create')
    expect(postLoginPath({ capabilities: ['meetings.read'] }, '/meetings/series/new')).toBe('/')
    expect(postLoginPath({ capabilities: ['meetings.read', 'meetings.create'] }, '/meetings/series/new')).toBe('/meetings/series/new')
    expect(isNavPathActive('/meetings/calendar', '/meetings')).toBe(false)
    expect(isNavPathActive('/meetings/calendar', '/meetings/calendar')).toBe(true)
    expect(requiredCapabilityForPath('/account')).toBe(null)
    expect(requiredCapabilityForPath('/settings/apps/projects')).toBe('pmo.settings.manage')
    expect(requiredCapabilityForPath('/settings/apps/projects/catalogs/types/new')).toBe('pmo.settings.manage')
    expect(isNavPathActive('/settings/apps/projects/catalogs/types', '/settings/apps/projects')).toBe(true)
    expect(isNavPathActive('/settings/team/users', '/settings')).toBe(false)
    expect(isNavPathActive('/settings', '/settings')).toBe(true)
  })
  it('opens a settings page to anyone who may see one of its cards, and gates its full pages separately', () => {
    expect(canReachPath({ capabilities: ['integrations.read'] }, '/settings/system')).toBe(false)
    expect(canReachPath({ capabilities: ['integrations.read'] }, '/settings/integrations')).toBe(true)
    expect(canReachPath({ capabilities: ['integrations.read'] }, '/settings/integrations/connections/4')).toBe(true)
    expect(canReachPath({ capabilities: ['integrations.read'] }, '/settings/integrations/new')).toBe(false)
    expect(canReachPath({ capabilities: ['integrations.manage'] }, '/settings/integrations/new')).toBe(true)
    expect(canReachPath({ capabilities: ['settings.maintenance.manage'] }, '/settings/system')).toBe(true)
    expect(canReachPath({ capabilities: ['access.users.read'] }, '/settings/system')).toBe(false)
    expect(canReachPath({ capabilities: ['pmo.settings.manage'] }, '/settings/apps/projects')).toBe(true)
    expect(canReachPath({ capabilities: ['finance.audit.read'] }, '/settings/apps/finance/audit')).toBe(true)
    expect(canReachPath({ capabilities: ['finance.audit.read'] }, '/settings/apps/finance')).toBe(true)
    expect(canReachPath({ capabilities: ['finance.invoices.read'] }, '/settings/apps/finance')).toBe(false)
    expect(canReachPath({ capabilities: ['access.roles.read'] }, '/settings/team')).toBe(true)
    expect(canReachPath({ capabilities: ['access.roles.read'] }, '/settings/team/users')).toBe(false)
    expect(requiredCapabilityForPath('/settings/system')).toBe('settings.maintenance.manage')
    expect(requiredCapabilityForPath('/settings/integrations')).toBe('integrations.read')
    expect(requiredCapabilityForPath('/settings/integrations/new')).toBe('integrations.manage')
    expect(firstAllowedPath({ capabilities: ['settings.maintenance.manage'] })).toBe('/settings/system')
    expect(firstAllowedPath({ capabilities: ['mail.templates.manage'] })).toBe('/settings/messaging')
    expect(canReachPath({ capabilities: ['mail.templates.manage'] }, '/settings/messaging')).toBe(true)
    expect(canReachPath({ capabilities: ['mail.templates.manage'] }, '/settings/messaging/templates/finance.payment_reminder')).toBe(true)
    expect(requiredCapabilityForPath('/settings/messaging/templates/finance.payment_reminder')).toBe('mail.templates.manage')
  })
  it('keeps /chat for internal LiwanOS identities and rejects portal or role-only objects', () => {
    const internal = { capabilities: ['access.users.read'] }
    const employee = { capabilities: ['pmo.tasks.read'] }
    expect(requiredCapabilityForPath('/chat')).toBe('liwan.internal')
    expect(requiredCapabilityForPath('/chat/new')).toBe('liwan.internal')
    expect(requiredCapabilityForPath('/chat/42')).toBe('liwan.internal')
    expect(requiredCapabilityForPath('/chat/42/info')).toBe('liwan.internal')
    expect(hasCapability(internal, 'liwan.internal')).toBe(true)
    expect(hasCapability(employee, 'liwan.internal')).toBe(true)
    expect(hasCapability({ role: 'portal' }, 'liwan.internal')).toBe(false)
    expect(hasCapability({ role: 'admin' }, 'liwan.internal')).toBe(false)
    expect(hasCapability(null, 'liwan.internal')).toBe(false)
    expect(postLoginPath(internal, '/chat')).toBe('/chat')
    expect(postLoginPath(employee, '/chat/42?q=ops&filter=unread')).toBe('/chat/42?q=ops&filter=unread')
    expect(postLoginPath(internal, '/chat/new')).toBe('/chat/new')
    expect(postLoginPath({ role: 'portal' }, '/chat')).toBe('/account')
    expect(postLoginPath({ capabilities: [] }, '/chat')).toBe('/chat')
    expect(isNavPathActive('/chat/42/info', '/chat')).toBe(true)
  })
  it('closes the chat routes, and only them, to the vendor support account', () => {
    const vendor = { role: 'vendor', capabilities: ['chat.settings.manage'] }
    for (const path of ['/chat', '/chat/new', '/chat/42', '/chat/42/info']) {
      expect(canReachPath(vendor, path), path).toBe(false)
      expect(canReachPath({ ...vendor, role: 'employee' }, path), path).toBe(true)
    }
    expect(postLoginPath(vendor, '/chat/42')).toBe('/')
    expect(canReachPath(vendor, '/settings/apps/chat')).toBe(true)
    expect(canReachPath(vendor, '/')).toBe(true)
  })
  it("reaches a newer application's capability through its own feature, without navigation", () => {
    const unregistered = (readable: string[], writable: string[]) => ({
      capabilities: ['zz_unregistered.orders.read', 'zz_unregistered.orders.write'],
      modules: ['liwan_zz_unregistered'],
      entitlements: { 'zz_unregistered.enabled': readable.includes('zz_unregistered.enabled') },
      platform: { readable_features: readable, writable_features: writable },
    })
    expect(canReach(unregistered(['zz_unregistered.enabled'], ['zz_unregistered.enabled']), 'zz_unregistered.orders.write')).toBe(true)
    expect(canReach(unregistered(['zz_unregistered.enabled'], []), 'zz_unregistered.orders.read')).toBe(true)
    expect(canReach(unregistered(['zz_unregistered.enabled'], []), 'zz_unregistered.orders.write')).toBe(false)
    expect(canReach(unregistered([], []), 'zz_unregistered.orders.read')).toBe(false)
    expect(canReach({ capabilities: ['zz_unregistered.orders.read'] }, 'zz_unregistered.orders.write')).toBe(false)
    // An application with no registered manifest has no nav entries or landing page (a manifest adds them): an unregistered-app-only user lands on /account.
    expect(firstAllowedPath(unregistered(['zz_unregistered.enabled'], ['zz_unregistered.enabled']))).toBe('/account')
    expect(requiredCapabilityForPath('/zz_unregistered/orders')).toBeNull()
  })
  describe('explicit feature on a route rule', () => {
    const hrTenant = (features: string[]) => ({
      capabilities: ['hr.employees.read', 'hr.assets.read'],
      platform: { readable_features: features, writable_features: features },
    })
    it('denies /account/assets when hr.assets is off, though hr.employees.read is held', () => {
      expect(requiredCapabilityForPath('/account/assets')).toBe('hr.employees.read')
      expect(requiredFeatureForPath('/account/assets')).toBe('hr.assets')
      expect(canReachPath(hrTenant(['hr.enabled']), '/account/assets')).toBe(false)
    })
    it('allows /account/assets when hr.assets is on, and ungated routes stay as before', () => {
      expect(canReachPath(hrTenant(['hr.enabled', 'hr.assets']), '/account/assets')).toBe(true)
      expect(requiredFeatureForPath('/hr')).toBeUndefined()
      expect(canReachPath(hrTenant(['hr.enabled']), '/hr')).toBe(true)
    })
    it('gates /account/warnings by hr.employees.read and the hr.warnings sub-feature', () => {
      expect(requiredCapabilityForPath('/account/warnings')).toBe('hr.employees.read')
      expect(requiredFeatureForPath('/account/warnings')).toBe('hr.warnings')
      expect(canReachPath(hrTenant(['hr.enabled']), '/account/warnings')).toBe(false)
      expect(canReachPath(hrTenant(['hr.enabled', 'hr.warnings']), '/account/warnings')).toBe(true)
    })
    it('gates /account/insurance by hr.employees.read and the hr.insurance sub-feature', () => {
      expect(requiredCapabilityForPath('/account/insurance')).toBe('hr.employees.read')
      expect(requiredFeatureForPath('/account/insurance')).toBe('hr.insurance')
      expect(canReachPath(hrTenant(['hr.enabled']), '/account/insurance')).toBe(false)
      expect(canReachPath(hrTenant(['hr.enabled', 'hr.insurance']), '/account/insurance')).toBe(true)
    })
    it('canReach adds the explicit feature to the capability gates only when given', () => {
      const off = hrTenant(['hr.enabled'])
      expect(canReach(off, 'hr.employees.read', '/account/assets')).toBe(true)
      expect(canReach(off, 'hr.employees.read', '/account/assets', 'hr.assets')).toBe(false)
      expect(canReach(hrTenant(['hr.enabled', 'hr.assets']), 'hr.employees.read', '/account/assets', 'hr.assets')).toBe(true)
    })
  })
})


describe('personal and HR management route boundaries', () => {
  it('lets leave readers open the record but keeps the HR list for approvers and managers', () => {
    const employee = { capabilities: ['hr.employees.read', 'hr.leave.read'] }
    expect(canReachPath(employee, '/account/leave')).toBe(true)
    expect(canReachPath(employee, '/hr/leave/7')).toBe(true)
    expect(canReachPath(employee, '/hr/leave')).toBe(false)
    expect(canReachPath(employee, '/hr/leave/')).toBe(false)
    for (const role of ['hr.leave.manage', 'hr.leave.approve']) {
      expect(canReachPath({ capabilities: [...employee.capabilities, role] }, '/hr/leave')).toBe(true)
    }
    expect(firstAllowedPath({ capabilities: ['hr.leave.read'] })).toBe('/account')
  })
  it('retains administrative read access in a read-only tenant without enabling a new own request', () => {
    const identity = { capabilities: ['hr.employees.read', 'hr.leave.read', 'hr.leave.manage', 'hr.leave.request'], platform: { readable_features: ['hr.enabled'], writable_features: [] } }
    expect(canReachPath(identity, '/hr/leave')).toBe(true)
    expect(canReachPath(identity, '/account/leave/new')).toBe(false)
  })
})

describe('an application root an identity cannot open', () => {
  it('sends a partial finance role to its first finance page (#171)', () => {
    expect(appRootFallback({ capabilities: ['finance.payments.read'] }, '/finance')).toBe('/finance/payments')
    expect(appRootFallback({ capabilities: ['finance.statements.read'] }, '/finance')).toBe('/finance/reports/trial-balance')
    expect(appRootFallback({ capabilities: ['finance.reports.read'] }, '/finance')).toBe('/finance/reports/vat')
  })

  it('leaves reachable roots, other paths and empty applications alone', () => {
    expect(appRootFallback({ capabilities: ['finance.invoices.read'] }, '/finance')).toBeNull()
    expect(appRootFallback({ capabilities: ['finance.payments.read'] }, '/finance/sales/invoices')).toBeNull()
    expect(appRootFallback({ capabilities: ['hr.employees.read'] }, '/finance')).toBeNull()
  })
})

describe('why a closed page is closed', () => {
  const hr = ['hr.employees.read', 'hr.leave.read', 'hr.leave.request']
  it('names the plan when the application is off for the tenant, whatever the user holds', () => {
    const off = { capabilities: hr, platform: { readable_features: [], writable_features: [] } }
    expect(canReachPath(off, '/hr')).toBe(false)
    expect(planDenialCode(off, '/hr')).toBe('feature_not_included')
  })
  it('names a read-only tenant when only the write page is closed', () => {
    const readOnly = { capabilities: hr, platform: { readable_features: ['hr.enabled'], writable_features: [], read_only: true } }
    expect(canReachPath(readOnly, '/account/leave/new')).toBe(false)
    expect(planDenialCode(readOnly, '/account/leave/new')).toBe('tenant_read_only')
  })
  it('keeps the subscription pages open to the manager of a tenant suspended for an unpaid invoice', () => {
    const unpaid = { capabilities: ['settings.subscription.manage'], platform: { state: 'payment_suspended', readable_features: ['hr.enabled'], writable_features: [], read_only: true } }
    for (const path of ['/subscription', '/subscription/invoices', '/subscription/status', '/subscription/change']) {
      expect(canReachPath(unpaid, path), path).toBe(true)
    }
    expect(canReachPath(unpaid, '/account/leave/new')).toBe(false)
  })
  it('opens the AI settings page to the manager of a read-only tenant, and to nobody without the feature or the capability', () => {
    // The acknowledgement is withdrawn from this page, and the server refuses every other change made from it.
    const platform = { state: 'payment_suspended', readable_features: ['ai.enabled'], writable_features: [], read_only: true }
    const manager = { capabilities: ['ai.settings.manage'], platform }
    expect(canReachPath(manager, '/settings/apps/ai')).toBe(true)
    expect(planDenialCode(manager, '/settings/apps/ai')).toBeNull()
    expect(canReach(manager, 'ai.settings.manage')).toBe(false)
    expect(canReachPath({ capabilities: ['ai.use'], platform }, '/settings/apps/ai')).toBe(false)
    const off = { capabilities: ['ai.settings.manage'], platform: { ...platform, readable_features: [] } }
    expect(canReachPath(off, '/settings/apps/ai')).toBe(false)
    expect(planDenialCode(off, '/settings/apps/ai')).toBe('feature_not_included')
  })
  it('opens the assistant page, its history and the caller\'s notes to a read-only tenant', () => {
    // The server serves `ai.use` reads and the free help agent while the tenant may only read; a paid message is refused there.
    const platform = { state: 'payment_suspended', readable_features: ['ai.enabled'], writable_features: [], read_only: true }
    const user = { capabilities: ['ai.use'], platform }
    for (const path of ['/ai', '/ai/memory']) {
      expect(canReachPath(user, path), path).toBe(true)
      expect(planDenialCode(user, path), path).toBeNull()
    }
    expect(canReach(user, 'ai.use', '/ai')).toBe(true)
    const off = { capabilities: ['ai.use'], platform: { ...platform, readable_features: [] } }
    expect(canReachPath(off, '/ai')).toBe(false)
    expect(canReachPath({ capabilities: [], platform }, '/ai')).toBe(false)
  })
  it('names the plan when an application settings page is opened while its feature is only readable', () => {
    const settingsPath = activeManifests().find(manifest => manifest.id === 'hr')!.settings!.to
    const readOnlyApp = { capabilities: ['hr.employees.read', 'hr.leave.config'], platform: { readable_features: ['hr.enabled'], writable_features: [] } }
    const writableApp = { ...readOnlyApp, platform: { readable_features: ['hr.enabled'], writable_features: ['hr.enabled'] } }
    expect(canReachPath(readOnlyApp, settingsPath)).toBe(false)
    expect(planDenialCode(readOnlyApp, settingsPath)).toBe('feature_not_included')
    expect(canReachPath(readOnlyApp, '/hr')).toBe(true)
    expect(canReachPath(writableApp, settingsPath)).toBe(true)
  })
  it('stays silent when the user simply lacks the permission', () => {
    const on = { capabilities: ['hr.employees.read'], platform: { readable_features: ['hr.enabled'], writable_features: ['hr.enabled'] } }
    expect(canReachPath(on, '/hr/leave')).toBe(false)
    expect(planDenialCode(on, '/hr/leave')).toBeNull()
  })
})

describe('personal pages follow the home company', () => {
  const HR = ['hr.employees.read', 'hr.leave.read', 'hr.leave.request']
  const platform = { readable_features: ['hr.enabled', 'hr.payroll'], writable_features: ['hr.enabled', 'hr.payroll'] }
  const switched = { capabilities: ['liwan.reader'], home_capabilities: HR, platform }
  it('opens the personal routes on the home capabilities, by direct link and refresh alike', () => {
    expect(canReachPath(switched, '/account/leave')).toBe(true)
    expect(canReachPath(switched, '/account/leave/new')).toBe(true)
    expect(canReachPath(switched, '/account/profile')).toBe(true)
    expect(canReachPath(switched, '/account/pay')).toBe(true)
    expect(planDenialCode(switched, '/account/leave')).toBeNull()
  })
  it('never lets the home capabilities open an ordinary page', () => {
    expect(canReachPath(switched, '/hr')).toBe(false)
    expect(canReachPath(switched, '/hr/leave')).toBe(false)
    expect(canReachPath(switched, '/projects')).toBe(false)
    expect(canReach(switched, 'hr.employees.read')).toBe(false)
    expect(hasCapability(switched, 'hr.employees.read')).toBe(false)
  })
  it('closes the personal routes when the home company grants nothing, whatever the working company holds', () => {
    const employeeHere = { capabilities: HR, home_capabilities: ['liwan.reader'], platform }
    expect(canReachPath(employeeHere, '/account/leave')).toBe(false)
    // Ordinary pages keep following the working company.
    expect(canReachPath(employeeHere, '/hr')).toBe(true)
  })
  it('changes nothing when the working company is the home company', () => {
    const home = { capabilities: HR, home_capabilities: HR, platform }
    expect(canReachPath(home, '/account/leave')).toBe(true)
    expect(canReachPath(home, '/account/leave')).toBe(canReachPath({ capabilities: HR, platform }, '/account/leave'))
  })
  it('leaves the pages the server serves from the working company on its capabilities', () => {
    const operations = { capabilities: ['operations.requests.read', 'operations.requests.create'], home_capabilities: [], platform: { readable_features: [], writable_features: [] } }
    const homeOnly = { capabilities: [], home_capabilities: operations.capabilities, platform: operations.platform }
    for (const path of ['/account/requests', '/account/requests/new', '/account/requests/7']) {
      expect(canReachPath(operations, path)).toBe(true)
      expect(canReachPath(homeOnly, path)).toBe(false)
    }
    expect(canReachPath({ ...homeOnly, capabilities: ['liwan.reader'] }, '/account')).toBe(true)
    expect(canReachPath({ ...homeOnly, capabilities: ['liwan.reader'] }, '/account/settings')).toBe(true)
  })
  it('opens scoped personal documents and the base library without a commercial flag', () => {
    const features = ['hr.enabled']
    const account = {
      capabilities: ['documents.items.read'],
      home_capabilities: ['documents.items.read', 'hr.employees.read'],
      platform: { readable_features: features, writable_features: features },
    }
    expect(canReachPath(account, '/account/documents')).toBe(true)
    expect(canReachPath(account, '/account/documents/7')).toBe(true)
    expect(canReachPath(account, '/documents')).toBe(true)
    expect(canReachPath({ ...account, home_capabilities: ['hr.employees.read'] }, '/account/documents')).toBe(false)
  })
  it('opens both base applications for authorized readers and blocks read-only writes', () => {
    const platform = { readable_features: [], writable_features: [], read_only: true }
    const capabilities = ['documents.items.read', 'documents.items.manage', 'operations.requests.read', 'operations.requests.create']
    const identity = { platform, capabilities }
    expect(canReachPath(identity, '/documents')).toBe(true)
    expect(canReachPath(identity, '/operations')).toBe(true)
    expect(canReachPath(identity, '/documents/new')).toBe(false)
    expect(canReachPath(identity, '/operations/new')).toBe(false)
    expect(canReachPath({ platform, capabilities: [] }, '/documents')).toBe(false)
    expect(canReachPath({ platform, capabilities: [] }, '/operations')).toBe(false)
  })
  it('follows the home company for every HR personal route and the personal documents', () => {
    const features = ['hr.enabled', 'hr.payroll', 'hr.assets', 'hr.shifts', 'hr.warnings', 'hr.insurance', 'hr.onboarding']
    const home = { capabilities: [], home_capabilities: ['hr.employees.read', 'hr.leave.read', 'hr.leave.request', 'documents.items.read'], platform: { readable_features: features, writable_features: features } }
    for (const path of ['/account/profile', '/account/leave', '/account/leave/new', '/account/leave/7', '/account/pay', '/account/pay/7', '/account/assets', '/account/schedule', '/account/warnings', '/account/insurance', '/account/onboarding', '/account/documents', '/account/documents/7']) {
      expect(canReachPath(home, path), path).toBe(true)
    }
  })

  it('opens an application page to whoever holds one of the rights it serves', () => {
    // The desk's queue is `requires_capability(READ, REQUESTS_READ, match='any')` on the server: an agent holding
    // helpdesk.tickets.read and an employee holding helpdesk.requests.read both open it, and the manifest states the
    // same pair with `match: 'any'`. A stranger holding neither still meets the refusal.
    const features = { readable_features: ['helpdesk.enabled'], writable_features: ['helpdesk.enabled'] }
    const agent = { id: 1, role: 'employee', capabilities: ['helpdesk.tickets.read'], platform: features } as never
    const employee = { id: 2, role: 'employee', capabilities: ['helpdesk.requests.read'], platform: features } as never
    const stranger = { id: 3, role: 'employee', capabilities: [], platform: features } as never
    expect(canReachPath(agent, '/helpdesk')).toBe(true)
    expect(canReachPath(employee, '/helpdesk')).toBe(true)
    expect(canReachPath(stranger, '/helpdesk')).toBe(false)
  })
  it('opens the request form to an employee who may ask but not work the queue', () => {
    // `create_ticket` calls require_capabilities(WRITE, REQUESTS_CREATE, match='any'), and the page's own guard is
    // `can(tickets.write) || can(requests.create)`. An employee must reach the form; without the requests-create key
    // they must not.
    const features = { readable_features: ['helpdesk.enabled'], writable_features: ['helpdesk.enabled'] }
    const employee = {
      id: 1, role: 'employee', capabilities: ['helpdesk.requests.read', 'helpdesk.requests.create'], platform: features,
    } as never
    const readerOnly = { id: 2, role: 'employee', capabilities: ['helpdesk.requests.read'], platform: features } as never
    expect(canReachPath(employee, '/helpdesk/new')).toBe(true)
    expect(canReachPath(readerOnly, '/helpdesk/new')).toBe(false)
  })
  it('keeps the plan and the read-only state above the desk keys', () => {
    // The keys open the page only while the application is in the plan, and a request is a write: a read-only tenant
    // still reads the queue and cannot open the form.
    const desk = ['helpdesk.tickets.read', 'helpdesk.requests.read', 'helpdesk.requests.create']
    const off = { id: 1, capabilities: desk, platform: { readable_features: [], writable_features: [] } } as never
    const readOnly = { id: 2, capabilities: desk, platform: { readable_features: ['helpdesk.enabled'], writable_features: [] } } as never
    expect(canReachPath(off, '/helpdesk')).toBe(false)
    expect(canReachPath(readOnly, '/helpdesk')).toBe(true)
    expect(canReachPath(readOnly, '/helpdesk/new')).toBe(false)
  })
})
