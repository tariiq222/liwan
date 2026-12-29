import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref, toRaw } from 'vue'
import { renderToString } from 'vue/server-renderer'
import AssetForm from '../AssetForm.vue'
import { emptyAssetDraft } from '../assetDraft'

const profileList = vi.hoisted(() => ({ value: null as null | { items: { id: number; name: string }[] } }))
vi.mock('@/composables/finance/useFinanceAssets', () => ({
  useCreateFinanceAsset: () => ({ isPending: ref(false) }),
  useUpdateFinanceAsset: () => ({ isPending: ref(false) }),
  useFinanceAssetProfiles: () => ({ data: ref(profileList.value), error: ref(null), isPending: ref(false) }),
}))
vi.mock('../../invoices/PartnerPicker.vue', () => ({ default: { render: () => null } }))

afterEach(() => { profileList.value = null; vi.unstubAllGlobals() })

async function renderForm(capabilities: string[], editing: boolean, billLinked = false) {
  for (const [key, value] of Object.entries({ computed, reactive, ref, toRaw })) vi.stubGlobal(key, value)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useTenantSections', () => ref({ 'finance.analytic': false }))
  vi.stubGlobal('useAccess', () => ({ can: (capability: string) => capabilities.includes(capability) }))
  const app = createSSRApp(AssetForm, {
    backTo: '/finance/assets',
    billLinked,
    ...(editing ? { recordId: 7, initial: { ...emptyAssetDraft('2026-01-01'), openingDate: '2026-02-01' } } : {}),
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  for (const name of ['UForm', 'UFormField', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['UAlert', 'UTextarea']) app.component(name, { render: () => null })
  for (const name of ['UInput', 'USelect']) app.component(name, defineComponent({ setup: (_, { attrs }) => () => h('input', attrs) }))
  app.component('SharedPageState', defineComponent({
    props: { empty: Boolean, emptyText: { type: String, default: '' } },
    setup: (props, { slots }) => () => props.empty ? h('div', [props.emptyText, slots.emptyAction?.()]) : slots.default?.(),
  }))
  app.component('UButton', defineComponent({ props: ['to'], setup: props => () => h('a', { href: props.to }) }))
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

it('makes purchase value and profile unavailable for a bill-linked draft', async () => {
  const html = await renderForm(['finance.assets.manage'], true, true)
  expect(html).toMatch(/id="finance-asset-profile"[^>]*disabled/)
  expect(html).toMatch(/id="finance-asset-purchase"[^>]*disabled/)
  expect(html).not.toMatch(/id="finance-asset-name"[^>]*disabled/)
})

it('says there are no asset categories and links to adding one instead of an empty picker', async () => {
  profileList.value = { items: [] }
  const html = await renderForm(['finance.assets.manage'], false)
  expect(html).not.toContain('id="finance-asset-profile"')
  expect(html).toContain('financeAssets.form.noProfiles')
  expect(html).toContain('href="/settings/apps/finance/asset-profiles/new"')
})
