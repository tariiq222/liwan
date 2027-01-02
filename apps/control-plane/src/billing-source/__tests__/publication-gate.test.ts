import { describe, expect, it, vi } from 'vitest'
import type { CatalogApplication } from '@liwan/commercial-contracts'
import { catalogApplicationsFromSolution } from '@liwan/commercial-contracts/server'
import { CatalogGateError } from '../../commercial/catalog-gate.js'
import { mapLines, type Queryable } from '../mapping.js'
import { assertReleaseCompatible, blockedModules, ModuleDeclarationError, type StoredChoices } from '../publication-gate.js'
import { MAPPING } from './support.js'

const MAPS = { 'fieldwork.maps': { parent: 'fieldwork.enabled' } }
const descriptor = (key: string) => key.includes(':') ? key : `boolean:${key}`

/** A catalog that sells people and crm, with a core when its keys are given; a key is a boolean unless it says its kind, and `modules` are the keys of each application that name a parent. */
const catalog = (modules: Record<string, { parent: string }>, keys: { people?: string[]; crm?: string[]; core?: string[] } = {}): CatalogApplication[] => catalogApplicationsFromSolution({
  schema_version: 1,
  tiers: [
    ...(keys.core ? [{ id: 'core', modules: [], features: keys.core.map(descriptor) }] : []),
    { id: 'people', sellable: true, modules: [], features: (keys.people ?? ['fieldwork.enabled', 'fieldwork.maps', 'fieldwork.routes']).map(descriptor), feature_modules: modules },
    { id: 'crm', sellable: true, modules: [], features: (keys.crm ?? ['crm.enabled']).map(descriptor), feature_modules: modules },
  ],
}, 'v1')

type Line = { product_code: string; quantity: number; free_until: null; options?: string[]; limits?: Record<string, number> }
const line = (options?: string[], product_code = 'APP-PEOPLE'): Line => ({ product_code, quantity: 1, free_until: null, ...(options ? { options } : {}) })
const subscription = (subscriptionId: string, lines: Line[]): StoredChoices => ({ subscriptionId, choices: mapLines(MAPPING, lines).mapped.choices })

const base = catalog({})
const declared = catalog(MAPS)

describe('blockedModules', () => {
  it('names a base boolean that becomes a module and every subscription whose options leave it out', () => {
    expect(blockedModules(base, declared, [subscription('41', [line(['fieldwork.routes'])]), subscription('42', [line([])]), subscription('43', [line(['fieldwork.maps'])])]))
      .toEqual([{ app: 'people', feature: 'fieldwork.maps', subscriptions: ['41', '42'] }])
  })

  it('names every module the candidate declares too early', () => {
    const both = catalog({ ...MAPS, 'fieldwork.routes': { parent: 'fieldwork.enabled' } })
    expect(blockedModules(base, both, [subscription('41', [line(['fieldwork.routes'])]), subscription('42', [line([])])])).toEqual([
      { app: 'people', feature: 'fieldwork.maps', subscriptions: ['41', '42'] },
      { app: 'people', feature: 'fieldwork.routes', subscriptions: ['42'] },
    ])
  })

  it.each<[string, Line[]]>([
    ['two lines that both leave the key out', [line(['fieldwork.routes']), line([])]],
    ['a line without options beside one that leaves the key out', [line(), line(['fieldwork.routes'])]],
    ['a line that leaves the key out beside a code the mapping does not name', [line(['fieldwork.routes']), line(['fieldwork.maps'], 'APP-UNKNOWN')]],
  ])('counts a subscription once for %s', (_case, lines) => {
    expect(blockedModules(base, declared, [subscription('41', lines)])).toEqual([{ app: 'people', feature: 'fieldwork.maps', subscriptions: ['41'] }])
  })

  it.each<[string, CatalogApplication[], CatalogApplication[], StoredChoices]>([
    ['a line without options', base, declared, subscription('41', [line()])],
    ['a line that lists the key', base, declared, subscription('41', [line(['fieldwork.maps'])])],
    ['two lines of which one lists the key', base, declared, subscription('41', [line(['fieldwork.maps']), line(['fieldwork.routes'])])],
    ['a line without options beside one that lists the key', base, declared, subscription('41', [line(), line(['fieldwork.maps'])])],
    ['a line of another application', base, declared, subscription('41', [line([], 'APP-CRM')])],
    ['a code the mapping does not name', base, declared, subscription('41', [line([], 'APP-UNKNOWN')])],
    ['a key the published release does not have', catalog({}, { people: ['fieldwork.enabled', 'fieldwork.routes'] }), declared, subscription('41', [line([])])],
    ['a key that already is a module', declared, declared, subscription('41', [line([])])],
    ['a key that stays a base boolean', base, base, subscription('41', [line([])])],
    ['an application the candidate no longer has', base, declared.filter(({ id }) => id !== 'people'), subscription('41', [line([])])],
    ['a key that becomes a module of another application', base, catalog(MAPS, { people: ['fieldwork.enabled', 'fieldwork.routes'], crm: ['crm.enabled', 'fieldwork.maps'] }), subscription('41', [line([])])],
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
      code: 'module_declaration_blocked', status: 422, detail: { app: 'people', feature: 'fieldwork.maps', subscriptions: '1' },
      issues: [{ code: 'module_declaration_blocked', field: 'fieldwork.maps', affected_count: 1 }],
      message: 'module_declaration_blocked: fieldwork.maps of people is missing from the options of 1 subscription(s)',
    })
  })

  it.each<[string, CatalogApplication[], CatalogApplication[]]>([['there is no release yet', [], declared], ['no base boolean becomes a module', declared, declared]])('passes without reading the subscriptions while %s', async (_case, published, candidate) => {
    const { client, query } = clientOf(line([]))
    await expect(assertReleaseCompatible(client, published, candidate, undefined)).resolves.toBeUndefined()
    expect(query).not.toHaveBeenCalled()
  })

  it('names the missing mapping when stored lines carry options, and passes when none does', async () => {
    await expect(assertReleaseCompatible(clientOf(line(), line(['fieldwork.maps'])).client, base, declared, undefined)).rejects.toMatchObject({
      code: 'billing_source_mapping_missing', status: 409,
      message: 'LIWAN_BILLING_SOURCE_MAPPING is not configured: the stored subscriptions cannot be checked against the release',
    })
    await expect(assertReleaseCompatible(clientOf(line()).client, base, declared, undefined)).resolves.toBeUndefined()
  })
})

