import { describe, expect, it, vi } from 'vitest'
import type { CatalogApplication } from '@liwan/commercial-contracts'
import { catalogApplicationsFromSolution } from '@liwan/commercial-contracts/server'
import { CatalogGateError } from '../../commercial/catalog-gate.js'
import { mapLines, type Queryable } from '../mapping.js'
import { assertReleaseCompatible, blockedModules, ModuleDeclarationError, type StoredChoices } from '../publication-gate.js'
import { MAPPING } from './support.js'

const LEAVE = { 'hr.leave': { parent: 'hr.enabled' } }
const descriptor = (key: string) => key.includes(':') ? key : `boolean:${key}`

/** A catalog that sells people and crm, with a core when its keys are given; a key is a boolean unless it says its kind, and `modules` are the keys of each application that name a parent. */
const catalog = (modules: Record<string, { parent: string }>, keys: { people?: string[]; crm?: string[]; core?: string[] } = {}): CatalogApplication[] => catalogApplicationsFromSolution({
  schema_version: 1,
  tiers: [
    ...(keys.core ? [{ id: 'core', modules: [], features: keys.core.map(descriptor) }] : []),
    { id: 'people', sellable: true, modules: [], features: (keys.people ?? ['hr.enabled', 'hr.leave', 'hr.shifts']).map(descriptor), feature_modules: modules },
    { id: 'crm', sellable: true, modules: [], features: (keys.crm ?? ['crm.enabled']).map(descriptor), feature_modules: modules },
  ],
}, 'v1')

type Line = { product_code: string; quantity: number; free_until: null; options?: string[] }
const line = (options?: string[], product_code = 'APP-PEOPLE'): Line => ({ product_code, quantity: 1, free_until: null, ...(options ? { options } : {}) })
const subscription = (subscriptionId: string, lines: Line[]): StoredChoices => ({ subscriptionId, choices: mapLines(MAPPING, lines).mapped.choices })

const base = catalog({})
const declared = catalog(LEAVE)

describe('blockedModules', () => {
  it('names a base boolean that becomes a module and every subscription whose options leave it out', () => {
    expect(blockedModules(base, declared, [subscription('41', [line(['hr.shifts'])]), subscription('42', [line([])]), subscription('43', [line(['hr.leave'])])]))
      .toEqual([{ app: 'people', feature: 'hr.leave', subscriptions: ['41', '42'] }])
  })

  it('names every module the candidate declares too early', () => {
    const both = catalog({ ...LEAVE, 'hr.shifts': { parent: 'hr.enabled' } })
    expect(blockedModules(base, both, [subscription('41', [line(['hr.shifts'])]), subscription('42', [line([])])])).toEqual([
      { app: 'people', feature: 'hr.leave', subscriptions: ['41', '42'] },
      { app: 'people', feature: 'hr.shifts', subscriptions: ['42'] },
    ])
  })

  it.each<[string, Line[]]>([
    ['two lines that both leave the key out', [line(['hr.shifts']), line([])]],
    ['a line without options beside one that leaves the key out', [line(), line(['hr.shifts'])]],
    ['a line that leaves the key out beside a code the mapping does not name', [line(['hr.shifts']), line(['hr.leave'], 'APP-UNKNOWN')]],
  ])('counts a subscription once for %s', (_case, lines) => {
    expect(blockedModules(base, declared, [subscription('41', lines)])).toEqual([{ app: 'people', feature: 'hr.leave', subscriptions: ['41'] }])
  })

  it.each<[string, CatalogApplication[], CatalogApplication[], StoredChoices]>([
    ['a line without options', base, declared, subscription('41', [line()])],
    ['a line that lists the key', base, declared, subscription('41', [line(['hr.leave'])])],
    ['two lines of which one lists the key', base, declared, subscription('41', [line(['hr.leave']), line(['hr.shifts'])])],
    ['a line without options beside one that lists the key', base, declared, subscription('41', [line(), line(['hr.leave'])])],
    ['a line of another application', base, declared, subscription('41', [line([], 'APP-CRM')])],
    ['a code the mapping does not name', base, declared, subscription('41', [line([], 'APP-UNKNOWN')])],
    ['a key the published release does not have', catalog({}, { people: ['hr.enabled', 'hr.shifts'] }), declared, subscription('41', [line([])])],
    ['a key that already is a module', declared, declared, subscription('41', [line([])])],
    ['a key that stays a base boolean', base, base, subscription('41', [line([])])],
    ['an application the candidate no longer has', base, declared.filter(({ id }) => id !== 'people'), subscription('41', [line([])])],
    ['a key that becomes a module of another application', base, catalog(LEAVE, { people: ['hr.enabled', 'hr.shifts'], crm: ['crm.enabled', 'hr.leave'] }), subscription('41', [line([])])],
  ])('is not blocked by %s', (_case, published, candidate, stored) => {
    expect(blockedModules(published, candidate, [stored])).toEqual([])
  })
})

