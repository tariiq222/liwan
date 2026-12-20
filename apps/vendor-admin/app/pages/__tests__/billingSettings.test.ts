import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { transferActivationSchema } from '@liwan/commercial-contracts'
import * as vendorCommercial from '../../utils/vendorCommercial'

// The mounting harness of admin-repairs.test.ts: the page's SFC script and template are compiled in place, every
// Nuxt/UI binding it resolves is injected, and the child components are shallow stubs that record their props.
const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const scopes: Vue.EffectScope[] = []
afterEach(() => scopes.splice(0).forEach(s => s.stop()))

const settings = {
  bank_account_name: '', bank_account_number: '', bank_iban: '', bank_instructions_ar: '', bank_instructions_en: '',
  seller_legal_name_ar: '', seller_legal_name_en: '', seller_commercial_registration: '', seller_address: '', seller_city: '', seller_country: '', seller_email: '', seller_phone: '', transfer_activation: 'on_record' as 'on_record' | 'on_finance_confirm',
  grace_days: 7, auto_suspend: true, auto_renew_allowed: true,
}

type Options = { settings?: Partial<typeof settings>; hydrated?: boolean; grants?: string[]; reloadFails?: boolean }

async function page(options: Options = {}) {
  const filename = resolve(import.meta.dirname, '../billing-settings.vue')
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: 'billing-settings' }).content).replaceAll('import.meta.client', 'false').replace('export default', 'return')
  let loaded = { ...settings, ...options.settings }
  let saved = false
  const request = vi.fn(async (_path: string, init?: { method?: string; body?: Record<string, unknown> }) => {
    if (init?.method === 'PATCH' && init.body) { loaded = { ...loaded, ...init.body }; saved = true; return loaded }
    if (saved && options.reloadFails) throw { statusCode: 503, data: { code: 'vendor_unavailable' } }
    return loaded
  })
  const bindings = {
    ...vendorCommercial, transferActivationSchema, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    computed: Vue.computed, ref: Vue.ref, nextTick: Vue.nextTick, watch: Vue.watch, reactive: Vue.reactive,
    definePageMeta: () => {}, useHydrated: () => Vue.ref(options.hydrated ?? true),
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }),
    useVendorContext: () => ({ can: (grant: string) => (options.grants ?? ['vendor.read', 'vendor.billing.manage']).includes(grant) }),
    useVendorApi: () => ({ request }),
    useAsyncData: async (key: string | (() => string), fn: () => Promise<unknown>) => {
      const data = Vue.ref<unknown>(null); const error = Vue.ref<unknown>(null); const pending = Vue.ref(false)
      const refresh = vi.fn(async () => { pending.value = true; try { data.value = await fn(); error.value = null } catch (e) { error.value = e } finally { pending.value = false } })
      await refresh()
      void key
      return { data, error, pending, refresh }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope(); scopes.push(scope)
  const state = await scope.run(() => component.setup({}, { expose: () => {} }))
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'billing-settings', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const render = new Function('Vue', transpile(template.code))(Vue)
  async function rendered() {
    const captured: { name: string; props: Record<string, unknown> }[] = []
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render }))
    for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(m => m[1]!))) app.component(name, Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) {
      return () => { captured.push({ name, props: { ...attrs } }); return Vue.h('div', { 'data-testid': attrs['data-testid'] as string | undefined }, [attrs.title as string, attrs.description as string, attrs.help as string, attrs.error as string, slots.default?.()]) }
    } }))
    return { html: await renderToString(app), captured }
  }
  const ready = () => { state.draft.reason = 'quarterly pricing review' }
  type Patch = [string, { method: 'PATCH'; body: Record<string, unknown> }]
  const patches = (): Patch[] => request.mock.calls.filter(([, init]) => (init as { method?: string })?.method === 'PATCH') as Patch[]
  /** The body of the one PATCH the test expects; throws (failing the test) when none was sent. */
  const sent = (index = 0): Record<string, unknown> => {
    const patch = patches()[index]
    if (!patch) throw new Error('no PATCH was sent')
    return patch[1].body
  }
  return { state, request, patches, sent, ready, rendered }
}

