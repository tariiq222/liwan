import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../../composables/useApi'
import * as tones from '../../../../utils/hrShiftRequestTone'

const Link = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, required: true } },
  setup: (props, { slots }) => () => Vue.h('a', { href: props.to }, slots.default?.()),
})
const Slots = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', [slots.actions?.(), slots.default?.(), slots.aside?.()]) })
const Row = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('div', [String(attrs.label), slots.default?.() ?? String(attrs.value)]),
})
const nothing = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })
const Host = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()),
})
const Confirm = Host('confirm')

const decided = {
  id: 12, state: 'applied', employee: { id: 4, name: 'employee' }, requested_by: { id: 9, name: 'requester' },
  date_start: '2026-11-02', date_end: null, note: 'evenings', rejection_reason: null,
  decided_by: { id: 3, name: 'the manager' }, decided_at: '2026-11-03T08:30:00Z', assignment_id: 77, schedule: { id: 5, name: 'Evening schedule' },
}

const path = resolve(import.meta.dirname, '../requests/[requestId].vue')
const refetch = vi.fn()
const withdraw = vi.fn(async (_id: number) => undefined)
const options = (request: object, hydrated = true) => ({
  hydrated,
  modules: {
    '@/utils/recordListOrigin': { owningListBack: () => '/hr/shifts/requests' },
    '@/utils/hrShiftRequestTone': tones,
    '@/composables/useApi': { ApiError },
    '@/composables/useHrShiftRequests': {
      useHrShiftRequest: () => ({ data: Vue.ref(request), error: Vue.ref(null), isLoading: Vue.ref(false), refetch }),
      useWithdrawHrShiftRequest: () => ({ mutateAsync: withdraw, isPending: Vue.ref(false) }),
    },
    '@/components/hr/shifts/ShiftRequestDecision.vue': { __esModule: true, default: nothing },
    '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => `at ${value}` },
  },
  globals: {
    useRoute: () => ({ params: { requestId: '12' }, query: {}, hash: '' }),
    useRecordListPaths: () => Vue.ref(['/hr/shifts/requests']),
    useHrShiftPeriod: () => () => 'period',
  },
})
const stubs = {
  NuxtLink: Link, SharedRecordPage: Slots, SharedIdentityCard: nothing, SharedRecordSection: Slots,
  SharedPropertiesPanel: Slots, SharedPropertyRow: Row, SharedStatusBadge: nothing, SharedInlineConfirm: Confirm,
}

const render = (request: object) => renderShared(path, {}, {}, { ...options(request), stubs })

function mount(request: object, hydrated = true) {
  refetch.mockClear()
  withdraw.mockClear()
  const Page = loadShared(path, options(request, hydrated))
  const app = hostRenderer.createApp(Page)
  for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, ...stubs, UAlert: Host('alert'), UButton: Host('button') })) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)
  const confirm = () => findNode(host, node => node.type === 'confirm')
  async function press(handler: unknown) {
    ;(handler as () => void)()
    await new Promise(resolve => setTimeout(resolve))
  }
  return {
    byId, confirm,
    open: () => press(byId('hr-shift-request-withdraw')!.props.onClick),
    accept: () => press(confirm()!.props.onConfirm),
    cancel: () => press(confirm()!.props.onCancel),
    error: () => byId('hr-shift-request-withdraw-error')?.props.title,
  }
}

const pending = { ...decided, state: 'pending', decided_by: null, decided_at: null, assignment_id: null, schedule: null, can_withdraw: true }

describe('/hr/shifts/requests/[requestId] decision facts', () => {
  it('shows who decided, when, and links the resulting assignment', async () => {
    const html = await render(decided)
    for (const text of ['hrShifts.requests.decidedBy', 'the manager', 'hrShifts.requests.decidedAt', 'at 2026-11-03T08:30:00Z', 'hrShifts.requests.appliedSchedule']) {
      expect(html).toContain(text)
    }
    expect(html).toContain('href="/hr/shifts/assignments/77"')
  })

  it('an applied request names its schedule after its assignment is gone', async () => {
    const html = await render({ ...decided, assignment_id: null })
    expect(html).toContain('hrShifts.requests.appliedSchedule')
    expect(html).toContain('href="/hr/shifts/schedules/5"')
    expect(html).toContain('Evening schedule')
  })

  it('the assignment link shows only while the assignment exists', async () => {
    const present = await render(decided)
    expect(present).toContain('hrShifts.requests.assignment')
    expect(present).toContain('href="/hr/shifts/assignments/77"')
    const gone = await render({ ...decided, assignment_id: null })
    expect(gone).not.toContain('hrShifts.requests.assignment')
    expect(gone).not.toContain('/hr/shifts/assignments/')
  })

  it('shows none of them while the request waits', async () => {
    const html = await render({ ...decided, state: 'pending', decided_by: null, decided_at: null, assignment_id: null, schedule: null })
    expect(html).not.toContain('hrShifts.requests.decided')
    expect(html).not.toContain('hrShifts.requests.appliedSchedule')
    expect(html).not.toContain('/hr/shifts/assignments/')
  })
})

describe('/hr/shifts/requests/[requestId] withdraw', () => {
  it('offers the action only when the server says the reader can withdraw', () => {
    expect(mount(pending).byId('hr-shift-request-withdraw')).toBeTruthy()
    expect(mount({ ...pending, can_withdraw: false }).byId('hr-shift-request-withdraw')).toBeUndefined()
  })

  it('is disabled before hydration', () => {
    expect(mount(pending, false).byId('hr-shift-request-withdraw')!.props.disabled).toBe(true)
  })

  it('withdraws only after the confirmation', async () => {
    const page = mount(pending)
    await page.open()
    expect(page.confirm()!.props.title).toBe('hrShifts.requests.withdrawConfirm')
    await page.cancel()
    expect(page.confirm()).toBeUndefined()
    expect(withdraw).not.toHaveBeenCalled()
    await page.open()
    await page.accept()
    expect(withdraw).toHaveBeenCalledWith(12)
    expect(page.confirm()).toBeUndefined()
  })

  it.each([
    [403, 'shift_request_not_requester', 'notRequester', 0],
    [409, 'shift_request_decided', 'decided', 1],
  ])('a %i %s shows its own text', async (status, code, key, refetches) => {
    const page = mount(pending)
    withdraw.mockRejectedValueOnce(new ApiError(status, code, 'raw'))
    await page.open()
    await page.accept()
    expect(page.error()).toBe(`hrShifts.requests.${key}`)
    expect(refetch).toHaveBeenCalledTimes(refetches)
  })

  it('a withdrawn request shows no decider fields', async () => {
    const html = await render({ ...pending, state: 'withdrawn', can_withdraw: false })
    expect(html).not.toContain('hrShifts.requests.decided')
    expect(html).not.toContain('/hr/shifts/assignments/')
  })
})
