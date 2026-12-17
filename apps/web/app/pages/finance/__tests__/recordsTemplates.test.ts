import { readdirSync, readFileSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The finance setup record locale keys. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py.
const app = resolve(import.meta.dirname, '../../..')
const locales = resolve(app, '../i18n/locales')
const read = (path: string) => readFileSync(resolve(app, path), 'utf8')

function sources(dir: string): string[] {
  return readdirSync(resolve(app, dir)).flatMap(name => {
    const path = `${dir}/${name}`
    if (statSync(resolve(app, path)).isDirectory()) return name === '__tests__' ? [] : sources(path)
    return /\.(vue|ts)$/.test(name) ? [path] : []
  })
}

const RESOURCES = ['accounts', 'journals', 'taxes', 'fiscal-positions', 'payment-terms', 'asset-profiles'] as const
const LIST_PAGES = RESOURCES.map(name => `pages/settings/apps/finance/${name}/index.vue`)
const CREATE_PAGES = RESOURCES.map(name => `pages/settings/apps/finance/${name}/new.vue`)
const EDIT_PAGES = RESOURCES.map(name => `pages/settings/apps/finance/${name}/[id]/edit.vue`)
const DETAIL_PAGES = ['pages/settings/apps/finance/fiscal-positions/[id]/index.vue']
const PAGES = [...LIST_PAGES, ...CREATE_PAGES, ...DETAIL_PAGES, ...EDIT_PAGES]
const FILES = [...PAGES, ...sources('components/finance/records'), 'composables/finance/useFinanceRecords.ts', 'composables/finance/useFiscalPositions.ts']

function leafKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix]
  return Object.entries(value).flatMap(([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key))
}
const locale = (code: string) => JSON.parse(readFileSync(resolve(locales, `${code}/finance-records.json`), 'utf8')) as Record<string, unknown>

describe('the finance setup record locale', () => {
  it('has the same keys in Arabic and English', () => {
    expect(leafKeys(locale('en')).sort()).toEqual(leafKeys(locale('ar')).sort())
  })

  it('has every key the sources name literally', () => {
    const source = FILES.map(read).join('\n')
    const keys = leafKeys(locale('ar'))
    const literal = [...source.matchAll(/financeRecords\.([A-Za-z]+(?:\.[A-Za-z]+)+)['`"]/g)].map(match => `financeRecords.${match[1]}`)
    expect(literal.filter(key => !keys.includes(key))).toEqual([])
  })
})
