import { describe, expect, it } from 'vitest'
import { COMPILER_VERSION, compileEntitlements, CommercialError, type EntitlementInput } from '../commercial/entitlements.js'
import type { CatalogRelease } from '../commercial/types.js'

const id = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const feat = (key: string, kind: 'boolean' | 'limit', selectable: boolean, extra: { requires?: string[]; ceiling?: number } = {}) =>
  ({ key, kind, selectable, requires: extra.requires ?? [], enforcement_refs: [], ...(extra.ceiling !== undefined ? { ceiling: extra.ceiling } : {}) })
const app = (appId: string, over: Record<string, unknown>) =>
  ({ id: appId, name_ar: appId, name_en: appId, modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true, sellable: true, features: [], ...over })

/** A hand-built release. Self-contained on purpose: the digests below must not move when the checked-in catalog does. */
const release = {
  id: id(1), version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), base_modules: ['liwan_base'],
  applications: [
    app('core', { selectable: false, sellable: undefined, modules: ['liwan_core', 'liwan_api'], features: [
      feat('users.limit', 'limit', false), feat('storage.limit_mb', 'limit', false), feat('branches.extra_limit', 'limit', false),
      feat('ai.balance.granted', 'limit', false), feat('ai.allowance.trial', 'limit', false), feat('ai.allowance.monthly', 'limit', false),
      feat('core.notes_limit', 'limit', false, { ceiling: 1000 }), feat('chat.enabled', 'boolean', false)] }),
    app('projects', { modules: ['liwan_pmo'], features: [
      feat('pmo.enabled', 'boolean', true), feat('pmo.evm', 'boolean', true, { requires: ['pmo.enabled'] }),
      feat('projects.max_projects', 'limit', false, { ceiling: 5 })] }),
    app('people', { modules: ['liwan_hr'], requires_apps: ['projects'], features: [
      feat('hr.enabled', 'boolean', true), feat('hr.payroll', 'boolean', true, { requires: ['hr.enabled'] }),
      feat('hr.max_employees', 'limit', false, { ceiling: 50 })] }),
    app('finance', { modules: ['liwan_finance'], requires_apps: ['people'], features: [feat('finance.enabled', 'boolean', true)] }),
    app('rival', { modules: ['liwan_rival'], conflicts_with_apps: ['projects'], features: [feat('rival.enabled', 'boolean', true)] }),
    app('hidden', { modules: ['liwan_hidden'], sellable: false, features: [feat('hidden.enabled', 'boolean', true)] }),
  ],
} as unknown as CatalogRelease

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
  it('refuses a bad quantity and no administrator seat, and sets no cap on users', () => {
    expect(refusal({ quantities: { users: 3.5, storage_mb: 0, extra_branches: 0 } })).toBe('invalid_quantity:quantities')
    expect(refusal({ quantities: { users: 3, storage_mb: -1, extra_branches: 0 } })).toBe('invalid_quantity:quantities')
    expect(refusal({ quantities: { users: 0, storage_mb: 0, extra_branches: 0 } })).toBe('users_limit_admin_required:quantities')
    expect(compile({ quantities: { users: 5000, storage_mb: 0, extra_branches: 0 } }).features['users.limit']).toBe(5000)
  })
})

/**
 * Computed once by the first compiler and never by the current code: a digest that moves here means a tenant's entitlement would be redelivered.
 */
describe('compileEntitlements seals the same digest for the same purchase', () => {
  const bought = (apps: string[], users: number, storage_mb: number, extra_branches: number | null, limits: Record<string, number>): Partial<EntitlementInput> =>
    ({ apps, quantities: { users, storage_mb, extra_branches }, limits })
  it.each([
    ['the core alone', '8107f8601b6e1d8ad11b74756dc78e135497697ebeb93f08a7fb363f2a102771', bought([], 3, 0, 3, { 'core.notes_limit': 100 })],
    ['one application', '11e166197be3ee0b39bf46f9ea99fe7194c6db44c05dfa2dafdfaaf981eddf0e', bought(['projects'], 3, 0, 3, { 'core.notes_limit': 100, 'projects.max_projects': 4 })],
    ['applications that need each other', '113a79beed5a9c223bb09bc2482a4f0b0da6593f80492a6837ec8eedeada5dad',
      bought(['projects', 'people', 'finance'], 10, 10240, 3, { 'core.notes_limit': 100, 'projects.max_projects': 4, 'hr.max_employees': 30 })],
    ['unlimited branches', '076fb793dc59f30afaba22ca7412f6fcece6959654eadd292317725f2d960046', bought(['projects'], 3, 0, null, { 'core.notes_limit': 500, 'projects.max_projects': 9 })],
    ['some more storage', '9fc212d26a61987e04e3e44ce3a9ffa4b582f1b21ab415cf09a39a1ed049e1eb', bought(['projects'], 3, 35840, 3, { 'core.notes_limit': 100, 'projects.max_projects': 4 })],
    ['much more storage', '0899e9778cc4daf9a98759a9481eb5161de7652088b4358812f99d2e61d8d960', bought(['projects'], 3, 209920, 3, { 'core.notes_limit': 100, 'projects.max_projects': 4 })],
  ])('%s', (_name, digest, input) => { expect(compile(input).digest).toBe(digest) })
  it('names the dependency before the administrator seat when both are wrong', () => {
    expect(refusal(bought(['people'], 0, 0, 0, { 'core.notes_limit': 1 }))).toBe('dependency_missing:selections')
  })
})