/** Answers the one read of the gate, the stored subscriptions, and counts it. */
const storing = (...subscriptions: Line[][]) => {
  const query = vi.fn(async () => ({ rows: subscriptions.map((lines, index) => ({ id: String(41 + index), lines })) }))
  return { query, client: { query } as unknown as Queryable }
}

describe('assertReleaseCompatible, a base boolean that becomes a module', () => {
  const clientOf = (...lines: Line[]) => storing(lines)

  it('refuses with 422 and the application, the feature and the count, in the body and in the message', async () => {
    const error = await assertReleaseCompatible(clientOf(line([])).client, base, declared, MAPPING).then(() => undefined, (reason: unknown) => reason)
    expect(error).toBeInstanceOf(ModuleDeclarationError)
    expect(error).toMatchObject({
      code: 'module_declaration_blocked', status: 422, detail: { app: 'people', feature: 'hr.leave', subscriptions: '1' },
      issues: [{ code: 'module_declaration_blocked', field: 'hr.leave', affected_count: 1 }],
      message: 'module_declaration_blocked: hr.leave of people is missing from the options of 1 subscription(s)',
    })
  })

  it.each<[string, CatalogApplication[], CatalogApplication[]]>([['there is no release yet', [], declared], ['no base boolean becomes a module', declared, declared]])('passes without reading the subscriptions while %s', async (_case, published, candidate) => {
    const { client, query } = clientOf(line([]))
    await expect(assertReleaseCompatible(client, published, candidate, undefined)).resolves.toBeUndefined()
    expect(query).not.toHaveBeenCalled()
  })

  it('names the missing mapping when stored lines carry options, and passes when none does', async () => {
    await expect(assertReleaseCompatible(clientOf(line(), line(['hr.leave'])).client, base, declared, undefined)).rejects.toMatchObject({
      code: 'billing_source_mapping_missing', status: 409,
      message: 'LIWAN_BILLING_SOURCE_MAPPING is not configured: the stored subscriptions cannot be checked against the release',
    })
    await expect(assertReleaseCompatible(clientOf(line()).client, base, declared, undefined)).resolves.toBeUndefined()
  })
})

