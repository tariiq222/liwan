import { readdirSync, readFileSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { FinanceAnalyticAccountListSchema, FinanceAnalyticAccountSchema, FinanceAnalyticPlanListSchema, FinanceAnalyticPlanSchema, FinanceAnalyticReportLineListSchema, FinanceAnalyticReportSchema } from '@liwan/contracts'
import { financeAnalyticPreviewData } from '../../../../e2e/finance-analytic-ui-preview-data.mjs'

// The finance analytic locale keys and the analytic preview data. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py.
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

const ANALYTIC_PAGES = [
  'pages/settings/apps/finance/analytic-plans/new.vue',
  'pages/settings/apps/finance/analytic-plans/[id]/edit.vue',
  'pages/settings/apps/finance/analytic-accounts/new.vue',
  'pages/settings/apps/finance/analytic-accounts/[id]/edit.vue',
]

const FILES = [
  ...sources('components/finance/analytic'),
  ...ANALYTIC_PAGES,
  'components/finance/reports/AnalyticTable.vue',
  'composables/finance/useFinanceAnalytic.ts',
]

function leafKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix]
  return Object.entries(value).flatMap(([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key))
}
const locale = (code: string) => JSON.parse(readFileSync(resolve(locales, `${code}/finance-analytic.json`), 'utf8')) as Record<string, unknown>

describe('the finance analytic locale', () => {
  it('has the same keys in Arabic and English', () => {
    expect(leafKeys(locale('en')).sort()).toEqual(leafKeys(locale('ar')).sort())
  })

  it('has no unused key and no missing key', () => {
    const source = FILES.map(read).join('\n')
    const keys = leafKeys(locale('ar')).map(key => key.replace(/^financeAnalytic\./, ''))
    const used = (key: string) => {
      const parent = key.split('.').slice(0, -1).join('.')
      const leaf = key.split('.').at(-1)!
      return source.includes(`financeAnalytic.${key}`) || source.includes(`financeAnalytic.${parent}.\${`) || (source.includes(`financeAnalytic.${parent}.`) && source.includes(`${leaf}Title`)) || source.includes(`${leaf}Description`)
    }
    expect(keys.filter(key => !used(key))).toEqual([])
    const literal = [...source.matchAll(/financeAnalytic\.([A-Za-z.]+[A-Za-z])['`"]/g)].map(match => match[1]!)
    expect(literal.filter(key => !keys.includes(key))).toEqual([])
  })
})

describe('the analytic preview data', () => {
  const serve = (path: string, search = '') => financeAnalyticPreviewData(path, new URL(`http://mock${path}${search}`))
  const all = (path: string, search = '') => serve(path, search) as { items: Array<{ id: number }>; total: number }

  it('serves plans, cost centers, the report and its lines, all satisfying the contracts', () => {
    expect(FinanceAnalyticPlanListSchema.parse(all('/api/v1/finance/analytic-plans')).total).toBe(3)
    expect(FinanceAnalyticPlanSchema.parse(serve('/api/v1/finance/analytic-plans/2')).id).toBe(2)
    expect(FinanceAnalyticAccountListSchema.parse(all('/api/v1/finance/analytic-accounts', '?archived=true')).total).toBe(2)
    expect(FinanceAnalyticAccountSchema.parse(serve('/api/v1/finance/analytic-accounts/5')).id).toBe(5)
    const report = FinanceAnalyticReportSchema.parse(serve('/api/v1/finance/reports/analytic', '?date_from=2026-10-01&date_to=2026-10-31'))
    expect(report.totals.net).toBe(report.totals.income - report.totals.expense)
    for (const row of report.accounts) {
      const lines = FinanceAnalyticReportLineListSchema.parse(serve('/api/v1/finance/reports/analytic/lines', `?account_id=${row.account.id}&date_from=2026-10-01&date_to=2026-10-31`))
      expect(lines.items.reduce((total, line) => total + line.amount, 0)).toBe(row.net)
    }
  })

  it('reports the filtered total, not the page size', () => {
    expect(all('/api/v1/finance/analytic-accounts', '?plan_id=2&limit=1')).toMatchObject({ total: 3, items: [{ id: 5 }] })
    expect(all('/api/v1/finance/analytic-accounts', '?q=jed').total).toBe(1)
    expect(all('/api/v1/finance/analytic-accounts', '?archived=false').total).toBe(10)
    expect(FinanceAnalyticReportSchema.parse(serve('/api/v1/finance/reports/analytic', '?plan_id=2')).accounts.every(row => row.plan.id === 2)).toBe(true)
  })
})
