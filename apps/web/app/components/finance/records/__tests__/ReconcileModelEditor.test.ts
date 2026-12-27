import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, nextTick, reactive, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import ReconcileModelEditor from '../ReconcileModelEditor.vue'

const calls = vi.hoisted(() => [] as Record<string, unknown>[])
vi.mock('@/utils/formFeedback', () => ({ saveErrorMessage: () => '' }))
vi.mock('@/composables/finance/useFinanceInvoices', () => ({ useFinancePartnerOptions: () => ({ data: ref({ items: [] }), isFetching: ref(false) }) }))
vi.mock('@/composables/finance/useFinanceRecords', () => ({
  useSetupTaxes: (params: Record<string, unknown>) => {
    calls.push(params)
    return { data: ref({ items: params.include_ancestors === 'true' ? [{ id: 7, name: 'Parent VAT' }] : [] }), isFetching: ref(false) }
  },
  useSetupJournals: () => ({ data: ref({ items: [] }), isFetching: ref(false) }),
  useCreateSetupReconcileModel: () => ({ isPending: ref(false) }),
  usePatchSetupReconcileModel: () => ({ isPending: ref(false) }),
}))
vi.mock('../../AccountPicker.vue', () => ({ default: { render: () => null } }))
vi.mock('../../invoices/PartnerPicker.vue', () => ({ default: { render: () => null } }))
vi.mock('../../assets/AssetAnalyticEditor.vue', () => ({ default: { render: () => null } }))
afterEach(() => { calls.length = 0; vi.unstubAllGlobals() })

it('offers shared parent taxes to a reconciliation rule in a branch', async () => {
  for (const [name, value] of Object.entries({ ref, computed, reactive, watch, nextTick })) vi.stubGlobal(name, value)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  vi.stubGlobal('useTenantSections', () => ref({ 'finance.analytic': false }))
  const app = createSSRApp(ReconcileModelEditor)
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedSubCard', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['SharedUnsavedChanges', 'UInput', 'UButton', 'UCheckbox', 'UAlert']) app.component(name, { render: () => null })
  const renderedTaxes: string[] = []
  app.component('USelectMenu', defineComponent({ props: ['items'], setup: p => () => { renderedTaxes.push(JSON.stringify(p.items)); return null } }))
  app.component('USelect', defineComponent({ props: ['items'], setup: p => () => { renderedTaxes.push(JSON.stringify(p.items)); return null } }))
  await renderToString(app)
  expect(calls[0]).toMatchObject({ include_ancestors: 'true' })
  expect(renderedTaxes.some(items => items.includes('Parent VAT'))).toBe(true)
})
