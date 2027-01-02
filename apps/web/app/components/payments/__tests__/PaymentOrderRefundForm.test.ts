import { resolve } from 'node:path'
import * as Vue from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import type { PaymentOrderDetail } from '@liwan/contracts'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as paymentOrders from '../../../composables/paymentOrders'
import * as orderQueries from '../../../composables/usePaymentOrders'
import { ApiError } from '../../../composables/useApi'
import * as accessPolicy from '../../../utils/accessPolicy'
import * as formatCurrency from '../../../utils/formatCurrency'

const KEYS = 'payments.onlineOrders.refund'
const ORDER: PaymentOrderDetail = {
  id: 7, number: 'S00007', customer: 'Payer', date: '2026-10-29T08:00:00Z', status: 'cancelled', needs_attention: false, currency: 'SAR',
  amount_total: 115.35, amount_due: 0, amount_received: 115.35, amount_to_refund: 115.35, expires_at: null, lines: [], transactions: [], partial_refunds: false,
}
const PARTIAL: PaymentOrderDetail = { ...ORDER, partial_refunds: true }
const REFUNDED: PaymentOrderDetail = { ...ORDER, amount_received: 0, amount_to_refund: 0 }

const input = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'disabled'],
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, disabled: props.disabled, onType: (text: string) => emit('update:modelValue', text) }),
})
const field = Vue.defineComponent({
  props: ['error'],
  setup: (props, { slots }) => () => Vue.h('div', [slots.default?.(), props.error ? Vue.h('p', props.error) : null]),
})
const STUBS: Record<string, Vue.Component> = {
  UInput: input,
  SharedFormField: field,
  SharedMoneyField: Vue.defineComponent({ inheritAttrs: false, props: ['error'], setup: (props, { attrs }) => () => Vue.h(field, { error: props.error }, () => Vue.h(input, attrs)) }),
  SharedRecordSection: Vue.defineComponent({ props: ['title', 'description'], setup: (props, { slots }) => () => Vue.h('section', [props.title, props.description, slots.default?.()]) }),
  SharedUnsavedChanges: Vue.defineComponent({ props: ['dirty'], setup: props => () => Vue.h('i', { 'data-testid': 'draft-guard', dirty: props.dirty }) }),
  UAlert: Vue.defineComponent({ props: ['title'], setup: props => () => Vue.h('p', props.title) }),
  UButton: Vue.defineComponent({ props: ['label', 'loading', 'disabled'], setup: props => () => Vue.h('button', { loading: props.loading, disabled: props.disabled }, props.label) }),
}

interface Identity { capabilities?: string[]; role?: string; writable?: string[] }

const api = vi.fn()
const toast = vi.fn()
let app: Vue.App<HostNode>
let host: HostNode
let client: QueryClient

/** Opens the form on an order read through the real query cache, so a refusal, a reload and an answer travel as in the browser. */
async function open(order: PaymentOrderDetail, answer: () => Promise<unknown> = async () => REFUNDED, { capabilities = ['payments.orders.read', 'payments.refund'], role = 'user', writable = ['payments.enabled'] }: Identity = {}) {
  const held = Vue.shallowRef(order)
  api.mockImplementation((_path: string, options: { method?: string }) => options.method === 'POST' ? answer() : Promise.resolve(held.value))
  const me = Vue.ref({ company: { id: 5 }, role, capabilities, platform: { readable_features: ['payments.enabled'], writable_features: writable } })
  const t = (key: string, params?: Record<string, unknown>) => params ? `${key} ${Object.values(params).join(' ')}` : key
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me }))
  const Form = loadShared(resolve(import.meta.dirname, '../PaymentOrderRefundForm.vue'), {
    globals: { useI18n: () => ({ t, locale: Vue.ref('en') }), useMe: () => ({ me }), useToast: () => ({ add: toast }) },
    modules: {
      '@liwan/contracts': contracts,
      '@liwan/ui/app/utils/formErrors': { focusFormField: () => false },
      '@/composables/paymentOrders': paymentOrders,
      '@/composables/usePaymentOrders': orderQueries,
      '@/utils/accessPolicy': accessPolicy,
      '@/utils/formatCurrency': formatCurrency,
    },
  })
  client = new QueryClient()
  app = hostRenderer.createApp(Vue.defineComponent({
    setup() {
      const query = orderQueries.usePaymentOrder(7)
      return () => query.data.value ? Vue.h(Form, { order: query.data.value }) : null
    },
  }))
  app.use(VueQueryPlugin, { queryClient: client })
  for (const [name, stub] of Object.entries(STUBS)) app.component(name, stub)
  host = createHostNode()
  app.mount(host)
  await vi.waitFor(() => expect(client.getQueryData(orderQueries.paymentOrderKeys.detail(5, 7))).toEqual(order))
  await Vue.nextTick()
  return {
    /** What the server holds from now on, read again in the background. */
    reload: async (next: PaymentOrderDetail) => {
      held.value = next
      await client.invalidateQueries()
      await Vue.nextTick()
    },
    serverNowHolds: (next: PaymentOrderDetail) => { held.value = next },
    withdrawRefundCapability: () => { me.value.capabilities = ['payments.orders.read'] },
  }
}