describe('assertReleaseCompatible, a boolean an application loses', () => {
  const withoutMaps = catalog({}, { people: ['fieldwork.enabled', 'fieldwork.routes'] })
  const mapsInCrm = catalog({}, { people: ['fieldwork.enabled', 'fieldwork.routes'], crm: ['crm.enabled', 'fieldwork.maps'] })
  const withoutPeople = base.filter(({ id }) => id !== 'people')
  const refusalOf = (client: Queryable, published: CatalogApplication[], candidate: CatalogApplication[]) =>
    assertReleaseCompatible(client, published, candidate, MAPPING).then(() => undefined, (reason: unknown) => reason)

  it.each<[string, CatalogApplication[], CatalogApplication[], Line]>([
    ['is deleted, for a line without options', base, withoutMaps, line()],
    ['is deleted, for a line whose options list it', base, withoutMaps, line(['fieldwork.maps'])],
    ['is deleted, for a line whose options leave it out', base, withoutMaps, line([])],
    ['was a module', declared, withoutMaps, line(['fieldwork.maps'])],
    ['moves to another application', base, mapsInCrm, line()],
    ['becomes a limit', base, catalog({}, { people: ['fieldwork.enabled', 'limit:fieldwork.maps', 'fieldwork.routes'] }), line()],
  ])('refuses with 409 and the number of subscriptions when it %s', async (_case, published, candidate, stored) => {
    const { client, query } = storing([stored], [stored, line(undefined, 'APP-CRM')], [line(undefined, 'APP-CRM')])
    const error = await refusalOf(client, published, candidate)
    expect(error).toBeInstanceOf(CatalogGateError)
    expect(error).toMatchObject({ code: 'catalog_feature_removed', status: 409, affected_count: 2, message: 'catalog_feature_removed: fieldwork.maps of people is used by 2 subscription(s)' })
    expect(query).toHaveBeenCalledTimes(1)
  })

  it('counts a subscription once however many of its lines and features are concerned, and names every key', async () => {
    const onlyPeople = catalog({}, { people: ['fieldwork.enabled'] })
    expect(await refusalOf(storing([line(), line([])]).client, base, onlyPeople)).toMatchObject({
      code: 'catalog_feature_removed', affected_count: 1,
      message: 'catalog_feature_removed: fieldwork.maps of people is used by 1 subscription(s); fieldwork.routes of people is used by 1 subscription(s)',
    })
  })

  it('refuses when the whole application goes', async () => {
    const error = await refusalOf(storing([line()]).client, base, withoutPeople)
    expect(error).toMatchObject({ code: 'catalog_feature_removed', status: 409, affected_count: 1 })
    expect((error as Error).message).toContain('fieldwork.enabled of people is used by 1 subscription(s)')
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
      const both = catalog({}, { core: ['chat.enabled'], people: ['fieldwork.enabled', 'fieldwork.routes'] })
      expect(await refusalOf(storing([line()], [line(undefined, 'APP-CRM')]).client, withCore, both)).toMatchObject({
        affected_count: 2,
        message: 'catalog_feature_removed: meetings.enabled of core is included for every subscription, now 2 subscription(s); fieldwork.maps of people is used by 1 subscription(s)',
      })
    })
  })

  describe('beside a base boolean that becomes a module', () => {
    const crmWithExport = catalog({}, { crm: ['crm.enabled', 'crm.export'] })

    it('leaves the module rule to judge a subscription the removal does not concern', async () => {
      expect(await refusalOf(storing([line([])]).client, crmWithExport, declared)).toMatchObject({ code: 'module_declaration_blocked', status: 422, detail: { app: 'people', feature: 'fieldwork.maps', subscriptions: '1' } })
    })

    it('wins when both concern the same subscription', async () => {
      expect(await refusalOf(storing([line([]), line(undefined, 'APP-CRM')]).client, crmWithExport, declared)).toMatchObject({ code: 'catalog_feature_removed', affected_count: 1 })
    })
  })

  it.each<[string, CatalogApplication[], CatalogApplication[], Line[]]>([
    ['no line of the application', base, withoutMaps, [line(undefined, 'APP-CRM')]],
    ['a line whose code the mapping does not name', base, withoutMaps, [line(undefined, 'APP-UNKNOWN')]],
    ['a line that buys no application', base, withoutMaps, [line(undefined, 'SETUP-FEE')]],
    ['a boolean that becomes a module of the same application', base, declared, [line()]],
  ])('passes with %s', async (_case, published, candidate, lines) => {
    await expect(assertReleaseCompatible(storing(lines).client, published, candidate, MAPPING)).resolves.toBeUndefined()
  })

  it.each<[string, CatalogApplication[], CatalogApplication[]]>([
    ['there is no release yet', [], withoutMaps],
    ['nothing is removed', base, base],
    ['a boolean is only added', withoutMaps, base],
  ])('passes without reading the subscriptions while %s', async (_case, published, candidate) => {
    const { client, query } = storing([line()])
    await expect(assertReleaseCompatible(client, published, candidate, undefined)).resolves.toBeUndefined()
    expect(query).not.toHaveBeenCalled()
  })

  it('names the missing mapping while any subscription is stored, options or none, and passes when none is', async () => {
    await expect(assertReleaseCompatible(storing([line()]).client, base, withoutMaps, undefined)).rejects.toMatchObject({ code: 'billing_source_mapping_missing', status: 409 })
    await expect(assertReleaseCompatible(storing().client, base, withoutMaps, undefined)).resolves.toBeUndefined()
  })
})

