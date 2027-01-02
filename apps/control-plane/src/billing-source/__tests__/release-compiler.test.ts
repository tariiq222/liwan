import { describe, expect, it } from 'vitest'
import { catalogApplicationsFromSolution, LimitChoiceError, ModuleChoiceError } from '@liwan/commercial-contracts/server'
import { completeRequiredFeatures } from '../../entitlements/required-features.js'
import { billingSourceMappingSchema, mapLines } from '../mapping.js'
import { compileRelease } from '../release-compiler.js'
import type { ReleaseEntitlement } from '../../entitlements/store.js'
import { clientOf, solution } from './catalog-fixture.js'

const mapping = billingSourceMappingSchema.parse({
  version: 1,
  base: { users: 3, storage_mb: 10240, extra_branches: 0 },
  platform_limits: { 'ai.messages.monthly': 500, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100, 'ai.tool_calls.per_run': 8, 'ai.output_tokens.per_run': 2000 },
  products: { 'APP-PEOPLE': { kind: 'app', app: 'people' }, 'APP-CRM': { kind: 'app', app: 'crm' }, 'APP-INBOX': { kind: 'app', app: 'inbox' }, 'APP-FINANCE': { kind: 'app', app: 'finance' }, 'USERS-EXTRA': { kind: 'users', per_unit: 1 }, 'APP-INVENTORY': { kind: 'app', app: 'inventory' }, 'APP-SUBSCRIPTIONS': { kind: 'app', app: 'subscriptions' }, 'APP-TELEPHONY': { kind: 'app', app: 'telephony' }, 'APP-PROJECTS': { kind: 'app', app: 'projects' } },
})

type Line = { product_code: string; quantity: number; options?: string[]; limits?: Record<string, number> }
const compileLines = (catalog: typeof solution, lines: Line[], applied?: ReleaseEntitlement) => compileRelease(clientOf(catalog), mapping, mapLines(mapping, lines).mapped, '00000000-0000-4000-8000-000000000002', applied)
const compile = (catalog: typeof solution, code: string) => compileLines(catalog, [{ product_code: code, quantity: 1 }])

describe('compileRelease against the release catalog', () => {
  it.each([['inventory', 'APP-INVENTORY', 'liwan_inventory', 'subscriptions'], ['subscriptions', 'APP-SUBSCRIPTIONS', 'liwan_subscriptions', 'inventory']])('grants a sold %s line its key and module', async (app, code, module, other) => {
    const entitlement = await compile(solution, code)
    expect(entitlement.features[`${app}.enabled`]).toBe(true)
    expect(entitlement.features[`${other}.enabled`]).toBe(false)
    expect(entitlement.modules).toContain(module)
  })

  it('refuses a line of an application the release does not sell', async () => {
    const unsold = { ...solution, tiers: solution.tiers.map((tier: { id: string }) => tier.id === 'inventory' ? { ...tier, sellable: false } : tier) }
    await expect(compile(unsold, 'APP-INVENTORY')).rejects.toThrow('app_not_selectable')
  })
})