const node = (id: string) => findNode(host, candidate => candidate.props['data-testid'] === `payment-order-refund${id}`)
const textIn = (from: HostNode): string => [from.type === 'comment' ? '' : from.text ?? '', ...from.children.map(textIn)].join(' ')
const text = (id: string) => node(id) ? textIn(node(id)!) : ''
const type = async (id: string, value: string) => {
  (node(id)!.props.onType as (value: string) => void)(value)
  await Vue.nextTick()
}
const submit = () => (node('-form')!.props.onSubmit as (event: object) => void)({ preventDefault: () => undefined })
const posts = () => api.mock.calls.filter(([, options]) => options.method === 'POST')
const reads = () => api.mock.calls.filter(([, options]) => !options.method)
/** Long enough for a request that should not leave to leave. */
const settle = () => new Promise(done => setTimeout(done, 20))

afterEach(() => {
  app.unmount()
  client.clear()
  vi.unstubAllGlobals()
  api.mockReset()
  toast.mockReset()
})

describe('who is offered the refund form', () => {
  it('offers it while money is due back to someone who may record it', async () => {
    await open(ORDER)
    expect(node('-form')).toBeTruthy()
    expect(node('-unavailable')).toBeUndefined()
  })

  it.each<[string, Identity, string]>([
    ['without the refund capability', { capabilities: ['payments.orders.read'] }, 'noPermission'],
    ['in a vendor support session', { role: 'vendor' }, 'readOnly'],
    ['while payments are read-only', { writable: [] }, 'readOnly'],
  ])('hides it %s and says why', async (_case, identity, reason) => {
    await open(ORDER, undefined, identity)
    expect(node('-form')).toBeUndefined()
    expect(node('-submit')).toBeUndefined()
    expect(text('-unavailable')).toContain(`${KEYS}.unavailable.${reason}`)
  })

  it('hides the whole block when nothing is due back', async () => {
    await open(REFUNDED)
    expect(node('')).toBeUndefined()
    expect(node('-form')).toBeUndefined()
  })
})

