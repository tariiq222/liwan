import { readdirSync, readFileSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  FinanceAuditEventListSchema, FinanceClosingPreviewSchema, FinanceFiscalYearListSchema, FinanceZatcaStatusSchema,
} from '@liwan/contracts'
import { financeGovernancePreviewData } from '../../../../e2e/finance-governance-ui-preview-data.mjs'

// The finance governance locale keys and the governance preview data. The page template guards live in PAGE_TEMPLATES in tools/ui_policy.py.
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

const PAGES = ['pages/settings/apps/finance/index.vue', 'pages/settings/apps/finance/audit.vue']
const FILES = [
  ...PAGES,
  ...sources('components/finance/governance'),
  'composables/finance/useFinanceClosing.ts',
  'composables/finance/useFinanceZatca.ts',
  'composables/finance/useFinanceAudit.ts',
]

function leafKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) return [prefix]
  return Object.entries(value).flatMap(([key, child]) => leafKeys(child, prefix ? `${prefix}.${key}` : key))
}
const locale = (code: string) => JSON.parse(readFileSync(resolve(locales, `${code}/finance-governance.json`), 'utf8')) as Record<string, unknown>

describe('the finance governance locale', () => {
  it('has the same keys in Arabic and English', () => {
    expect(leafKeys(locale('en')).sort()).toEqual(leafKeys(locale('ar')).sort())
  })

  it('has no unused key and no missing key', () => {
    const source = FILES.map(read).join('\n')
    const keys = leafKeys(locale('ar')).map(key => key.replace(/^financeGovernance\./, ''))
    const used = (key: string) => {
      const parent = key.split('.').slice(0, -1).join('.')
      return source.includes(`financeGovernance.${key}`) || source.includes(`financeGovernance.${parent}.\${`)
    }
    expect(keys.filter(key => !used(key))).toEqual([])
    const literal = [...source.matchAll(/financeGovernance\.([A-Za-z.]+[A-Za-z])['`"]/g)].map(match => match[1]!)
    expect(literal.filter(key => !keys.includes(key))).toEqual([])
  })
})

describe('the governance preview data', () => {
  const serve = (path: string, search = '') => financeGovernancePreviewData(path, new URL(`http://mock${path}${search}`))
  const audit = (search = '') => serve('/api/v1/finance/audit-events', search) as { items: Array<{ action: string }>; total: number }

  it('serves fiscal years with an open year that is clean and one that is blocked', () => {
    const years = FinanceFiscalYearListSchema.parse(serve('/api/v1/finance/fiscal-years'))
    expect(years.items.map(item => item.state)).toEqual(['closed', 'open', 'open'])
    for (const { year } of years.items.filter(item => item.state === 'open')) {
      const preview = FinanceClosingPreviewSchema.parse(serve(`/api/v1/finance/fiscal-years/${year}/closing-preview`))
      expect(preview.total_debit).toBe(preview.total_credit)
    }
    expect(serve('/api/v1/finance/fiscal-years/2025/closing-preview')).toMatchObject({ blockers: [] })
    expect(serve('/api/v1/finance/fiscal-years/2026/closing-preview')).toMatchObject({ blockers: [{ code: 'year_not_ended' }] })
    expect(serve('/api/v1/finance/fiscal-years/2024/closing-preview')).toBeUndefined()
  })

  it('serves a sandbox ZATCA status with an onboarded and a not onboarded journal and a backlog', () => {
    const status = FinanceZatcaStatusSchema.parse(serve('/api/v1/finance/zatca/status'))
    expect(status.api_mode).toBe('sandbox')
    expect(status.journals.some(item => item.onboarded)).toBe(true)
    expect(status.journals.some(item => !item.onboarded)).toBe(true)
    expect(Object.values(status.backlog).some(count => count > 0)).toBe(true)
  })

  it('serves audit events of every action and reports the filtered total, not the page size', () => {
    const all = FinanceAuditEventListSchema.parse(audit('?limit=100'))
    expect(all.total).toBe(30)
    expect(new Set(all.items.map(item => item.action)).size).toBe(5)
    expect(audit('?action=zatca_onboarded&limit=1')).toMatchObject({ total: 5, items: [{ action: 'zatca_onboarded' }] })
    expect(audit('?limit=10&offset=25').items).toHaveLength(5)
    expect(audit('?date_from=2999-01-01').total).toBe(0)
  })
})