describe('compileRelease with the modules chosen on the lines', () => {
  const people = solution.tiers.find((tier: { id: string }) => tier.id === 'people')
  const modules: string[] = Object.keys(people.feature_modules)
  const line = (product_code: string, options?: string[]): Line => ({ product_code, quantity: 1, ...(options ? { options } : {}) })
  const hrOf = (features: Record<string, unknown>) => Object.fromEntries(Object.entries(features).filter(([key]) => key.startsWith('hr.')))
  /** The whole HR part of a release: the root open, the given modules open and every other one named closed. */
  const hr = (open: string[]) => ({ 'hr.enabled': true, ...Object.fromEntries(modules.map(key => [key, open.includes(key)])) })
  const faultOf = async (lines: Line[], applied?: ReleaseEntitlement, catalog = solution) => {
    const error = await compileLines(catalog, lines, applied).then(() => undefined, (reason: unknown) => reason)
    if (!(error instanceof ModuleChoiceError)) throw error ?? new Error('compiled')
    return { code: error.code, ...error.fault }
  }

  it('grants the application whole without options, exactly as naming every module does', async () => {
    const whole = await compileLines(solution, [line('APP-PEOPLE')])
    expect(modules).toContain('hr.payroll')
    expect(hrOf(whole.features)).toEqual(hr(modules))
    expect(await compileLines(solution, [line('APP-PEOPLE', modules)])).toEqual(whole)
  })

  it('grants the base alone for empty options and names every module closed', async () => {
    expect(hrOf((await compileLines(solution, [line('APP-PEOPLE', [])])).features)).toEqual(hr([]))
  })

  it.each(['hr.payroll', 'hr.shifts', 'hr.warnings', 'hr.expenses', 'hr.assets', 'hr.recruitment', 'hr.onboarding', 'hr.offboarding', 'hr.insurance'])('grants %s alone without another HR module', async (key) => {
    const { features } = await compileLines(solution, [line('APP-PEOPLE', [key])])
    expect(hrOf(features)).toEqual(hr([key]))
    expect(features).not.toHaveProperty(['hr.leave'])
    expect(features).not.toHaveProperty(['hr.custody'])
  })

  it('grants exactly the chosen modules and touches no other application', async () => {
    const { features } = await compileLines(solution, [line('APP-PEOPLE', ['hr.warnings', 'hr.payroll']), line('APP-CRM')])
    expect(hrOf(features)).toEqual(hr(['hr.warnings', 'hr.payroll']))
    expect(features).toMatchObject({ 'crm.enabled': true, 'crm.import': true, 'crm.export': true })
  })

  it('compiles an application without modules the same with and without options', async () => {
    expect(await compileLines(solution, [line('APP-INVENTORY', [])])).toEqual(await compileLines(solution, [line('APP-INVENTORY')]))
  })

  it('grants the union of the options of two lines of one application', async () => {
    const { features } = await compileLines(solution, [line('APP-PEOPLE', ['hr.payroll']), line('APP-PEOPLE', ['hr.warnings', 'hr.shifts'])])
    expect(hrOf(features)).toEqual(hr(['hr.warnings', 'hr.payroll', 'hr.shifts']))
  })

  it('refuses two lines of one application when only one carries options, in either order', async () => {
    for (const lines of [[line('APP-PEOPLE', ['hr.warnings']), line('APP-PEOPLE')], [line('APP-PEOPLE'), line('APP-PEOPLE', [])]])
      expect(await faultOf(lines)).toEqual({ code: 'module_choice_mixed', app: 'people' })
  })

  it('refuses an option that cannot be granted as chosen', async () => {
    expect(await faultOf([line('APP-PEOPLE', ['hr.nope'])])).toEqual({ code: 'module_unknown', app: 'people', feature: 'hr.nope' })
    expect(await faultOf([line('APP-PEOPLE', ['crm.import']), line('APP-CRM')])).toEqual({ code: 'module_of_other_app', app: 'people', feature: 'crm.import' })
    expect(await faultOf([line('APP-PEOPLE', ['crm.enabled']), line('APP-CRM')])).toEqual({ code: 'module_of_other_app', app: 'people', feature: 'crm.enabled' })
    expect(await faultOf([line('APP-INBOX', ['inbox.channels'])])).toEqual({ code: 'feature_not_module', app: 'inbox', feature: 'inbox.channels' })
  })

  it.each(['hr.leave', 'hr.custody'])('refuses the retired module option %s instead of granting it', async (feature) => {
    expect(await faultOf([line('APP-PEOPLE', [feature])])).toEqual({ code: 'module_unknown', app: 'people', feature })
  })

  it('refuses a missing module requirement declared by a synthetic catalog', async () => {
    const requiring = structuredClone(solution)
    requiring.tiers.find((tier: { id: string }) => tier.id === 'people').feature_modules['hr.payroll'].requires = ['hr.warnings']
    expect(await faultOf([line('APP-PEOPLE', ['hr.payroll'])], undefined, requiring))
      .toEqual({ code: 'module_requirement_missing', app: 'people', feature: 'hr.payroll', needs: 'hr.warnings' })
  })

  it('accepts the root and a base feature of the application with no effect', async () => {
    expect(await compileLines(solution, [line('APP-PEOPLE', ['hr.enabled'])])).toEqual(await compileLines(solution, [line('APP-PEOPLE', [])]))
    expect(await compileLines(solution, [line('APP-FINANCE', ['purchase.enabled'])])).toEqual(await compileLines(solution, [line('APP-FINANCE', [])]))
  })

  describe('a line without options after a delivered choice', () => {
    it('is refused, naming a module the applied release closed, and only for the application that had the choice', async () => {
      const applied = await compileLines(solution, [line('APP-PEOPLE', ['hr.warnings']), line('APP-CRM')])
      const fault = await faultOf([line('APP-PEOPLE'), line('APP-CRM')], applied)
      expect(fault).toEqual({ code: 'module_choice_withdrawn', app: 'people', feature: expect.stringMatching(/^hr\./) })
      expect(applied.features[fault.feature!]).toBe(false)
      expect(hrOf((await compileLines(solution, [line('APP-PEOPLE', ['hr.warnings']), line('APP-CRM')], applied)).features)).toEqual(hr(['hr.warnings']))
    })

    it('is refused when the parent of the closed module is itself a closed module', async () => {
      const nested = structuredClone(solution)
      nested.tiers.find((tier: { id: string }) => tier.id === 'people').feature_modules['hr.payroll'].parent = 'hr.warnings'
      const others = modules.filter(key => key !== 'hr.warnings' && key !== 'hr.payroll')
      const applied = await compileLines(nested, [line('APP-PEOPLE', others)])
      await expect(compileLines(nested, [line('APP-PEOPLE')], applied)).rejects.toMatchObject({ code: 'module_choice_withdrawn', fault: { app: 'people', feature: 'hr.warnings' } })
    })

    it('does not stop a new choice, wider or narrower, nor a line that is gone', async () => {
      const applied = await compileLines(solution, [line('APP-PEOPLE', ['hr.warnings'])])
      expect(hrOf((await compileLines(solution, [line('APP-PEOPLE', modules)], applied)).features)).toEqual(hr(modules))
      expect(hrOf((await compileLines(solution, [line('APP-PEOPLE', [])], applied)).features)).toEqual(hr([]))
      const gone = await compileLines(solution, [line('APP-CRM')], applied)
      expect(Object.values(hrOf(gone.features)).every(value => value === false)).toBe(true)
    })

    it('compiles whole after a whole application, one that was not bought, or no applied release of this source', async () => {
      const whole = await compileLines(solution, [line('APP-PEOPLE')])
      for (const applied of [whole, await compileLines(solution, [line('APP-CRM')]), undefined])
        expect(await compileLines(solution, [line('APP-PEOPLE')], applied)).toEqual(whole)
    })

    it('opens a module the applied release does not name, so a catalog that adds one is no withdrawal', async () => {
      const whole = await compileLines(solution, [line('APP-PEOPLE')])
      const { 'hr.shifts': _added, ...features } = whole.features
      expect(await compileLines(solution, [line('APP-PEOPLE')], { ...whole, features })).toEqual(whole)
    })
  })

  it('refuses options on a line that buys no application, and accepts an empty list there', async () => {
    expect(await faultOf([line('APP-PEOPLE', []), line('USERS-EXTRA', ['hr.warnings'])])).toEqual({ code: 'module_choice_without_app', feature: 'hr.warnings' })
    expect((await compileLines(solution, [line('USERS-EXTRA', [])])).features['users.limit']).toBe(4)
  })

  it('is never opened further at sending: a consistent choice is sent as compiled, and one a later catalog makes incomplete is refused', async () => {
    const later = structuredClone(solution)
    later.tiers.find((tier: { id: string }) => tier.id === 'people').feature_modules['hr.shifts'].requires = ['hr.warnings']
    const { features } = await compileLines(solution, [line('APP-PEOPLE', ['hr.shifts'])])
    expect(completeRequiredFeatures(features, catalogApplicationsFromSolution(solution, 'v1'))).toEqual(features)
    expect(() => completeRequiredFeatures(features, catalogApplicationsFromSolution(later, 'v2'))).toThrow('features_invalid')
    expect(features['hr.warnings']).toBe(false)
  })
})

