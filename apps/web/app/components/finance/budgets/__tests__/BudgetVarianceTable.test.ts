import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import BudgetVarianceTable from '../BudgetVarianceTable.vue'
vi.mock('../../invoices/Money.vue', () => ({ default: { render: () => null } }))
afterEach(() => vi.unstubAllGlobals())
it('distinguishes cost centers in desktop and mobile variance rows', async () => {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const line = { id: 1, account: { id: 2, name: 'Travel' }, nature: 'debit' as const, analytic_account: { id: 3, name: 'Riyadh center' }, label: '', date_from: '2026-01-01', date_to: '2026-12-31', budget: 100, actual: 20, variance: 80, variance_percent: 80, favorable: true }
  const app = createSSRApp(BudgetVarianceTable, { lines: [line], caption: 'Variance' })
  app.component('SharedStatusBadge', { render: () => null })
  app.component('SharedDataTable', defineComponent({ setup: (_, { slots }) => () => h('div', [h('section', { id: 'desktop' }, slots['account-cell']?.({ row: { original: line } })), h('section', { id: 'mobile' }, slots['mobile-row']?.({ row: line }))]) }))
  const html = await renderToString(app)
  expect(html.match(/Riyadh center/g)).toHaveLength(2)
})
