import { describe, expect, it } from 'vitest'
import { financeSetupProgress, financeSetupSteps, financeSetupTarget } from '../../composables/finance/financeSetupSteps'
import { agedOwed, financeListKpiTiles, financeOverviewTiles, financeStateTiles } from '../financeKpis'

const t = (key: string) => key
const n = (value: number, options?: Intl.NumberFormatOptions) => `${options?.currency ?? ''}${value}`

describe('finance overview tiles', () => {
  const figures = { receivable: { total: 14000, currency: 'SAR' }, payable: { total: 0, currency: 'SAR' }, drafts: 3, partners: 5 }

  it('shows the report totals in the company currency and the server counts', () => {
    const tiles = financeOverviewTiles(figures, t, n)
    expect(tiles.map(tile => tile.id)).toEqual(['receivable', 'payable', 'drafts', 'partners'])
    expect(tiles.find(tile => tile.id === 'receivable')).toMatchObject({ value: 'SAR14000', tone: 'success' })
    expect(tiles.find(tile => tile.id === 'payable')).toMatchObject({ value: 'SAR0', tone: 'neutral' })
    expect(tiles.find(tile => tile.id === 'drafts')).toMatchObject({ value: 3, tone: 'warning' })
    expect(tiles.find(tile => tile.id === 'partners')).toMatchObject({ value: 5, to: '/finance/partners' })
  })

  it('leaves out the tile behind a capability the viewer lacks and shows a dash for a figure still loading', () => {
    const tiles = financeOverviewTiles({ receivable: undefined, payable: undefined, drafts: null, partners: 0 }, t, n)
    expect(tiles.map(tile => tile.id)).toEqual(['drafts', 'partners'])
    expect(tiles[0]).toMatchObject({ value: null, tone: 'neutral' })
    expect(financeOverviewTiles({ ...figures, receivable: null }, t, n)[0]).toMatchObject({ id: 'receivable', value: null })
  })
})

describe('finance setup steps', () => {
  const registered = { company: { vat_registered: true } }

  it('marks a step done once the server no longer lists it as a blocker, in the order a user fixes them', () => {
    const steps = financeSetupSteps({ ...registered, blockers: ['company_registry_missing', 'zatca_not_onboarded'] })
    expect(steps.map(step => step.code)).toEqual(['vat_15_tax_missing', 'company_vat_missing', 'company_registry_missing', 'company_address_incomplete', 'zatca_not_onboarded'])
    expect(steps.filter(step => !step.done).map(step => step.code)).toEqual(['company_registry_missing', 'zatca_not_onboarded'])
    expect(financeSetupProgress({ ...registered, blockers: ['company_registry_missing', 'zatca_not_onboarded'] })).toEqual({ done: 3, total: 5 })
    expect(financeSetupProgress({ ...registered, blockers: [] })).toEqual({ done: 5, total: 5 })
  })

  it('names the test environment in the ZATCA step, still one step of five', () => {
    const steps = financeSetupSteps({ ...registered, blockers: ['zatca_test_environment'] })
    expect(steps.filter(step => !step.done).map(step => step.code)).toEqual(['zatca_test_environment'])
    expect(steps.map(step => step.code)).not.toContain('zatca_not_onboarded')
    expect(financeSetupProgress({ ...registered, blockers: ['zatca_test_environment'] })).toEqual({ done: 4, total: 5 })
    expect(financeSetupTarget('zatca_test_environment')).toBe(financeSetupTarget('zatca_not_onboarded'))
  })

  it('leaves the VAT number and ZATCA steps out of the list and the total for a company not registered for VAT', () => {
    const setup = { company: { vat_registered: false }, blockers: ['company_registry_missing' as const] }
    expect(financeSetupSteps(setup).map(step => step.code)).toEqual(['vat_15_tax_missing', 'company_registry_missing', 'company_address_incomplete'])
    expect(financeSetupProgress(setup)).toEqual({ done: 2, total: 3 })
    expect(financeSetupProgress({ ...setup, blockers: [] })).toEqual({ done: 3, total: 3 })
  })
})


describe('what is owed', () => {
  const row = (name: string | null, total: number) => ({ partner: name ? { id: 1, name } : null, total })
  const report = (kind: 'receivable' | 'payable', partners: ReturnType<typeof row>[]) =>
    ({ kind, currency: 'SAR', accounts: [{ partners }] }) as unknown as Parameters<typeof agedOwed>[0]

  it('sums what is owed to vendors as the server gives it and leaves out rows without a partner', () => {
    expect(agedOwed(report('payable', [row('Gulf Supplies', 460), row('Advance', -60), row(null, 30223.33)]))).toEqual({ total: 400, currency: 'SAR' })
  })

  it('sums what customers owe the same way', () => {
    expect(agedOwed(report('receivable', [row('Al Noor', 750), row('Riyadh', 345)]))).toEqual({ total: 1095, currency: 'SAR' })
  })

  it('is zero, not minus zero, when nothing is open', () => {
    expect(Object.is(agedOwed(report('payable', [])).total, 0)).toBe(true)
  })
})

describe('finance list tiles', () => {
  const tiles = financeStateTiles([{ id: 'draft', icon: 'i-lucide-file-pen', tone: 'warning' }], 'i-lucide-files', id => `kpi.${id}`)

  it('puts the total before one tile per state, each carrying its state filter', () => {
    expect(tiles).toEqual([
      { id: 'total', label: 'kpi.total', icon: 'i-lucide-files', tone: 'neutral' },
      { id: 'draft', label: 'kpi.draft', icon: 'i-lucide-file-pen', tone: 'warning', query: { state: 'draft' } },
    ])
  })

  it('links each tile to the list with its base filters, the state tile clearing back to the total', () => {
    const [total, draft] = financeListKpiTiles(tiles, { total: 4, draft: undefined }, '/finance/x', { q: 'a', partner_id: undefined, date_to: '2026-01-31' })
    expect(total).toEqual({ id: 'total', label: 'kpi.total', icon: 'i-lucide-files', tone: 'neutral', value: 4, to: '/finance/x?q=a&date_to=2026-01-31' })
    expect(draft).toMatchObject({ value: null, to: '/finance/x?q=a&date_to=2026-01-31&state=draft', clearTo: '/finance/x?q=a&date_to=2026-01-31' })
  })

  it('links to the bare list when no base filter is set', () => {
    const [total, draft] = financeListKpiTiles(tiles, { total: 0, draft: 0 }, '/finance/x', { q: '' })
    expect(total?.to).toBe('/finance/x')
    expect(draft).toMatchObject({ value: 0, to: '/finance/x?state=draft', clearTo: '/finance/x' })
  })
})