describe('compileRelease with the limits set on the lines', () => {
  const line = (product_code: string, limits?: Record<string, number>): Line => ({ product_code, quantity: 1, ...(limits ? { limits } : {}) })
  const inboxOf = (features: Record<string, unknown>) => [features['inbox.channels'], features['inbox.messages_out'], features['inbox.campaign_recipients']]
  const faultOf = async (lines: Line[]) => {
    const error = await compileLines(solution, lines).then(() => undefined, (reason: unknown) => reason)
    if (!(error instanceof LimitChoiceError)) throw error ?? new Error('compiled')
    return { code: error.code, fault: error.fault }
  }

  it('delivers the three inbox limits as overridden, default and closed', async () => {
    const whole = await compileLines(solution, [line('APP-INBOX')])
    expect(inboxOf(whole.features)).toEqual([null, null, null])
    const overridden = await compileLines(solution, [line('APP-INBOX', { 'inbox.channels': 2, 'inbox.messages_out': 1000, 'inbox.campaign_recipients': 500 })])
    expect(inboxOf(overridden.features)).toEqual([2, 1000, 500])
    expect(overridden.digest).not.toBe(whole.digest)
    for (const cleared of [line('APP-INBOX'), line('APP-INBOX', {})]) {
      const again = await compileLines(solution, [cleared])
      expect(inboxOf(again.features)).toEqual([null, null, null])
      expect(again.digest).toBe(whole.digest)
    }
    expect(inboxOf((await compileLines(solution, [line('APP-CRM')])).features)).toEqual([0, 0, 0])
  })

  it('leaves a limit the line does not name at its default', async () => {
    expect(inboxOf((await compileLines(solution, [line('APP-INBOX', { 'inbox.channels': 2 })])).features)).toEqual([2, null, null])
  })

  it('keeps zero apart from no override', async () => {
    expect(inboxOf((await compileLines(solution, [line('APP-INBOX', { 'inbox.channels': 0 })])).features)).toEqual([0, null, null])
  })

  it('sets the limits of several applications, each from its own line', async () => {
    const { features } = await compileLines(solution, [line('APP-INBOX', { 'inbox.channels': 2 }), line('APP-TELEPHONY', { 'telephony.extensions': 20 }), line('APP-PROJECTS', { 'projects.max_projects': 5 })])
    expect(features).toMatchObject({ 'inbox.channels': 2, 'telephony.extensions': 20, 'projects.max_projects': 5 })
  })

  it('leaves the platform limits of the mapping as they are', async () => {
    for (const inbox of [line('APP-INBOX'), line('APP-INBOX', { 'inbox.channels': 2 })])
      expect((await compileLines(solution, [inbox])).features['ai.messages.monthly']).toBe(500)
  })

  it.each([
    ['a derived limit', [line('APP-INBOX', { 'users.limit': 50 })], 'limit_derived', { app: 'inbox', feature: 'users.limit' }],
    ['a limit of another application', [line('APP-INBOX', { 'projects.max_projects': 5 })], 'limit_of_other_app', { app: 'inbox', feature: 'projects.max_projects' }],
    ['a limit of another application the customer also bought', [line('APP-PROJECTS'), line('APP-INBOX', { 'projects.max_projects': 5 })], 'limit_of_other_app', { app: 'inbox', feature: 'projects.max_projects' }],
    ['a platform limit', [line('APP-INBOX', { 'ai.messages.monthly': 9 })], 'limit_of_other_app', { app: 'inbox', feature: 'ai.messages.monthly' }],
    ['a key no application has', [line('APP-INBOX', { 'inbox.nothing': 1 })], 'limit_unknown', { app: 'inbox', feature: 'inbox.nothing' }],
    ['a module of the application', [line('APP-INBOX', { 'inbox.campaigns': 1 })], 'limit_unknown', { app: 'inbox', feature: 'inbox.campaigns' }],
    ['a limit on a line that buys no application', [line('APP-INBOX'), line('USERS-EXTRA', { 'inbox.channels': 2 })], 'limit_without_app', { feature: 'inbox.channels' }],
    ['two numbers for one limit', [line('APP-INBOX', { 'inbox.channels': 2 }), line('APP-INBOX', { 'inbox.channels': 3 })], 'limit_conflict', { app: 'inbox', feature: 'inbox.channels' }],
  ])('refuses %s', async (_what, lines, code, fault) => {
    expect(await faultOf(lines)).toEqual({ code, fault })
  })

  it('compiles two lines of one application that agree, and an empty map on a line that buys none', async () => {
    const twice = [line('APP-INBOX', { 'inbox.channels': 2 }), line('APP-INBOX', { 'inbox.channels': 2 }), line('USERS-EXTRA', {})]
    expect((await compileLines(solution, twice)).features).toMatchObject({ 'inbox.channels': 2, 'users.limit': 4 })
  })
})