describe('billing settings without a refund window, and reload', () => {
  it('offers no refund window: a refund is no customer right, and the page sends none', async () => {
    const p = await page(); p.ready()
    expect(p.state.draft).not.toHaveProperty('refund_window_days')
    p.state.draft.bank_account_name = 'Liwan'
    await p.state.submit()
    expect(p.sent()).not.toHaveProperty('refund_window_days')
  })

  it.each(['٣٦٥١', '-1', '1.5', '', 'abc'])('refuses %j as the grace days', async value => {
    const p = await page(); p.ready()
    p.state.draft.grace_days = value
    expect(p.state.errors.value.graceDays).toBe('vendor.billingSettings.errors.graceDays')
    await p.state.submit()
    expect(p.patches()).toEqual([])
  })

  it('says «saved» alone after a successful save and reload', async () => {
    const p = await page(); p.ready()
    p.state.draft.bank_account_name = 'Liwan'
    await p.state.submit()
    expect(p.state.saved.value).toBe(true); expect(p.state.failure.value).toBeNull(); expect(p.state.error.value).toBeNull()
  })

  it('never shows «saved» next to a failed reload: the page state reports it with its retry', async () => {
    const p = await page({ reloadFails: true }); p.ready()
    p.state.draft.bank_account_name = 'Liwan'
    await p.state.submit()
    expect(p.patches()).toHaveLength(1)
    expect(p.state.error.value).toBeTruthy()
    expect(p.state.saved.value).toBe(false)
    expect(p.state.failure.value).toBeNull()
    expect(p.state.busy.value).toBe(false)
  })

  it('does not count a saved record as unsaved when the reload after the save fails', async () => {
    const p = await page({ reloadFails: true }); p.ready()
    p.state.draft.bank_account_name = 'Liwan'
    expect(p.state.dirty.value).toBe(true)
    await p.state.submit()
    expect(p.patches()).toHaveLength(1)
    expect(p.state.dirty.value).toBe(false)
  })

  it('shows the refusal alone when the save itself fails', async () => {
    const p = await page(); p.ready()
    p.request.mockRejectedValueOnce({ statusCode: 422, data: { code: 'invalid' } })
    p.state.draft.bank_account_name = 'Liwan'
    await p.state.submit()
    expect(p.state.failure.value).toBeTruthy(); expect(p.state.saved.value).toBe(false); expect(p.state.busy.value).toBe(false)
  })
})

describe('billing settings seller identity', () => {
  it('loads the stored identity and sends all of it with the reason, with no tax field anywhere', async () => {
    const p = await page({ settings: { seller_legal_name_en: 'Liwan Co.', seller_city: 'Riyadh' } }); p.ready()
    expect(p.state.draft.seller_legal_name_en).toBe('Liwan Co.')
    p.state.draft.seller_legal_name_ar = ' شركة ليوان '
    p.state.draft.seller_commercial_registration = '1010000000'
    await p.state.submit()
    expect(p.sent()).toMatchObject({ seller_legal_name_ar: 'شركة ليوان', seller_legal_name_en: 'Liwan Co.', seller_commercial_registration: '1010000000', seller_city: 'Riyadh', reason: 'quarterly pricing review' })
    expect(Object.keys(p.sent()).filter(key => /(^|[^a-z])vat([^a-z]|$)|tax/i.test(key))).toEqual([])
    expect((await p.rendered()).html).not.toMatch(/(^|[^a-z])vat([^a-z]|$)|tax/i)
  })

  it('refuses a malformed contact email and sends nothing', async () => {
    const p = await page(); p.ready()
    p.state.draft.seller_email = 'not-an-email'
    await p.state.submit()
    expect(p.state.errors.value.sellerEmail).toBe('vendor.billingSettings.errors.sellerEmail')
    expect(p.patches()).toEqual([])
  })

  it('shows the seller section with its fields', async () => {
    const p = await page()
    const labels = (await p.rendered()).captured.filter(c => c.name === 'SharedFormField').map(c => c.props.label)
    expect(labels).toEqual(expect.arrayContaining(['vendor.billingSettings.fields.sellerNameAr', 'vendor.billingSettings.fields.sellerNameEn', 'vendor.billingSettings.fields.sellerAddress']))
  })
})

describe('billing settings save feedback', () => {
  it('does not mark the emptied reason wrong under the success message', async () => {
    const p = await page(); p.ready()
    p.state.draft.bank_account_name = 'Liwan'
    await p.state.submit()
    expect(p.patches()).toHaveLength(1)
    expect(p.state.saved.value).toBe(true)
    expect(p.state.draft.reason).toBe('')
    expect(p.state.attempted.value).toBe(false)
    const field = (await p.rendered()).captured.find(c => c.name === 'SharedFormField' && c.props.label === 'vendor.billingSettings.fields.reason')
    expect(field?.props.error).toBeUndefined()
  })

  it('still asks for the reason when a save is attempted without one', async () => {
    const p = await page()
    p.state.draft.bank_account_name = 'Liwan'
    await p.state.submit()
    expect(p.patches()).toEqual([])
    expect(p.state.attempted.value).toBe(true)
    expect(p.state.errors.value.reason).toBe('vendor.billingSettings.errors.reason')
    expect(p.state.summaryErrors.value).toEqual([{ field: 'reason', message: 'vendor.billingSettings.errors.reason' }])
  })
})

