import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { pageStateStub, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as origin from '../../../utils/recordListOrigin'
import * as privacyErrors from '../../../composables/customers/customerPrivacyErrors'
import * as privacyView from '../../../composables/customers/customerPrivacyView'
import * as formatDates from '../../../../../../packages/ui/app/utils/formatDate'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import ar from '../../../../i18n/locales/ar/customers.json'
import en from '../../../../i18n/locales/en/customers.json'

const pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
const child = { __esModule: true, default: pass }
const renderPrivacy = (erased: boolean) => renderShared(resolve(import.meta.dirname, '../[id]/privacy.vue'), {}, {}, {
  globals: {
    useRoute: () => ({ params: { id: '7' }, query: {}, hash: '' }),
    useRecordListPaths: () => Vue.ref(['/customers']),
    useAccess: () => ({ can: () => true }),
  },
  modules: {
    '@/utils/recordListOrigin': origin,
    '@liwan/ui/app/utils/formatDate': formatDates,
    '@/composables/useApi': { ApiError },
    '@/components/customers/CustomerEraseConfirm.vue': child,
    '@/components/customers/CustomerErasePreview.vue': child,
    '@/components/customers/CustomerPrivacyExport.vue': child,
    '@/composables/customers/customerPrivacyErrors': privacyErrors,
    '@/composables/customers/customerPrivacyView': privacyView,
    '@/composables/customers/useCustomers': { useCustomer: () => ({ data: Vue.ref({ id: 7, name: 'Customer', erased }), error: Vue.ref(null), isLoading: Vue.ref(false) }) },
    '@/composables/customers/useCustomerPrivacy': {
      useCustomerErasePreview: () => ({ data: Vue.ref(undefined), isPending: Vue.ref(false) }),
      useEraseCustomer: () => ({ isPending: Vue.ref(false) }),
      useExportCustomerPrivacy: () => ({ isPending: Vue.ref(false) }),
    },
  },
  stubs: { SharedPageState: pageStateStub, SharedPageContainer: pass, SharedPageHeader: pass, SharedFormSection: pass, SharedFormActions: pass, SharedForbiddenState: pass },
})

describe('customer privacy page', () => {
  it('shows an already erased customer immediately without offering another erase review', async () => {
    const html = await renderPrivacy(true)
    expect(html).toContain('data-testid="customer-erase-already"')
    expect(html).not.toContain('data-testid="customer-erase-review"')
  })

  it('offers the initial review for a customer whose data has not been erased', async () => {
    expect(await renderPrivacy(false)).toContain('data-testid="customer-erase-review"')
  })
})

// The erase run on the page: the review is loaded, the confirm step hands over its values and the server answers.
const flatten = (tree: object, prefix = ''): Record<string, string> => Object.fromEntries(Object.entries(tree).flatMap(([key, value]) =>
  typeof value === 'string' ? [[`${prefix}${key}`, value]] : Object.entries(flatten(value as object, `${prefix}${key}.`))))
const textOf = (node: HostNode): string => node.type === 'comment' ? '' : (node.text ?? '') + node.children.map(textOf).join('')
const done = { customer_id: 7, erased: true, request_id: 3, items: [], received_on: '2026-03-01', reply_due: '2026-03-31', retained: ['finance_documents', 'records_kept_by_law', 'brand_new'] }
const settle = () => new Promise(resolve => setTimeout(resolve))

function mountErase(eraseAnswer: () => Promise<unknown>, locale: object = ar) {
  const mutateAsync = vi.fn(eraseAnswer)
  const Confirm = Vue.defineComponent({
    inheritAttrs: false,
    setup: (_, { attrs }) => () => Vue.h('confirm', { ...attrs, 'data-testid': 'confirm-step' }),
  })
  const filename = resolve(import.meta.dirname, '../[id]/privacy.vue')
  const stubs = { ...DEFAULT_STUBS, SharedPageState: pageStateStub, SharedPageContainer: pass, SharedPageHeader: pass, SharedFormSection: pass, SharedFormActions: pass, SharedForbiddenState: pass }
  const options = {
    messages: flatten(locale),
    globals: {
      useRoute: () => ({ params: { id: '7' }, query: {}, hash: '' }),
      useRecordListPaths: () => Vue.ref(['/customers']),
      useAccess: () => ({ can: () => true }),
    },
    modules: {
      '@/utils/recordListOrigin': origin,
      '@/composables/useApi': { ApiError },
      '@liwan/ui/app/utils/formatDate': formatDates,
      '@/components/customers/CustomerEraseConfirm.vue': { __esModule: true, default: Confirm },
      '@/components/customers/CustomerErasePreview.vue': child,
      '@/components/customers/CustomerPrivacyExport.vue': child,
      '@/composables/customers/customerPrivacyErrors': privacyErrors,
      '@/composables/customers/customerPrivacyView': privacyView,
      '@/composables/customers/useCustomers': { useCustomer: () => ({ data: Vue.ref({ id: 7, name: 'Customer', erased: false }), error: Vue.ref(null), isLoading: Vue.ref(false) }) },
      '@/composables/customers/useCustomerPrivacy': {
        useCustomerErasePreview: () => ({ data: Vue.ref({ customer: { id: 7, erased: false }, incomplete: [], token: 't1' }), isPending: Vue.ref(false), mutateAsync: vi.fn(), reset: vi.fn() }),
        useEraseCustomer: () => ({ isPending: Vue.ref(false), mutateAsync }),
        useExportCustomerPrivacy: () => ({ isPending: Vue.ref(false) }),
      },
    },
  }
  const app = hostRenderer.createApp(loadShared(filename, options))
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)
  return {
    byId,
    mutateAsync,
    kept: () => findNodes(host, node => String(node.props['data-testid'] ?? '').startsWith('customer-erase-kept-')),
    async confirm(value: Record<string, unknown>) {
      ;(byId('confirm-step')!.props.onConfirm as (value: unknown) => void)(value)
      await settle()
    },
  }
}

