import { readdirSync, readFileSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { FinanceBudgetDetailSchema, FinanceBudgetListSchema, FinanceBudgetVsActualSchema } from '@liwan/contracts'
import { financeBudgetsPreviewData } from '../../../../e2e/finance-budgets-ui-preview-data.mjs'

// The finance budgets locale keys and the budgets preview data. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py.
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
  ...sources('pages/finance/budgets'),
  ...sources('components/finance/budgets'),
  'composables/finance/useFinanceBudgets.ts',
]

function leafKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix]
  return Object.entries(value).flatMap(([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key))
}
const locale = (code: string) => JSON.parse(readFileSync(resolve(locales, `${code}/finance-budgets.json`), 'utf8')) as Record<string, unknown>

describe('the finance budgets locale', () => {
  it('has the same keys in Arabic and English', () => {
    expect(leafKeys(locale('en')).sort()).toEqual(leafKeys(locale('ar')).sort())
  })

  it('has no unused key and no missing key', () => {
    const source = FILES.map(read).join('\n')
    const keys = leafKeys(locale('ar')).map(key => key.replace(/^financeBudgets\./, ''))
    const used = (key: string) => {
      const parent = key.split('.').slice(0, -1).join('.')
      return source.includes(`financeBudgets.${key}`) || source.includes(`financeBudgets.${parent}.\${`)
    }
    expect(keys.filter(key => !used(key))).toEqual([])
    const literal = [...source.matchAll(/financeBudgets\.([A-Za-z.]+[A-Za-z])['`"]/g)].map(match => match[1]!)
    expect(literal.filter(key => !keys.includes(key))).toEqual([])
  })
})

describe('the budgets preview data', () => {
  const serve = (path: string, search = '') => financeBudgetsPreviewData(path, new URL(`http://mock${path}${search}`))
  const list = (search = '') => FinanceBudgetListSchema.parse(serve('/api/v1/finance/budgets', search))

  it('serves budgets in every state whose line count matches their lines', () => {
    const { items, total } = list('?limit=100')
    expect(total).toBe(6)
    expect(new Set(items.map(item => item.state))).toEqual(new Set(['draft', 'confirmed', 'cancelled']))
    for (const item of items) {
      const detail = FinanceBudgetDetailSchema.parse(serve(`/api/v1/finance/budgets/${item.id}`))
      expect(detail.lines.length).toBe(item.line_count)
      expect(detail.lines.length).toBeGreaterThanOrEqual(4)
      expect(detail.lines.length).toBeLessThanOrEqual(8)
    }
  })

  it('reports the filtered total, not the page size', () => {
    expect(list('?state=confirmed&limit=1')).toMatchObject({ total: 3, items: [{ state: 'confirmed' }] })
    expect(list('?q=2027').total).toBe(2)
  })

  it('compares every budget with consistent totals and both outcomes', () => {
    let favorable = 0
    let unfavorable = 0
    for (const { id } of list('?limit=100').items) {
      const report = FinanceBudgetVsActualSchema.parse(serve('/api/v1/finance/reports/budget-vs-actual', `?budget_id=${id}`))
      const sum = (nature: 'debit' | 'credit', pick: (line: { budget: number; actual: number }) => number) =>
        report.lines.filter(line => line.nature === nature).reduce((total, line) => total + pick(line), 0)
      expect(report.totals.debit.budget).toBe(sum('debit', line => line.budget))
      expect(report.totals.credit.actual).toBe(sum('credit', line => line.actual))
      expect(report.totals.net.budget).toBe(report.totals.credit.budget - report.totals.debit.budget)
      for (const line of report.lines) {
        expect(line.variance).toBe(Math.round((line.budget - line.actual) * 100) / 100)
        if (line.favorable) favorable += 1
        else unfavorable += 1
      }
    }
    expect(favorable).toBeGreaterThan(0)
    expect(unfavorable).toBeGreaterThan(0)
  })
})
