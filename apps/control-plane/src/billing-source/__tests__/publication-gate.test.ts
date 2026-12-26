import { describe, expect, it, vi } from 'vitest'
import type { CatalogApplication } from '@liwan/commercial-contracts'
import { catalogApplicationsFromSolution } from '@liwan/commercial-contracts/server'
import { mapLines, type Queryable } from '../mapping.js'
import { assertModulesListed, blockedModules, ModuleDeclarationError, type StoredChoices } from '../publication-gate.js'
import { MAPPING } from './support.js'

const LEAVE = { 'hr.leave': { parent: 'hr.enabled' } }

/** A catalog that sells people and crm; `modules` are the keys of each application that name a parent. */
const catalog = (modules: Record<string, { parent: string }>, keys: { people?: string[]; crm?: string[] } = {}): CatalogApplication[] => catalogApplicationsFromSolution({
  schema_version: 1,
  tiers: [
    { id: 'people', sellable: true, modules: [], features: (keys.people ?? ['hr.enabled', 'hr.leave', 'hr.shifts']).map(key => `boolean:${key}`), feature_modules: modules },
    { id: 'crm', sellable: true, modules: [], features: (keys.crm ?? ['crm.enabled']).map(key => `boolean:${key}`), feature_modules: modules },
  ],
}, 'v1')

type Line = { product_code: string; quantity: number; free_until: null; options?: string[] }
const line = (options?: string[], product_code = 'APP-PEOPLE'): Line => ({ product_code, quantity: 1, free_until: null, ...(options ? { options } : {}) })
const subscription = (subscriptionId: string, lines: Line[], status = 'active'): StoredChoices => ({ subscriptionId, status, choices: mapLines(MAPPING, lines).mapped.choices })

const base = catalog({})
const declared = catalog(LEAVE)

describe('blockedModules', () => {
  it('names a base boolean that becomes a module and every subscription whose options leave it out', () => {
    expect(blockedModules(base, declared, [subscription('41', [line(['hr.shifts'])]), subscription('42', [line([])]), subscription('43', [line(['hr.leave'])])]))
      .toEqual([{ app: 'people', feature: 'hr.leave', subscriptions: ['41', '42'] }])
  })

  it.each(['founding', 'active', 'suspended'])('counts a %s subscription', status => {
    expect(blockedModules(base, declared, [subscription('41', [line([])], status)])).toHaveLength(1)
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
    ['an ended subscription', base, declared, subscription('41', [line([])], 'ended')],
    ['a line of another application', base, declared, subscription('41', [line([], 'APP-CRM')])],
    ['a code the mapping does not name', base, declared, subscription('41', [line([], 'APP-UNKNOWN')])],
    ['a key the published release does not have', catalog({}, { people: ['hr.enabled', 'hr.shifts'] }), declared, subscription('41', [line([])])],
    ['a key that already is a module', declared, declared, subscription('41', [line([])])],
    ['a key that stays a base boolean', base, base, subscription('41', [line([])])],
    ['a key that becomes a module of another application', base, catalog(LEAVE, { people: ['hr.enabled', 'hr.shifts'], crm: ['crm.enabled', 'hr.leave'] }), subscription('41', [line([])])],
  ])('is not blocked by %s', (_case, published, candidate, stored) => {
    expect(blockedModules(published, candidate, [stored])).toEqual([])
  })
})

describe('assertModulesListed', () => {
  /** Answers the one read of the gate, the stored subscriptions, and counts it. */
  const clientOf = (...lines: Line[]) => {
    const query = vi.fn(async () => ({ rows: [{ id: '41', status: 'active', lines }] }))
    return { query, client: { query } as unknown as Queryable }
  }

  it('refuses with 422 and the application, the feature and the count, in the body and in the message', async () => {
    const error = await assertModulesListed(clientOf(line([])).client, base, declared, MAPPING).then(() => undefined, (reason: unknown) => reason)
    expect(error).toBeInstanceOf(ModuleDeclarationError)
    expect(error).toMatchObject({
      code: 'module_declaration_blocked', status: 422, detail: { app: 'people', feature: 'hr.leave', subscriptions: '1' },
      issues: [{ code: 'module_declaration_blocked', field: 'hr.leave', affected_count: 1 }],
      message: 'module_declaration_blocked: hr.leave of people is missing from the options of 1 subscription(s)',
    })
  })

  it.each<[string, CatalogApplication[], CatalogApplication[]]>([['there is no release yet', [], declared], ['no base boolean becomes a module', declared, declared]])('passes without reading the subscriptions while %s', async (_case, published, candidate) => {
    const { client, query } = clientOf(line([]))
    await expect(assertModulesListed(client, published, candidate, undefined)).resolves.toBeUndefined()
    expect(query).not.toHaveBeenCalled()
  })

  it('names the missing mapping when stored lines carry options, and passes when none does', async () => {
    const unmapped = assertModulesListed(clientOf(line(), line(['hr.leave'])).client, base, declared, undefined)
    await expect(unmapped).rejects.toThrow('LIWAN_BILLING_SOURCE_MAPPING is not configured')
    await expect(unmapped).rejects.not.toBeInstanceOf(ModuleDeclarationError)
    await expect(assertModulesListed(clientOf(line()).client, base, declared, undefined)).resolves.toBeUndefined()
  })
})
