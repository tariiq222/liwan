import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { BuyLinkCreateSchema, type BuyLinkIssued } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { paymentLinkUrl } from '../../../composables/paymentLinks'
import { saveErrorMessage } from '../../../utils/formFeedback'

const filename = resolve(import.meta.dirname, '../BuyLinkForm.vue')
const path = '/pay/buy/one-time-token-1234567890'
const url = 'https://tenant.example/pay/buy/one-time-token-1234567890'
const issued: BuyLinkIssued = {
  link: { id: 1, product: { id: 4, name: 'Product' }, customer: null, min_quantity: 1, max_quantity: 1, expires_at: '2099-01-01T12:00:00Z', state: 'active' },
  path,
}
const section = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) })
const nothing = Vue.defineComponent({ render: () => null })
const control = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue'],
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, modelValue: props.modelValue, choose: (value: unknown) => emit('update:modelValue', value) }),
})
const stubs = {
  ...DEFAULT_STUBS,
  SharedFormSection: section, SharedFormActions: section, UFormField: section,
  SharedUnsavedChanges: nothing, SharedForbiddenState: nothing, SharedPickList: control, UInput: control, UInputNumber: control, USwitch: control,
}

function options(hydrated = true) {
  const writeText = vi.fn(async (_value: string) => {})
  const notices: unknown[] = []
  return {
    hydrated,
    writeText,
    notices,
    globals: {
      window: hydrated ? { location: { origin: 'https://tenant.example' } } : undefined,
      navigator: { clipboard: { writeText } },
      useToast: () => ({ add: (notice: unknown) => notices.push(notice) }),
    },
    modules: {
      '@liwan/contracts': { BuyLinkCreateSchema },
      '@/composables/paymentLinks': { paymentLinkUrl },
      '@/utils/formFeedback': { saveErrorMessage },
      '@/composables/useBuyLinks': {
        useBuyLinks: () => ({ writable: Vue.ref(true), issue: async () => issued }),
        useBuyLinkOptions: () => ({ data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      },
    },
    stubs,
  }
}

const cleanups: (() => void)[] = []
afterEach(() => { cleanups.splice(0).forEach(cleanup => cleanup()) })
async function issueLink() {
  const opts = options()
  const app = hostRenderer.createApp(loadShared(filename, opts))
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  cleanups.push(() => app.unmount())
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)!
  expect(findNode(host, node => node.props['data-testid'] === 'buy-link-address')).toBeUndefined()
  ;(findNode(host, node => node.props['test-id'] === 'buy-link-product')!.props.choose as (value: unknown) => void)(4)
  ;(findNode(host, node => node.props.type === 'datetime-local')!.props.choose as (value: unknown) => void)('2099-01-01T12:00')
  await Vue.nextTick()
  await (findNode(host, node => node.type === 'form')!.props.onSubmit as (event: unknown) => Promise<void>)({ preventDefault() {} })
  await Vue.nextTick()
  return {
    ...opts,
    address: () => byId('buy-link-address').props.modelValue,
    copy: () => (byId('buy-link-copy').props.onClick as () => Promise<void>)(),
  }
}

it('keeps a full usable tenant address for manual copying when the clipboard is denied', async () => {
  const form = await issueLink()
  form.writeText.mockRejectedValueOnce(new Error('Clipboard permission denied'))
  await form.copy()
  expect(form.notices).toContainEqual({ title: 'payments.buyLinks.copyFailed', color: 'warning' })
  expect(form.address()).toBe(url)
})

it('copies the same absolute address shown in the one-time issued view', async () => {
  const form = await issueLink()
  await form.copy()
  expect(form.writeText).toHaveBeenCalledWith(url)
  expect(form.address()).toBe(url)
  expect(form.notices).toContainEqual({ title: 'payments.buyLinks.copied', color: 'success' })
})

it('renders safely without a browser origin and exposes no issued token during SSR', async () => {
  const html = await renderShared(filename, {}, {}, options(false))
  expect(html).not.toContain('one-time-token')
  expect(html).not.toContain('buy-link-address')
  expect(html).toContain('disabled')
})