describe('assertReleaseCompatible, a limit an application loses', () => {
  const people = ['fieldwork.enabled', 'fieldwork.maps', 'fieldwork.routes']
  const withSeats = catalog({}, { people: [...people, 'limit:fieldwork.seats', 'limit:fieldwork.sites'] })
  const withoutSeats = catalog({}, { people: [...people, 'limit:fieldwork.sites'] })
  const seatsInCrm = catalog({}, { people: [...people, 'limit:fieldwork.sites'], crm: ['crm.enabled', 'limit:fieldwork.seats'] })
  const limited = (limits: Record<string, number>, product_code = 'APP-PEOPLE'): Line => ({ ...line(undefined, product_code), limits })
  const refusalOf = (client: Queryable, published: CatalogApplication[], candidate: CatalogApplication[]) =>
    assertReleaseCompatible(client, published, candidate, MAPPING).then(() => undefined, (reason: unknown) => reason)

  it.each<[string, CatalogApplication[], number]>([
    ['is deleted', withoutSeats, 5],
    ['is deleted, for a line that sets it to zero', withoutSeats, 0],
    ['is renamed', catalog({}, { people: [...people, 'limit:fieldwork.places', 'limit:fieldwork.sites'] }), 5],
    ['moves to another application', seatsInCrm, 5],
    ['becomes a boolean', catalog({}, { people: [...people, 'fieldwork.seats', 'limit:fieldwork.sites'] }), 5],
  ])('refuses with 409 and the number of subscriptions that set it when it %s', async (_case, candidate, value) => {
    const { client, query } = storing([limited({ 'fieldwork.seats': value })], [limited({ 'fieldwork.seats': value }), line(undefined, 'APP-CRM')], [line()], [limited({})], [limited({ 'fieldwork.sites': 2 })])
    const error = await refusalOf(client, withSeats, candidate)
    expect(error).toBeInstanceOf(CatalogGateError)
    expect(error).toMatchObject({ code: 'catalog_limit_removed', status: 409, affected_count: 2, message: 'catalog_limit_removed: fieldwork.seats of people is set on the lines of 2 subscription(s)' })
    expect(query).toHaveBeenCalledTimes(1)
  })

  it('counts a subscription once however many of its lines and limits are concerned, and names every key', async () => {
    const lines = [limited({ 'fieldwork.seats': 5, 'fieldwork.sites': 2 }), limited({ 'fieldwork.seats': 5 })]
    expect(await refusalOf(storing(lines).client, withSeats, base)).toMatchObject({
      code: 'catalog_limit_removed', affected_count: 1,
      message: 'catalog_limit_removed: fieldwork.seats of people is set on the lines of 1 subscription(s); fieldwork.sites of people is set on the lines of 1 subscription(s)',
    })
  })

  it('is judged after a removed boolean and before a boolean that becomes a module', async () => {
    const lines = [{ ...limited({ 'fieldwork.seats': 5 }), options: [] }]
    const lost = catalog({}, { people: ['fieldwork.enabled', 'fieldwork.routes', 'limit:fieldwork.sites'] })
    expect(await refusalOf(storing(lines).client, withSeats, lost)).toMatchObject({ code: 'catalog_feature_removed', affected_count: 1 })
    expect(await refusalOf(storing(lines).client, withSeats, catalog(MAPS, { people: [...people, 'limit:fieldwork.sites'] }))).toMatchObject({ code: 'catalog_limit_removed', affected_count: 1 })
  })

  it.each<[string, CatalogApplication[], CatalogApplication[], Line[]]>([
    ['a line of the application that sets no limit', withSeats, withoutSeats, [line()]],
    ['a line that sets another limit of the application', withSeats, withoutSeats, [limited({ 'fieldwork.sites': 2 })]],
    ['the key on a line of another application', withSeats, withoutSeats, [limited({ 'fieldwork.seats': 5 }, 'APP-CRM')]],
    ['the key on a line whose code the mapping does not name', withSeats, withoutSeats, [limited({ 'fieldwork.seats': 5 }, 'APP-UNKNOWN')]],
    ['the key on a line that buys no application', withSeats, withoutSeats, [limited({ 'fieldwork.seats': 5 }, 'SETUP-FEE')]],
  ])('passes with %s', async (_case, published, candidate, lines) => {
    await expect(assertReleaseCompatible(storing(lines).client, published, candidate, MAPPING)).resolves.toBeUndefined()
  })

  it.each<[string, CatalogApplication[], CatalogApplication[]]>([
    ['there is no release yet', [], withoutSeats],
    ['a limit is only added', withoutSeats, withSeats],
  ])('passes without reading the subscriptions while %s', async (_case, published, candidate) => {
    const { client, query } = storing([limited({ 'fieldwork.seats': 5 })])
    await expect(assertReleaseCompatible(client, published, candidate, undefined)).resolves.toBeUndefined()
    expect(query).not.toHaveBeenCalled()
  })

  describe('without a mapping', () => {
    it.each<[string, Line]>([
      ['sets the limit', limited({ 'fieldwork.seats': 5 })],
      ['sets the limit to zero, whatever its code', limited({ 'fieldwork.seats': 0 }, 'APP-UNKNOWN')],
    ])('names the missing mapping while a stored line %s', async (_case, stored) => {
      await expect(assertReleaseCompatible(storing([line()], [stored]).client, withSeats, withoutSeats, undefined)).rejects.toMatchObject({ code: 'billing_source_mapping_missing', status: 409 })
    })

    it('passes while no stored line sets the limit, with other limits or with options', async () => {
      const { client } = storing([line()], [limited({})], [limited({ 'fieldwork.sites': 2 })], [line(['fieldwork.maps'])])
      await expect(assertReleaseCompatible(client, withSeats, withoutSeats, undefined)).resolves.toBeUndefined()
    })

    it('still names it for a boolean removed or a module declared by the same release', async () => {
      await expect(assertReleaseCompatible(storing([line()]).client, withSeats, catalog({}, { people: ['fieldwork.enabled'] }), undefined)).rejects.toMatchObject({ code: 'billing_source_mapping_missing' })
      await expect(assertReleaseCompatible(storing([line([])]).client, withSeats, declared, undefined)).rejects.toMatchObject({ code: 'billing_source_mapping_missing' })
    })
  })
})
