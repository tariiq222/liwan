import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import type { FinanceBudgetDetail, FinanceBudgetLine } from '@liwan/contracts'
import BudgetLineForm from '../BudgetLineForm.vue'
import type { BudgetLineDraft } from '../budgetLineDraft'

const mutations = vi.hoisted(() => ({ patch: vi.fn(async (_input: { budgetId: number; lineId: number; body: Record<string, unknown> }) => ({})), create: vi.fn(async () => ({})) }))
vi.mock('@/composables/finance/useFinanceBudgets', () => ({
  useCreateFinanceBudgetLine: () => ({ mutateAsync: mutations.create, isPending: ref(false) }),
  usePatchFinanceBudgetLine: () => ({ mutateAsync: mutations.patch, isPending: ref(false) }),
}))
vi.mock('../../AccountPicker.vue', () => ({ default: { render: () => null } }))
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })
const line: FinanceBudgetLine = { id: 4, account: { id: 2, name: 'Travel' }, nature: 'debit', analytic_account: { id: 9, name: 'Stored center' }, label: '', amount: 100, date_from: '2026-01-01', date_to: '2026-12-31' }
const budget: FinanceBudgetDetail = { id: 1, name: 'Budget', description: '', state: 'draft', currency: 'SAR', date_from: '2026-01-01', date_to: '2026-12-31', line_count: 1, cost_center_split: true, lines: [line], allowed_actions: ['edit_lines'], blocked_actions: [] }

async function renderForm(analytics = true) {
  for (const [name, value] of Object.entries({ ref, computed, reactive })) vi.stubGlobal(name, value)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useTenantSections', () => ref({ 'finance.analytic': analytics }))
  vi.stubGlobal('useRecordPicker', () => ({ available: ref(true), query: { data: ref([{ id: 7, name: 'New center' }]), error: ref(null), isPending: ref(false), isFetching: ref(false) } }))
  let state!: BudgetLineDraft
  let submit!: () => Promise<void>
  let options: unknown[] = []
  const app = createSSRApp(BudgetLineForm, { budget, line })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('UForm', defineComponent({ props: ['state'], setup(p, { attrs, slots }) { state = p.state; submit = attrs.onSubmit as () => Promise<void>; return () => h('form', slots.default?.()) } }))
  app.component('UFormField', pass)
  for (const name of ['UInput', 'UButton', 'SharedDateField', 'UAlert']) app.component(name, { render: () => null })
  app.component('USelectMenu', defineComponent({ props: ['items'], setup: p => () => { options = p.items; return h('select') } }))
  await renderToString(app)
  return { state, submit, options }
}

it('renders a stored center absent from the picker and sends an explicit clear when selected', async () => {
  const form = await renderForm()
  expect(form.options).toContainEqual({ value: '9', label: 'Stored center' })
  form.state.analyticAccountId = null
  await form.submit()
  expect(mutations.patch).toHaveBeenCalledWith(expect.objectContaining({ budgetId: 1, lineId: 4, body: expect.objectContaining({ analytic_account_id: null }) }))
})

it('keeps the stored center during an amount-only edit with analytics disabled', async () => {
  const form = await renderForm(false)
  expect(form.options).toEqual([])
  form.state.amount = '150'
  await form.submit()
  const body = mutations.patch.mock.calls[0]![0].body
  expect(body.amount).toBe(150)
  expect(body).not.toHaveProperty('analytic_account_id')
})