describe('assertReleaseCompatible, a boolean an application loses', () => {
  const withoutLeave = catalog({}, { people: ['hr.enabled', 'hr.shifts'] })
  const leaveInCrm = catalog({}, { people: ['hr.enabled', 'hr.shifts'], crm: ['crm.enabled', 'hr.leave'] })
  const withoutPeople = base.filter(({ id }) => id !== 'people')
  const refusalOf = (client: Queryable, published: CatalogApplication[], candidate: CatalogApplication[]) =>
    assertReleaseCompatible(client, published, candidate, MAPPING).then(() => undefined, (reason: unknown) => reason)

  it.each<[string, CatalogApplication[], CatalogApplication[], Line]>([
    ['is deleted, for a line without options', base, withoutLeave, line()],
    ['is deleted, for a line whose options list it', base, withoutLeave, line(['hr.leave'])],
    ['is deleted, for a line whose options leave it out', base, withoutLeave, line([])],
    ['was a module', declared, withoutLeave, line(['hr.leave'])],
    ['moves to another application', base, leaveInCrm, line()],
    ['becomes a limit', base, catalog({}, { people: ['hr.enabled', 'limit:hr.leave', 'hr.shifts'] }), line()],
  ])('refuses with 409 and the number of subscriptions when it %s', async (_case, published, candidate, stored) => {
    const { client, query } = storing([stored], [stored, line(undefined, 'APP-CRM')], [line(undefined, 'APP-CRM')])
    const error = await refusalOf(client, published, candidate)
    expect(error).toBeInstanceOf(CatalogGateError)
    expect(error).toMatchObject({ code: 'catalog_feature_removed', status: 409, affected_count: 2, message: 'catalog_feature_removed: hr.leave of people is used by 2 subscription(s)' })
    expect(query).toHaveBeenCalledTimes(1)
  })

  it('counts a subscription once however many of its lines and features are concerned, and names every key', async () => {
    const onlyPeople = catalog({}, { people: ['hr.enabled'] })
    expect(await refusalOf(storing([line(), line([])]).client, base, onlyPeople)).toMatchObject({
      code: 'catalog_feature_removed', affected_count: 1,
      message: 'catalog_feature_removed: hr.leave of people is used by 1 subscription(s); hr.shifts of people is used by 1 subscription(s)',
    })
  })

  it('refuses when the whole application goes', async () => {
    const error = await refusalOf(storing([line()]).client, base, withoutPeople)
    expect(error).toMatchObject({ code: 'catalog_feature_removed', status: 409, affected_count: 1 })
    expect((error as Error).message).toContain('hr.enabled of people is used by 1 subscription(s)')
  })

  describe('of the base application', () => {
    const core = ['chat.enabled', 'meetings.enabled']
    const withCore = catalog({}, { core })
    const meetingsInCrm = catalog({}, { core: ['chat.enabled'], crm: ['crm.enabled', 'meetings.enabled'] })

    it.each([['with a mapping', MAPPING], ['without a mapping', undefined]])('refuses for every subscription, whatever its lines, %s', async (_case, mapping) => {
      await expect(assertReleaseCompatible(storing([line()], [line(undefined, 'APP-UNKNOWN')]).client, withCore, meetingsInCrm, mapping)).rejects.toMatchObject({
        code: 'catalog_feature_removed', status: 409, affected_count: 2,
        message: 'catalog_feature_removed: meetings.enabled of core is included for every subscription, now 2 subscription(s)',
      })
    })

    it('passes while no subscription is stored', async () => {
      await expect(assertReleaseCompatible(storing().client, withCore, meetingsInCrm, undefined)).resolves.toBeUndefined()
    })

    it('counts the subscriptions of two applications together', async () => {
      const both = catalog({}, { core: ['chat.enabled'], people: ['hr.enabled', 'hr.shifts'] })
      expect(await refusalOf(storing([line()], [line(undefined, 'APP-CRM')]).client, withCore, both)).toMatchObject({
        affected_count: 2,
        message: 'catalog_feature_removed: meetings.enabled of core is included for every subscription, now 2 subscription(s); hr.leave of people is used by 1 subscription(s)',
      })
    })
  })

  describe('beside a base boolean that becomes a module', () => {
    const crmWithExport = catalog({}, { crm: ['crm.enabled', 'crm.export'] })

    it('leaves the module rule to judge a subscription the removal does not concern', async () => {
      expect(await refusalOf(storing([line([])]).client, crmWithExport, declared)).toMatchObject({ code: 'module_declaration_blocked', status: 422, detail: { app: 'people', feature: 'hr.leave', subscriptions: '1' } })
    })

    it('wins when both concern the same subscription', async () => {
      expect(await refusalOf(storing([line([]), line(undefined, 'APP-CRM')]).client, crmWithExport, declared)).toMatchObject({ code: 'catalog_feature_removed', affected_count: 1 })
    })
  })

  it.each<[string, CatalogApplication[], CatalogApplication[], Line[]]>([
    ['no line of the application', base, withoutLeave, [line(undefined, 'APP-CRM')]],
    ['a line whose code the mapping does not name', base, withoutLeave, [line(undefined, 'APP-UNKNOWN')]],
    ['a line that buys no application', base, withoutLeave, [line(undefined, 'SETUP-FEE')]],
    ['a boolean that becomes a module of the same application', base, declared, [line()]],
  ])('passes with %s', async (_case, published, candidate, lines) => {
    await expect(assertReleaseCompatible(storing(lines).client, published, candidate, MAPPING)).resolves.toBeUndefined()
  })

  it.each<[string, CatalogApplication[], CatalogApplication[]]>([
    ['there is no release yet', [], withoutLeave],
    ['nothing is removed', base, base],
    ['a boolean is only added', withoutLeave, base],
  ])('passes without reading the subscriptions while %s', async (_case, published, candidate) => {
    const { client, query } = storing([line()])
    await expect(assertReleaseCompatible(client, published, candidate, undefined)).resolves.toBeUndefined()
    expect(query).not.toHaveBeenCalled()
  })

  it('names the missing mapping while any subscription is stored, options or none, and passes when none is', async () => {
    await expect(assertReleaseCompatible(storing([line()]).client, base, withoutLeave, undefined)).rejects.toMatchObject({ code: 'billing_source_mapping_missing', status: 409 })
    await expect(assertReleaseCompatible(storing().client, base, withoutLeave, undefined)).resolves.toBeUndefined()
  })
})
