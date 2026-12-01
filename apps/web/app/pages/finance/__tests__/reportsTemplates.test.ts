import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { FinanceBalanceSheetSchema, FinanceProfitLossSchema, FinanceZakatBaseSchema } from '@liwan/contracts'
import { financeReportsPreviewData } from '../../../../e2e/finance-reports-ui-preview-data.mjs'

// The finance reports locale keys and the MIS report preview data. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py.
const app = resolve(import.meta.dirname, '../../..')
const read = (path: string) => readFileSync(resolve(app, path), 'utf8')
const TABLES = ['TrialBalanceTable', 'GeneralLedgerTable', 'AgedBalanceTable', 'PartnerStatementTable', 'VatTable', 'WithholdingTable', 'AnalyticTable', 'MisLinesTable', 'CashFlowTable', 'VatReturnTable']
const FILES = ['pages/finance/reports/[report].vue', 'components/finance/reports/ReportView.vue', 'components/finance/reports/ReportFilters.vue', ...TABLES.map(name => `components/finance/reports/${name}.vue`), 'components/finance/reports/ZakatBaseTable.vue', 'components/finance/reports/VatReturnItems.vue', 'components/finance/reports/ZakatAdjustments.vue', 'components/finance/reports/ZakatReview.vue', 'composables/finance/useFinanceZakat.ts', 'components/finance/budgets/BudgetVarianceTable.vue']

describe('the finance reports locale', () => {
  const locales = resolve(app, '../i18n/locales')
  const locale = (code: string) => JSON.parse(readFileSync(resolve(locales, `${code}/finance-reports.json`), 'utf8')) as Record<string, unknown>
  const leafKeys = (value: unknown, prefix = ''): string[] => typeof value !== 'object' || value === null
    ? [prefix]
    : Object.entries(value).flatMap(([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key))

  it('has the same keys in Arabic and English', () => {
    expect(leafKeys(locale('en')).sort()).toEqual(leafKeys(locale('ar')).sort())
  })

  it('has no unused key and no missing key', () => {
    const source = [...FILES, 'composables/finance/useFinanceReports.ts', 'components/finance/reports/reportKpis.ts', 'components/finance/reports/reportTags.ts', 'components/finance/reports/reportExport.ts'].map(read).join('\n')
    const keys = leafKeys(locale('ar')).map(key => key.replace(/^financeReports\./, ''))
    // A key is used when its path is written out, or when an ancestor is followed by an interpolated part.
    const used = (key: string) => {
      const parts = key.split('.')
      const ancestors = parts.slice(0, -1).map((_, index) => parts.slice(0, index + 1).join('.'))
      return source.includes(`financeReports.${key}`) || ancestors.some(ancestor => source.includes(`financeReports.${ancestor}.\${`))
    }
    expect(keys.filter(key => !used(key))).toEqual([])
    const literal = [...source.matchAll(/financeReports\.([A-Za-z.]+[A-Za-z])['`"]/g)].map(match => match[1]!)
    expect(literal.filter(key => !keys.includes(key))).toEqual([])
  })
})

describe('the MIS report preview data', () => {
  const serve = (slug: string, search = '') => financeReportsPreviewData(`/api/v1/finance/reports/${slug}`, new URL(`http://mock/api/v1/finance/reports/${slug}${search}`))
  const valueOf = (lines: { code: string; value: number }[], code: string) => lines.find(line => line.code === code)!.value

  it('balances the profit and loss and echoes the period and the posting filter', () => {
    const report = FinanceProfitLossSchema.parse(serve('profit-loss', '?date_from=2026-01-01&date_to=2026-03-31&target_move=all'))
    expect(report).toMatchObject({ date_from: '2026-01-01', date_to: '2026-03-31', target_move: 'all', currency: 'SAR', statutory: false, status: 'management_information' })
    expect(valueOf(report.lines, 'gross_profit')).toBe(valueOf(report.lines, 'revenue') - valueOf(report.lines, 'cost_of_revenue'))
    const operating = valueOf(report.lines, 'gross_profit') - valueOf(report.lines, 'operating_expenses') - valueOf(report.lines, 'depreciation')
    expect(valueOf(report.lines, 'operating_profit')).toBe(operating)
    expect(valueOf(report.lines, 'net_profit')).toBe(operating + valueOf(report.lines, 'other_income') - valueOf(report.lines, 'other_expenses'))
  })

  it('serves a balanced balance sheet as of the requested day', () => {
    const report = FinanceBalanceSheetSchema.parse(serve('balance-sheet', '?date_to=2026-06-30'))
    expect(report).toMatchObject({ date_to: '2026-06-30', target_move: 'posted', statutory: false, status: 'management_information' })
    expect(valueOf(report.lines, 'total_assets')).toBe(valueOf(report.lines, 'total_liabilities') + valueOf(report.lines, 'total_equity'))
    expect(valueOf(report.lines, 'total_liabilities_and_equity')).toBe(valueOf(report.lines, 'total_assets'))
    expect(valueOf(report.lines, 'difference')).toBe(0)
  })

  it('serves a Zakat base whose results agree with its lines and carries the disclaimer', () => {
    const report = FinanceZakatBaseSchema.parse(serve('zakat-base', '?date_to=2026-06-30'))
    expect(report.base).toBe(valueOf(report.lines, 'zakat_base'))
    expect(report.base).toBe(valueOf(report.lines, 'total_additions') - valueOf(report.lines, 'total_deductions'))
    expect(report.zakat_due).toBe(valueOf(report.lines, 'zakat_due'))
    expect(report.zakat_due).toBeCloseTo(report.base * report.rate, 2)
    expect(report.disclaimer.length).toBeGreaterThan(20)
  })
})
