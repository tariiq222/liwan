import { describe, expect, it } from 'vitest'
import { COMPILER_VERSION, compileEntitlements, CommercialError, ModuleChoiceError, type EntitlementInput } from '../commercial/entitlements.js'
import type { CatalogFeature, CatalogRelease } from '../commercial/types.js'
import { release } from './entitlement-cases.js'

const compile = (over: Partial<EntitlementInput> = {}) =>
  compileEntitlements({ release, apps: [], quantities: { users: 3, storage_mb: 0, extra_branches: 2 }, limits: { 'core.notes_limit': 100 }, ...over })
const refusal = (over: Partial<EntitlementInput>) => {
  try { compile(over) } catch (e) { if (e instanceof CommercialError) return `${e.code}:${e.field ?? ''}`; throw e }
  throw new Error('compiled')
}

describe('compileEntitlements takes applications, quantities and limits', () => {
  it('compiles the core alone and installs the whole release', () => {
    const result = compile()
    expect(result.compiler_version).toBe(COMPILER_VERSION)
    expect(result.catalog_release_id).toBe(release.id)
    expect(result.modules).toEqual(['liwan_api', 'liwan_base', 'liwan_core', 'liwan_finance', 'liwan_hidden', 'liwan_hr', 'liwan_pmo', 'liwan_rival'])
    expect(result.features).toMatchObject({
      'users.limit': 3, 'storage.limit_mb': 0, 'branches.extra_limit': 2, 'core.notes_limit': 100, 'chat.enabled': true,
      'ai.balance.granted': 0, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 0,
      'pmo.enabled': false, 'projects.max_projects': 0, 'hr.enabled': false, 'finance.enabled': false,
    })
  })
  it('opens an application whole and keeps the catalog value of a limit nobody set', () => {
    const { features } = compile({ apps: ['projects'] })
    expect(features).toMatchObject({ 'pmo.enabled': true, 'pmo.evm': true, 'projects.max_projects': 5, 'hr.enabled': false })
  })
  it('sets an application limit from the limits map', () => {
    expect(compile({ apps: ['projects'], limits: { 'core.notes_limit': 1, 'projects.max_projects': null } }).features['projects.max_projects']).toBeNull()
  })
  it('carries null extra branches as unlimited', () => {
    expect(compile({ quantities: { users: 3, storage_mb: 0, extra_branches: null } }).features['branches.extra_limit']).toBeNull()
  })
  it('is the same whatever the order of the applications and the limits', () => {
    const a = compile({ apps: ['projects', 'people'], limits: { 'core.notes_limit': 1, 'hr.max_employees': 9 } })
    const b = compile({ apps: ['people', 'projects', 'people'], limits: { 'hr.max_employees': 9, 'core.notes_limit': 1 } })
    expect(b.digest).toBe(a.digest)
  })
  it('refuses an unknown or unsold application', () => {
    expect(refusal({ apps: ['nowhere'] })).toBe('unknown_app:selections')
    expect(refusal({ apps: ['hidden'] })).toBe('app_not_selectable:selections')
    expect(refusal({ apps: ['core'] })).toBe('app_not_selectable:selections')
  })
  it('opens an unsold application only when the input says so, and never the core', () => {
    expect(compile({ apps: ['hidden'], unsold: true }).features).toMatchObject({ 'hidden.enabled': true, 'pmo.enabled': false })
    expect(refusal({ apps: ['core'], unsold: true })).toBe('app_not_selectable:selections')
    expect(refusal({ apps: ['nowhere'], unsold: true })).toBe('unknown_app:selections')
  })
  it('refuses a missing dependency and a conflict', () => {
    expect(refusal({ apps: ['people'] })).toBe('dependency_missing:selections')
    expect(refusal({ apps: ['projects', 'rival'] })).toBe('app_conflict:selections')
  })
  it('refuses a dependency cycle', () => {
    const cyclic = { ...release, applications: release.applications.map(a => a.id === 'projects' ? { ...a, requires_apps: ['people'] } : a) }
    expect(refusal({ release: cyclic, apps: ['projects', 'people'] })).toBe('dependency_cycle:selections')
  })
  it('refuses a limit it derives itself, one the release lacks and a platform limit left out', () => {
    expect(refusal({ limits: { 'core.notes_limit': 1, 'users.limit': 5 } })).toBe('platform_limit_derived:limits')
    expect(refusal({ limits: { 'core.notes_limit': 1, 'ai.balance.granted': 5 } })).toBe('platform_limit_derived:limits')
    expect(refusal({ limits: { 'core.notes_limit': 1, 'nope.limit': 5 } })).toBe('limit_not_supported:limits')
    expect(refusal({ limits: { 'core.notes_limit': 1, 'projects.max_projects': 5 } })).toBe('limit_not_supported:limits')
    expect(refusal({ limits: {} })).toBe('platform_limit_missing:limits')
  })
  it('accepts zero, a count and null (unlimited) extra branches and refuses anything else', () => {
    const branches = (extra_branches: unknown) => refusal({ quantities: { users: 3, storage_mb: 0, extra_branches: extra_branches as number } })
    expect(compile({ quantities: { users: 3, storage_mb: 0, extra_branches: 0 } }).features['branches.extra_limit']).toBe(0)
    expect(compile({ quantities: { users: 3, storage_mb: 0, extra_branches: 4 } }).features['branches.extra_limit']).toBe(4)
    for (const bad of [Number.NaN, undefined, -5, 2.5, Infinity, Number.MAX_SAFE_INTEGER + 2, '3']) expect(branches(bad), String(bad)).toBe('invalid_quantity:quantities')
  })
  it('refuses a bad quantity, no administrator seat and more users than the cap', () => {
    expect(refusal({ quantities: { users: 3.5, storage_mb: 0, extra_branches: 0 } })).toBe('invalid_quantity:quantities')
    expect(refusal({ quantities: { users: 3, storage_mb: -1, extra_branches: 0 } })).toBe('invalid_quantity:quantities')
    expect(refusal({ quantities: { users: 0, storage_mb: 0, extra_branches: 0 } })).toBe('users_limit_admin_required:quantities')
    expect(refusal({ quantities: { users: 101, storage_mb: 0, extra_branches: 0 } })).toBe('users_limit_exceeded:quantities')
  })
})

