import { readdirSync, readFileSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { FinanceAccountListSchema, JournalEntryDetailSchema } from '@liwan/contracts'
import { financeAccountingPreviewData } from '../../../../e2e/finance-accounting-ui-preview-data.mjs'

// The finance accounting locale keys and the accounting preview data. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py.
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

const FILES = [
  ...sources('pages/finance/accounting'),
  ...sources('components/finance/accounting'),
  'components/finance/AccountPicker.vue',
  'composables/finance/useFinanceEntries.ts',
  'composables/finance/useFinanceAccounts.ts',
]

function leafKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix]
  return Object.entries(value).flatMap(([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key))
}
const locale = (code: string) => JSON.parse(readFileSync(resolve(locales, `${code}/finance-accounting.json`), 'utf8')) as Record<string, unknown>

describe('the finance accounting locale', () => {
  it('has the same keys in Arabic and English', () => {
    expect(leafKeys(locale('en')).sort()).toEqual(leafKeys(locale('ar')).sort())
  })

  it('has no unused key and no missing key', () => {
    const source = FILES.map(read).join('\n')
    const keys = leafKeys(locale('ar')).map(key => key.replace(/^financeAccounting\./, ''))
    const used = (key: string) => {
      const parent = key.split('.').slice(0, -1).join('.')
      return source.includes(`financeAccounting.${key}`) || source.includes(`financeAccounting.${parent}.\${`)
    }
    expect(keys.filter(key => !used(key))).toEqual([])
    const literal = [...source.matchAll(/financeAccounting\.([A-Za-z.]+[A-Za-z])['`"]/g)].map(match => match[1]!)
    expect(literal.filter(key => !keys.includes(key))).toEqual([])
  })
})

describe('the accounting preview data', () => {
  const serve = (path: string, search = '') => financeAccountingPreviewData(path, new URL(`http://mock${path}${search}`))
  const all = (path: string, search = '') => serve(path, search) as { items: Array<{ id: number }>; total: number }

  it('serves entries and accounts that satisfy the contracts, balanced', () => {
    for (const { id } of all('/api/v1/finance/entries', '?limit=100').items) {
      const entry = JournalEntryDetailSchema.parse(serve(`/api/v1/finance/entries/${id}`))
      const sum = (pick: (line: { debit: number; credit: number }) => number) => entry.lines.reduce((total, line) => total + pick(line), 0)
      expect(sum(line => line.debit)).toBe(sum(line => line.credit))
    }
    expect(FinanceAccountListSchema.parse(all('/api/v1/finance/accounts', '?limit=100')).total).toBeGreaterThan(25)
  })

  it('reports the filtered total, not the page size', () => {
    expect(all('/api/v1/finance/entries', '?state=draft&limit=1')).toMatchObject({ total: 3, items: [{ state: 'draft' }] })
    expect(all('/api/v1/finance/entries', '?date_from=2026-10-01').total).toBe(4)
    expect(all('/api/v1/finance/accounts', '?account_type=expense').total).toBe(5)
  })
})