describe('the amount', () => {
  it('is fixed text when partial refunds are off, and a full refund sends the server number unchanged', async () => {
    await open({ ...ORDER, currency: 'OMR', amount_to_refund: 23.625 })
    expect(node('-amount')).toBeUndefined()
    expect(text('-fixed-amount')).toContain('23.625')
    await type('-reference', 'R-1')
    submit()
    await vi.waitFor(() => expect(posts()).toHaveLength(1))
    expect(posts()[0]![1].body).toEqual({ amount: 23.625, reference: 'R-1' })
  })

  it('starts at the whole amount due when partial refunds are on, and a typed part is sent', async () => {
    await open(PARTIAL)
    expect(node('-amount')!.props.value).toBe('115.35')
    await type('-amount', '٤٠٫٥')
    await type('-reference', 'R-2')
    submit()
    await vi.waitFor(() => expect(posts()).toHaveLength(1))
    expect(posts()[0]![1].body).toEqual({ amount: 40.5, reference: 'R-2' })
  })

  it.each([
    ['above the amount due', 'SAR', '115.36', 'amountAboveDue'],
    ['of zero', 'SAR', '0', 'amountInvalid'],
    ['left empty', 'SAR', '', 'amountInvalid'],
    ['with too many decimals', 'SAR', '10.001', 'amountPrecision'],
    ['with too many decimals for a three-decimal currency', 'OMR', '10.0001', 'amountPrecision'],
  ])('%s is refused before any request', async (_case, currency, typed, reason) => {
    await open({ ...PARTIAL, currency })
    await type('-amount', typed)
    await type('-reference', 'R-3')
    submit()
    await settle()
    expect(posts()).toHaveLength(0)
    expect(textIn(host)).toContain(`${KEYS}.errors.${reason}`)
  })

  it('takes three decimals in a three-decimal currency', async () => {
    await open({ ...PARTIAL, currency: 'OMR', amount_to_refund: 23.625 })
    await type('-amount', '10.125')
    await type('-reference', 'R-4')
    submit()
    await vi.waitFor(() => expect(posts()).toHaveLength(1))
    expect(posts()[0]![1].body.amount).toBe(10.125)
  })
})

describe('recording', () => {
  it.each([['empty', ' '], ['too long', 'x'.repeat(129)]])('refuses a reference that is %s before any request', async (_case, reference) => {
    await open(ORDER)
    await type('-reference', reference)
    expect(textIn(host)).not.toContain(`${KEYS}.errors.reference`)
    submit()
    await settle()
    expect(posts()).toHaveLength(0)
    expect(textIn(host)).toContain(`${KEYS}.errors.reference`)
  })

  it('sends one request however often it is submitted, and locks the form meanwhile', async () => {
    let finish = (_order: PaymentOrderDetail) => {}
    await open(ORDER, () => new Promise((done) => { finish = done }))
    await type('-reference', 'R-5')
    submit()
    submit()
    await vi.waitFor(() => expect(posts()).toHaveLength(1))
    expect(node('-submit')!.props).toMatchObject({ disabled: true, loading: true })
    expect(node('-reference')!.props.disabled).toBe(true)
    submit()
    await settle()
    expect(posts()).toHaveLength(1)
    finish(REFUNDED)
    await vi.waitFor(() => expect(node('-form')).toBeUndefined())
    expect(posts()).toHaveLength(1)
  })

  it('keeps what was typed when the order is read again in the background', async () => {
    const { reload } = await open(PARTIAL)
    await type('-amount', '20')
    await type('-reference', 'R-6')
    await reload({ ...PARTIAL, amount_to_refund: 60 })
    expect(node('-amount')!.props.value).toBe('20')
    expect(node('-reference')!.props.value).toBe('R-6')
  })

  it('lets an untouched amount follow the order', async () => {
    const { reload } = await open(PARTIAL)
    await reload({ ...PARTIAL, amount_to_refund: 60 })
    expect(node('-amount')!.props.value).toBe('60')
  })

  it('goes away and says so once nothing is due back', async () => {
    await open(ORDER)
    await type('-reference', 'R-7')
    submit()
    await vi.waitFor(() => expect(node('')).toBeUndefined())
    expect(toast).toHaveBeenCalledWith({ title: `${KEYS}.done`, color: 'success' })
    expect(node('-error')).toBeUndefined()
  })

  it('starts over on what is still due after a part', async () => {
    await open(PARTIAL, async () => ({ ...PARTIAL, amount_to_refund: 75.35 }))
    await type('-amount', '40')
    await type('-reference', 'R-8')
    expect(findNode(host, candidate => candidate.props['data-testid'] === 'draft-guard')!.props.dirty).toBe(true)
    submit()
    await vi.waitFor(() => expect(toast).toHaveBeenCalledTimes(1))
    await Vue.nextTick()
    expect(node('-amount')!.props.value).toBe('75.35')
    expect(node('-reference')!.props.value).toBe('')
    expect(textIn(host)).not.toContain(`${KEYS}.errors`)
    expect(findNode(host, candidate => candidate.props['data-testid'] === 'draft-guard')!.props.dirty).toBe(false)
  })
})