describe('billing settings IBAN', () => {
  const grouped = 'SA03 8000 0000 6080 1016 7519'
  it('does not cut a pasted IBAN with spaces in the browser', async () => {
    const p = await page()
    const inputs = (await p.rendered()).captured.filter(c => c.name === 'UInput')
    expect(inputs.filter(c => Number(c.props.maxlength) > 0 && Number(c.props.maxlength) < grouped.length && c.props.modelValue === p.state.draft.bank_iban)).toEqual([])
  })

  it('accepts the grouped form and sends the compact upper-case IBAN', async () => {
    const p = await page(); p.ready()
    p.state.draft.bank_iban = grouped.toLowerCase()
    expect(p.state.errors.value).not.toHaveProperty('iban')
    await p.state.submit()
    expect(p.sent()).toMatchObject({ bank_iban: 'SA0380000000608010167519' })
  })

  it.each(['SA03 8000 0000 6080 1016 751', 'SA03 8000 0000 6080 1016 7519 1', 'GB82 WEST 1234 5698 7654 32'])('refuses %j after the spaces are removed', async value => {
    const p = await page(); p.ready()
    p.state.draft.bank_iban = value
    expect(p.state.errors.value.iban).toBe('vendor.billingSettings.errors.iban')
  })
})

describe('billing settings transfer activation', () => {
  it('loads the stored choice, offers both choices explained, and sends the changed one', async () => {
    const p = await page(); p.ready()
    expect(p.state.draft.transfer_activation).toBe('on_record')
    expect(p.state.activationOptions.value.map((option: { value: string }) => option.value)).toEqual(['on_record', 'on_finance_confirm'])
    expect(p.state.activationOptions.value.every((option: { label: string; description: string }) => option.label && option.description)).toBe(true)
    p.state.draft.transfer_activation = 'on_finance_confirm'
    await p.state.submit()
    expect(p.sent()).toMatchObject({ transfer_activation: 'on_finance_confirm' })
  })

  it('makes the page unsaved as soon as the choice changes, and puts the stored choice back on revert', async () => {
    const p = await page({ settings: { transfer_activation: 'on_finance_confirm' } }); p.ready()
    expect(p.state.draft.transfer_activation).toBe('on_finance_confirm')
    expect(p.state.dirty.value).toBe(false)
    p.state.draft.transfer_activation = 'on_record'
    expect(p.state.dirty.value).toBe(true)
    p.state.reset()
    expect(p.state.draft.transfer_activation).toBe('on_finance_confirm')
  })
})

describe('billing settings for unpaid invoices and renewal', () => {
  it('shows the stored values and saves what was changed, Arabic-Indic digits included', async () => {
    const p = await page()
    expect(p.state.draft).toMatchObject({ grace_days: '7', auto_suspend: true, auto_renew_allowed: true }); expect(p.state.dirty.value).toBe(false)
    p.ready(); p.state.draft.grace_days = '٠'; p.state.draft.auto_suspend = false
    await p.state.submit()
    expect(p.sent()).toMatchObject({ grace_days: 0, auto_suspend: false, auto_renew_allowed: true })
  })
  it('has no silent default: it shows what is stored, and saves nothing when a value never loaded', async () => {
    const stored = await page({ settings: { grace_days: 0, auto_suspend: false, auto_renew_allowed: false } })
    expect(stored.state.draft).toMatchObject({ grace_days: '0', auto_suspend: false, auto_renew_allowed: false })
    const missing = await page({ settings: { grace_days: undefined, auto_suspend: undefined, auto_renew_allowed: undefined } }); missing.ready()
    expect([missing.state.draft.auto_suspend, missing.state.draft.auto_renew_allowed]).toEqual([undefined, undefined])
    missing.state.draft.bank_account_name = 'Liwan'
    await missing.state.submit()
    expect(missing.state.errors.value.graceDays).toBe('vendor.billingSettings.errors.graceDays'); expect(missing.patches()).toEqual([])
  })
  it('names each control and refuses grace days that are not a whole number in range', async () => {
    for (const value of ['', '-1', '1.5', '3651']) {
      const p = await page(); p.ready(); p.state.draft.grace_days = value
      await p.state.submit()
      expect(p.patches()).toEqual([])
      const { captured } = await p.rendered()
      expect(captured.find(c => c.props.name === 'graceDays')?.props.error).toBe('vendor.billingSettings.errors.graceDays')
      expect(captured.filter(c => c.name === 'UCheckbox').map(c => c.props.label)).toEqual(['vendor.billingSettings.fields.autoSuspend', 'vendor.billingSettings.fields.autoRenewAllowed'])
    }
  })
})