describe('compileEntitlements takes the modules chosen for an application', () => {
  const boolean = (key: string, over: Partial<CatalogFeature> = {}): CatalogFeature => ({ key, kind: 'boolean', selectable: true, requires: [], enforcement_refs: [], ...over })
  const application = (id: string, features: CatalogFeature[]) =>
    ({ id, name_ar: id, name_en: id, modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true, sellable: true, features })
  const modular: CatalogRelease = { ...release, applications: [
    ...release.applications.filter(a => a.id === 'core'),
    application('fieldwork', [boolean('field.enabled'), boolean('field.export'), boolean('field.maps', { parent: 'field.enabled' }),
      boolean('field.routes', { parent: 'field.enabled', requires: ['field.maps'] }), boolean('field.live', { parent: 'field.routes' }),
      boolean('field.beta', { parent: 'field.enabled', selectable: false }), boolean('field.billing', { parent: 'field.enabled', requires: ['ledger.enabled'] }),
      { ...boolean('field.max_sites'), kind: 'limit', selectable: false, ceiling: 7 }]),
    application('ledger', [boolean('ledger.enabled'), boolean('ledger.audit', { parent: 'ledger.enabled' })]),
    application('plain', [boolean('plain.enabled'), boolean('plain.extra')]),
  ] }
  const choose = (modules: Record<string, string[]>, apps = ['fieldwork']) => compile({ release: modular, apps, modules: new Map(Object.entries(modules)) })
  const fault = (modules: Record<string, string[]>, apps?: string[]) => {
    try { choose(modules, apps) } catch (e) { if (e instanceof ModuleChoiceError) return { code: e.code, ...e.fault }; throw e }
    throw new Error('compiled')
  }

  it('grants the base alone for an empty choice and names every module closed, also one that is not selectable', () => {
    expect(choose({ fieldwork: [] }).features).toMatchObject({ 'field.enabled': true, 'field.export': true, 'field.max_sites': 7,
      'field.maps': false, 'field.routes': false, 'field.live': false, 'field.beta': false, 'field.billing': false })
  })
  it('grants exactly the chosen modules, whatever their order and repetition', () => {
    const chosen = choose({ fieldwork: ['field.routes', 'field.maps'] })
    expect(chosen.features).toMatchObject({ 'field.enabled': true, 'field.export': true, 'field.maps': true, 'field.routes': true, 'field.live': false, 'field.beta': false })
    expect(choose({ fieldwork: ['field.maps', 'field.routes', 'field.maps'] }).digest).toBe(chosen.digest)
  })
  it('grants an application without an entry whole, beside one with a choice', () => {
    expect(choose({ fieldwork: [] }, ['fieldwork', 'ledger']).features).toMatchObject({ 'field.maps': false, 'ledger.enabled': true, 'ledger.audit': true })
  })
  it('compiles an application without modules the same with and without an empty choice', () => {
    expect(choose({ plain: [] }, ['plain']).digest).toBe(choose({}, ['plain']).digest)
  })
  it('accepts a requirement another bought application grants, and refuses it when that application is not bought', () => {
    expect(choose({ fieldwork: ['field.billing'] }, ['fieldwork', 'ledger']).features['field.billing']).toBe(true)
    expect(fault({ fieldwork: ['field.billing'] })).toEqual({ code: 'module_requirement_missing', app: 'fieldwork', feature: 'field.billing', needs: 'ledger.enabled' })
  })
  it('refuses a choice it cannot grant as made, naming the key', () => {
    expect(fault({ fieldwork: ['field.nope'] })).toEqual({ code: 'module_unknown', app: 'fieldwork', feature: 'field.nope' })
    expect(fault({ fieldwork: ['ledger.audit'] }, ['fieldwork', 'ledger'])).toEqual({ code: 'module_of_other_app', app: 'fieldwork', feature: 'ledger.audit' })
    expect(fault({ fieldwork: ['ledger.enabled'] }, ['fieldwork', 'ledger'])).toEqual({ code: 'module_of_other_app', app: 'fieldwork', feature: 'ledger.enabled' })
    expect(fault({ fieldwork: ['field.max_sites'] })).toEqual({ code: 'feature_not_module', app: 'fieldwork', feature: 'field.max_sites' })
    expect(fault({ fieldwork: ['field.live'] })).toEqual({ code: 'module_parent_missing', app: 'fieldwork', feature: 'field.live', needs: 'field.routes' })
    expect(fault({ fieldwork: ['field.routes'] })).toEqual({ code: 'module_requirement_missing', app: 'fieldwork', feature: 'field.routes', needs: 'field.maps' })
    expect(fault({ ledger: [] })).toEqual({ code: 'module_choice_without_app', app: 'ledger' })
  })
  it('accepts the root and a base feature of the application with no effect', () => {
    expect(choose({ fieldwork: ['field.enabled', 'field.export', 'field.maps'] }).digest).toBe(choose({ fieldwork: ['field.maps'] }).digest)
    expect(choose({ plain: ['plain.enabled', 'plain.extra'] }, ['plain']).digest).toBe(choose({}, ['plain']).digest)
  })
  it('keeps a listed base feature open once a later catalog makes it a module', () => {
    const later = structuredClone(modular)
    later.applications.find(a => a.id === 'plain')!.features.find(f => f.key === 'plain.extra')!.parent = 'plain.enabled'
    const extra = (keys: string[]) => compile({ release: later, apps: ['plain'], modules: new Map([['plain', keys]]) }).features['plain.extra']
    expect([extra(['plain.extra']), extra([])]).toEqual([true, false])
  })
  it('refuses a base feature that needs a module the choice leaves out', () => {
    const needy = structuredClone(modular)
    needy.applications.find(a => a.id === 'fieldwork')!.features.find(f => f.key === 'field.export')!.requires = ['field.maps']
    expect(refusal({ release: needy, apps: ['fieldwork'], modules: new Map([['fieldwork', []]]) })).toBe('dependency_missing:selections')
  })
})