describe('customer privacy page after an erase', () => {
  const values = { reason: 'request', confirmation: 'Customer' }
  // The host tree has no focus of its own: its nodes record where the page sends it.
  const nodes = Object.getPrototypeOf(createHostNode()) as { focus?: (this: HostNode) => void }
  const focused: unknown[] = []
  beforeEach(() => {
    focused.length = 0
    nodes.focus = function () { focused.push(this.props['data-testid']) }
  })
  afterEach(() => { delete nodes.focus })

  it('moves focus to the receipt once the confirm step is gone', async () => {
    const page = mountErase(async () => done)
    await page.confirm(values)
    expect(focused).toEqual(['customer-erase-receipt'])
    expect(page.byId('customer-erase-receipt')!.props.tabindex).toBe('-1')
    expect(page.byId('confirm-step')).toBeUndefined()
  })

  it('sends the confirmed values with the token and no receipt day of its own', async () => {
    const page = mountErase(async () => done)
    await page.confirm(values)
    expect(page.mutateAsync.mock.calls[0]).toEqual([{ id: 7, body: { token: 't1', ...values } }])
  })

  it('sends the receipt day the confirm step hands over', async () => {
    const page = mountErase(async () => done)
    await page.confirm({ ...values, received_on: '2026-03-01' })
    expect(page.mutateAsync.mock.calls[0]).toEqual([{ id: 7, body: { token: 't1', ...values, received_on: '2026-03-01' } }])
  })

  it.each([['ar', ar], ['en', en]])('shows the receipt and reply days and what was kept, in %s', async (_, locale) => {
    const page = mountErase(async () => done, locale)
    await page.confirm(values)
    const { privacy } = (locale as typeof ar).customers
    expect(textOf(page.byId('customer-erase-received-on')!)).toBe(formatDates.formatDate('2026-03-01'))
    expect(textOf(page.byId('customer-erase-reply-due')!)).toBe(formatDates.formatDate('2026-03-31'))
    expect(page.kept().map(textOf)).toEqual([
      `${privacy.items.finance_documents}${privacy.keptWhy.finance_documents}`,
      privacy.notCoveredKeys.records_kept_by_law,
      `brand_new${privacy.erase.keptWhyFallback}`,
    ])
  })

  it('draws no kept list when nothing was kept', async () => {
    const page = mountErase(async () => ({ ...done, retained: [] }))
    await page.confirm(values)
    expect(page.byId('customer-erase-dates')).toBeTruthy()
    expect(page.kept()).toEqual([])
    expect(textOf(page.byId('customer-erase-done')!)).not.toContain(ar.customers.privacy.erase.done.kept)
  })

  it('shows no dates for the no-op on an already erased customer', async () => {
    const page = mountErase(async () => ({ ...done, erased: false, request_id: null, received_on: null, reply_due: null, retained: [] }))
    await page.confirm(values)
    expect(page.byId('customer-erase-done')).toBeTruthy()
    expect(page.byId('customer-erase-dates')).toBeUndefined()
    expect(page.kept()).toEqual([])
  })

  it('puts a refused receipt day on its field rather than on the page, and takes the corrected one', async () => {
    let refused = false
    const page = mountErase(async () => {
      if (refused) return done
      refused = true
      throw new ApiError(422, 'invalid', 'x', 'received_on')
    })
    await page.confirm({ ...values, received_on: '2026-03-01' })
    expect(page.byId('confirm-step')!.props['received-refused']).toBe(true)
    expect(page.byId('customer-erase-error')).toBeUndefined()
    expect(focused).toEqual([])
    await page.confirm({ ...values, received_on: '2026-02-28' })
    expect(page.mutateAsync.mock.calls[1]).toEqual([{ id: 7, body: { token: 't1', ...values, received_on: '2026-02-28' } }])
    expect(page.byId('customer-erase-done')).toBeTruthy()
  })
})
