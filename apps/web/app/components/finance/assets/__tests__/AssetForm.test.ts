import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref, toRaw } from 'vue'
import { renderToString } from 'vue/server-renderer'
import AssetForm from '../AssetForm.vue'
import { emptyAssetDraft } from '../assetDraft'

vi.mock('@/composables/finance/useFinanceAssets', () => ({
  useCreateFinanceAsset: () => ({ isPending: ref(false) }),
  useUpdateFinanceAsset: () => ({ isPending: ref(false) }),
  useFinanceAssetProfiles: () => ({ data: ref(null), isPending: ref(false) }),
}))
vi.mock('../../invoices/PartnerPicker.vue', () => ({ default: { render: () => null } }))

afterEach(() => vi.unstubAllGlobals())

async function renderForm(capabilities: string[], editing: boolean) {
  for (const [key, value] of Object.entries({ computed, reactive, ref, toRaw })) vi.stubGlobal(key, value)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useAccess', () => ({ can: (capability: string) => capabilities.includes(capability) }))
  const app = createSSRApp(AssetForm, {
    backTo: '/finance/assets',
    ...(editing ? { recordId: 7, initial: { ...emptyAssetDraft('2026-01-01'), openingDate: '2026-02-01' } } : {}),
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['UAlert', 'UInput', 'USelect', 'UTextarea', 'UButton']) app.component(name, { render: () => null })
  app.component('SharedDateField', defineComponent({ props: ['modelValue'], setup: (props, { attrs }) => () => h('input', { ...attrs, value: props.modelValue }) }))
  return renderToString(app)
}

it.each([false, true])('requires finance setup permission to show the opening date (editing=%s)', async (editing) => {
  const assetManager = ['finance.assets.manage']
  expect(await renderForm(assetManager, editing)).not.toContain('finance-asset-opening-date')
  const html = await renderForm([...assetManager, 'finance.setup.manage'], editing)
  expect(html).toContain('id="finance-asset-opening-date"')
  if (editing) expect(html).toMatch(/id="finance-asset-opening-date"[^>]*value="2026-02-01"/)
})
