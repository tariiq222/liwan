import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { loadMapping, mapLines, packOf } from '../mapping.js'
import { MAPPING } from './support.js'

const line = (product_code: string, quantity = 1) => ({ product_code, quantity })

describe('billing source mapping file', () => {
  const write = (content: unknown) => {
    const path = join(mkdtempSync(join(tmpdir(), 'billing-source-mapping-')), 'mapping.json')
    writeFileSync(path, typeof content === 'string' ? content : JSON.stringify(content))
    return path
  }

  it('loads a valid file', () => {
    expect(loadMapping(write(MAPPING))).toEqual(MAPPING)
  })

  it('refuses an unknown key, a bad product and a bad version, naming the path and never a value', () => {
    for (const bad of [{ ...MAPPING, extra: 'secret-value' }, { ...MAPPING, version: 2 },
      { ...MAPPING, products: { X: { kind: 'users', per_unit: 0 } } }, { ...MAPPING, products: { X: { kind: 'app', app: 'crm', secret: 'secret-value' } } }]) {
      const failure = (() => { try { loadMapping(write(bad)) } catch (error) { return error as Error } })()
      expect(failure).toBeInstanceOf(Error)
      expect(failure!.message).not.toContain('secret-value')
    }
  })

  it('refuses an unreadable file and a file that is not JSON', () => {
    expect(() => loadMapping('/nonexistent/mapping.json')).toThrow('unreadable or not JSON')
    expect(() => loadMapping(write('{'))).toThrow('unreadable or not JSON')
  })
})

describe('mapLines', () => {
  it('adds the base and the lines: an application grants once whatever its quantity, capacity lines multiply', () => {
    const { mapped: { choices: _choices, ...mapped }, unmapped } = mapLines(MAPPING, [line('APP-PEOPLE', 4), line('APP-CRM'), line('APP-CRM', 2), line('USERS-EXTRA', 5), line('BRANCH-EXTRA', 2), line('STORAGE-10GB', 3), line('SETUP-FEE')])
    expect(unmapped).toEqual([])
    expect(mapped).toEqual({ apps: ['crm', 'people'], users: 3 + 10, storageMb: 10240 + 3 * 10240, extraBranches: 2 })
  })

  it('carries the options of every line as they came, with the application the line buys', () => {
    const { mapped } = mapLines(MAPPING, [{ ...line('APP-PEOPLE'), options: ['fieldwork.maps'] }, { ...line('APP-PEOPLE'), options: [] }, line('APP-CRM'), { ...line('USERS-EXTRA'), options: ['fieldwork.maps'] }])
    expect(mapped.choices).toEqual([{ app: 'people', options: ['fieldwork.maps'], limits: undefined }, { app: 'people', options: [], limits: undefined },
      { app: 'crm', options: undefined, limits: undefined }, { app: null, options: ['fieldwork.maps'], limits: undefined }])
    expect(mapped.apps).toEqual(['crm', 'people'])
  })

  it('carries the limit overrides of every line as they came', () => {
    const mapping = { ...MAPPING, products: { ...MAPPING.products, 'APP-INBOX': { kind: 'app' as const, app: 'inbox' } } }
    const { mapped } = mapLines(mapping, [{ ...line('APP-INBOX'), limits: { 'inbox.channels': 2 } }, line('USERS-EXTRA')])
    expect(mapped.choices).toEqual([{ app: 'inbox', options: undefined, limits: { 'inbox.channels': 2 } }, { app: null, options: undefined, limits: undefined }])
  })

  it('never drops or grants an unmapped code, and a pack code on a subscription line counts as unmapped there', () => {
    const { mapped, unmapped } = mapLines(MAPPING, [line('APP-CRM'), line('APP-NEW'), line('AI-CREDIT-100'), line('STORAGE-PACK-10GB'), line('APP-NEW')])
    expect(unmapped).toEqual(['AI-CREDIT-100', 'APP-NEW', 'STORAGE-PACK-10GB'])
    expect(mapped.apps).toEqual(['crm'])
  })

  it('does not read a code that names an Object prototype member as mapped', () => {
    expect(mapLines(MAPPING, [line('constructor'), line('__proto__')]).unmapped).toEqual(['__proto__', 'constructor'])
  })
})

describe('packOf', () => {
  it('names the pack kinds, the other mapped kinds and the unknown codes', () => {
    expect(packOf(MAPPING, 'AI-CREDIT-100')).toEqual({ kind: 'ai', perUnit: 100000 })
    expect(packOf(MAPPING, 'STORAGE-PACK-10GB')).toEqual({ kind: 'storage', perUnit: 10240 })
    expect(packOf(MAPPING, 'APP-CRM')).toBe('other')
    expect(packOf(MAPPING, 'SETUP-FEE')).toBe('other')
    expect(packOf(MAPPING, 'NOPE')).toBe('unmapped')
    expect(packOf(MAPPING, 'constructor')).toBe('unmapped')
  })
})