describe('a refund that was not recorded', () => {
  const failWith = (error: ApiError) => async () => { throw error }

  it('shows the message of a 409, reads the order again and never resends', async () => {
    await open(ORDER, failWith(new ApiError(409, 'conflict', 'x')))
    await type('-reference', 'R-9')
    submit()
    await vi.waitFor(() => expect(text('-error')).toContain(`${KEYS}.errors.conflict`))
    await vi.waitFor(() => expect(reads()).toHaveLength(2))
    await settle()
    expect(posts()).toHaveLength(1)
    expect(node('-reference')!.props.value).toBe('R-9')
  })

  it('keeps the message when the order read again has nothing due back', async () => {
    const { serverNowHolds } = await open(ORDER, failWith(new ApiError(409, 'conflict', 'x')))
    serverNowHolds(REFUNDED)
    await type('-reference', 'R-10')
    submit()
    await vi.waitFor(() => expect(node('')).toBeUndefined())
    expect(text('-error')).toContain(`${KEYS}.errors.conflict`)
  })

  it.each([['no answer', 0], ['a gateway error', 502]])('shows the uncertain text after %s and sends nothing more', async (_case, status) => {
    await open(ORDER, failWith(new ApiError(status, 'http_error', 'x')))
    await type('-reference', 'R-11')
    submit()
    await vi.waitFor(() => expect(text('-error')).toContain(`${KEYS}.errors.uncertain`))
    await settle()
    expect(posts()).toHaveLength(1)
    expect(toast).not.toHaveBeenCalled()
  })

  it.each(['amount', 'reference'])('shows a refused %s at its field', async (refused) => {
    await open(PARTIAL, failWith(new ApiError(422, 'invalid', 'x', refused)))
    await type('-reference', 'R-12')
    submit()
    await vi.waitFor(() => expect(text('-form')).toContain(`${KEYS}.errors.${refused}`))
    expect(node('-error')).toBeUndefined()
  })

  it.each([
    ['amount', 'nothing is due back any more', { ...PARTIAL, amount_to_refund: 0 }, ''],
    ['reference', 'nothing is due back any more', { ...PARTIAL, amount_to_refund: 0 }, ''],
    ['amount', 'the rules now ask for the whole amount', ORDER, '-amount'],
  ])('still shows a refused %s when the order read again takes its field away: %s', async (refused, _case, next, gone) => {
    const { serverNowHolds } = await open(PARTIAL, failWith(new ApiError(422, 'invalid', 'x', refused)))
    serverNowHolds(next)
    await type('-reference', 'R-14')
    submit()
    await vi.waitFor(() => expect(reads()).toHaveLength(2))
    await vi.waitFor(() => expect(node(gone)).toBeUndefined())
    expect(text('-error')).toContain(`${KEYS}.errors.${refused}`)
    expect(toast).not.toHaveBeenCalled()
    expect(posts()).toHaveLength(1)
  })

  it.each(['amount', 'reference'])('still shows a refused %s when the form goes because the capability was withdrawn', async (refused) => {
    const { withdrawRefundCapability } = await open(PARTIAL, failWith(new ApiError(422, 'invalid', 'x', refused)))
    await type('-reference', 'R-15')
    submit()
    await vi.waitFor(() => expect(text('-form')).toContain(`${KEYS}.errors.${refused}`))
    withdrawRefundCapability()
    await Vue.nextTick()
    expect(node('-form')).toBeUndefined()
    expect(text('-error')).toContain(`${KEYS}.errors.${refused}`)
  })

  it('shows a refused whole amount above the form, which has no field for it', async () => {
    await open(ORDER, failWith(new ApiError(422, 'invalid', 'x', 'amount')))
    await type('-reference', 'R-13')
    submit()
    await vi.waitFor(() => expect(text('-error')).toContain(`${KEYS}.errors.amount`))
  })
})
