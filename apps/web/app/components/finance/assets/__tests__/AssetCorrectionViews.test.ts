import { FinanceAssetDetailSchema } from '@liwan/contracts'
import { renderToString } from '@vue/server-renderer'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref, shallowRef, watch, type Component } from 'vue'
import { financeAssetsPreviewData } from '../../../../../e2e/finance-assets-ui-preview-data.mjs'
import { readFinanceActions } from '../../financeActions'
import AssetBoardPanel from '../AssetBoardPanel.vue'
import AssetCorrectForm from '../AssetCorrectForm.vue'
import AssetRecordActions from '../AssetRecordActions.vue'

vi.mock('@/composables/finance/useFinanceAssets', () => ({ useCorrectFinanceAsset: () => ({ mutateAsync: vi.fn() }) }))
vi.mock('../../invoices/PartnerPicker.vue', () => ({ default: { render: () => null } }))
vi.mock('../AssetAnalyticEditor.vue', () => ({ default: { render: () => h('div', { id: 'analytics' }) } }))

beforeEach(() => {
  for (const [key, value] of Object.entries({ computed, reactive, ref, shallowRef, watch })) vi.stubGlobal(key, value)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: ref('en') }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  vi.stubGlobal('useTenantSections', () => ref({ 'finance.analytic': false }))
})
afterEach(() => vi.unstubAllGlobals())

function fixture(id: number) {
  const path = `/api/v1/finance/assets/${id}`
  return FinanceAssetDetailSchema.parse(financeAssetsPreviewData(path, new URL(`http://mock${path}`)))
}

function render(component: Component, props: Record<string, unknown>) {
  const app = createSSRApp(component, props)
  const block = defineComponent({ setup: (_, { slots }) => () => h('section', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedFormSection', 'SharedFormActions', 'SharedPropertiesPanel', 'SharedRecordSection']) app.component(name, block)
  app.component('SharedPropertyRow', defineComponent({ props: ['label', 'value'], setup: (p, { slots }) => () => h('div', [p.label, p.value, slots.default?.()]) }))
  app.component('UButton', defineComponent({ props: ['to', 'label', 'disabled'], setup: (p, { attrs }) => () => p.to
    ? h('a', { ...attrs, href: p.to }, p.label)
    : h('button', { ...attrs, disabled: p.disabled }, p.label) }))
  for (const name of ['UInput', 'UTextarea', 'USelect']) app.component(name, defineComponent({ props: ['modelValue'], setup: (p, { attrs }) => () => h('input', { ...attrs, value: p.modelValue }) }))
  for (const name of ['UAlert', 'SharedUnsavedChanges', 'SharedStatusBadge', 'SharedRowActions', 'NuxtLink']) app.component(name, { render: () => null })
  app.component('SharedDataTable', defineComponent({ props: ['rows'], setup: (p, { slots }) => () => h('div', p.rows.map((original: { id: number }) =>
    h('div', { 'data-line': original.id }, slots['posted-cell']?.({ row: { original } })))) }))
  return renderToString(app)
}

it('renders fixed accounting terms, degressive factor controls, and no analytics while the section is off', async () => {
  const asset = { ...fixture(1), method: 'degressive', opening_date: '2024-12-31', bill_linked: true }
  const html = await render(AssetCorrectForm, { asset, saving: false, backTo: '/finance/assets/1' })
  expect(html).toContain('financeAssets.correct.fixedSection')
  expect(html).toContain('12,000.00')
  expect(html).toContain('2024-12-31')
  expect(html).toMatch(/id="finance-asset-correct-factor"[^>]*value="0.3"/)
  expect(html).not.toContain('id="analytics"')
  expect(html).not.toContain('finance-asset-correct-purchase')
  vi.stubGlobal('useTenantSections', () => ref({ 'finance.analytic': true }))
  const linear = await render(AssetCorrectForm, { asset: { ...asset, method: 'linear' }, saving: false, backTo: '/finance/assets/1' })
  expect(linear).toContain('id="analytics"')
  expect(linear).not.toContain('finance-asset-correct-factor')
})

it('only renders the routed Correct link when offered by the asset response', async () => {
  const asset = fixture(1)
  const record = { asset, actions: readFinanceActions(asset), hydrated: true, menu: [], correctTo: '/finance/assets/1/correct' }
  expect(await render(AssetRecordActions, { record })).toContain('href="/finance/assets/1/correct"')
  expect(await render(AssetRecordActions, { record: { ...record, actions: readFinanceActions({ ...asset, allowed_actions: [] }) } })).not.toContain('finance-asset-correct')
})

it.each([[1, false], [3, true]] as const)('only renders one reversal on asset %i, disabled for a locked period', async (id, locked) => {
  const asset = fixture(id)
  const latest = asset.lines.filter(line => line.type === 'depreciate' && line.posted).at(-1)!
  const html = await render(AssetBoardPanel, { asset })
  expect(html.match(/data-testid="finance-asset-reverse"/g)).toHaveLength(1)
  expect(html).toMatch(new RegExp(`data-line="${latest.id}">[^]*?<button[^>]*data-testid="finance-asset-reverse"`))
  expect(/<button[^>]*data-testid="finance-asset-reverse"[^>]*disabled/.test(html)).toBe(locked)
  expect(await render(AssetBoardPanel, { asset: { ...asset, allowed_actions: [], blocked_actions: [] } })).not.toContain('finance-asset-reverse')
})
