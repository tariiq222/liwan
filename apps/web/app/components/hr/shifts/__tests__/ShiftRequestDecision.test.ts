import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../../composables/useApi'

const control = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  emits: ['update:modelValue'],
  setup: (_, { attrs, emit }) => () => Vue.h(tag, { ...attrs, choose: (value: unknown) => emit('update:modelValue', value) }),
})
const passthrough = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()),
})

const settle = () => new Promise(resolve => setTimeout(resolve))

function mount({ state = 'pending', manage = true, hydrated = true, loading = false, failure = null as Error | null } = {}) {
  const refetch = vi.fn()
  const apply = vi.fn(async () => undefined)
  const reject = vi.fn(async () => undefined)
  const stale = vi.fn()
  const mutation = (mutateAsync: unknown) => () => ({ mutateAsync, isPending: Vue.ref(false) })
  const Component = loadShared(resolve(import.meta.dirname, '../ShiftRequestDecision.vue'), {
    hydrated,
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/useHrShiftRequests': { useApplyHrShiftRequest: mutation(apply), useRejectHrShiftRequest: mutation(reject) },
      '@/composables/useHrShifts': {
        useHrShiftSchedules: () => ({ data: Vue.ref({ items: [{ id: 5, name: 'evenings' }], total: 1 }), isLoading: Vue.ref(loading), error: Vue.ref(failure), refetch }),
      },
    },
    globals: { useAccess: () => ({ can: (capability: string) => manage && capability === 'hr.shifts.manage' }) },
  })
  const app = hostRenderer.createApp({ render: () => Vue.h(Component, { request: { id: 12, state }, onStale: stale }) })
  const stubs = {
    ...DEFAULT_STUBS, UAlert: passthrough('alert'), UButton: passthrough('button'), UFormField: passthrough('field'),
    USelect: control('select-field'), UTextarea: control('text-area'), SharedFormSection: passthrough('section'),
    SharedUnsavedChanges: passthrough('unsaved'), SharedPageState: pageStateStub,
  }
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)
  const node = (id: string) => byId(`hr-shift-request-${id}`)!
  return {
    apply, reject, stale, refetch, byId, node,
    unsaved: () => findNode(host, candidate => candidate.type === 'unsaved')!,
    disabled: (id: string) => Boolean(node(id).props.disabled),
    async choose(id: string, value: unknown) {
      ;(node(id).props.choose as (value: unknown) => void)(value)
      await Vue.nextTick()
    },
    async click(id: string) {
      ;(node(id).props.onClick as () => void)()
      await settle()
    },
    error: () => node('error')?.props.title,
  }
}

describe('ShiftRequestDecision', () => {
  it('apply and reject render only with hr.shifts.manage and only for a pending request', () => {
    const pending = mount()
    expect(pending.byId('hr-shift-request-apply')).toBeTruthy()
    expect(pending.byId('hr-shift-request-reject')).toBeTruthy()
    for (const options of [{ manage: false }, { state: 'applied' }, { state: 'rejected' }]) {
      const form = mount(options)
      expect(form.byId('hr-shift-request-apply')).toBeUndefined()
      expect(form.byId('hr-shift-request-reject')).toBeUndefined()
    }
  })

  it('apply is off until a schedule is chosen and reject until a reason is typed', async () => {
    const form = mount()
    expect(form.disabled('apply')).toBe(true)
    expect(form.disabled('reject')).toBe(true)
    await form.choose('reason', '   ')
    expect(form.disabled('reject')).toBe(true)
    await form.choose('schedule', '5')
    await form.click('apply')
    expect(form.apply).toHaveBeenCalledWith({ id: 12, schedule_id: 5 })
    await form.choose('reason', ' no cover ')
    await form.click('reject')
    expect(form.reject).toHaveBeenCalledWith({ id: 12, reason: 'no cover' })
  })

  async function refused(error: ApiError) {
    const form = mount()
    form.apply.mockRejectedValueOnce(error)
    await form.choose('schedule', '5')
    await form.click('apply')
    return form
  }

  it('a 409 shift_request_decided shows the decided text and refetches', async () => {
    const form = await refused(new ApiError(409, 'shift_request_decided', 'raw'))
    expect(form.error()).toBe('hrShifts.requests.decided')
    expect(form.stale).toHaveBeenCalledTimes(1)
  })

  it('a 403 forbidden shows the own-request text', async () => {
    const form = await refused(new ApiError(403, 'forbidden', 'raw'))
    expect(form.error()).toBe('hrShifts.requests.ownRequest')
    expect(form.stale).not.toHaveBeenCalled()
  })

  it('a 422 assignment_overlap shows the overlap text and keeps the form', async () => {
    const form = await refused(new ApiError(422, 'assignment_overlap', 'raw'))
    expect(form.error()).toBe('hrShifts.requests.overlap')
    expect(form.node('schedule').props['model-value'] ?? form.node('schedule').props.modelValue).toBe('5')
    expect(form.disabled('apply')).toBe(false)
  })

  it('controls are disabled before hydration', async () => {
    const form = mount({ hydrated: false })
    await form.choose('schedule', '5')
    await form.choose('reason', 'no cover')
    for (const id of ['schedule', 'reason', 'apply', 'reject']) expect(form.disabled(id)).toBe(true)
  })

  it('guards a typed decision when the route moves to another request', async () => {
    const form = mount()
    await form.choose('reason', 'no cover')
    expect(form.unsaved().props).toHaveProperty('guard-route-updates')
    expect(form.unsaved().props.dirty).toBe(true)
  })

  it('shows the schedules still loading or failed with a retry, and keeps the rejection usable', () => {
    const loading = mount({ loading: true })
    expect(loading.byId('page-state-loading')).toBeTruthy()
    expect(loading.byId('hr-shift-request-apply')).toBeUndefined()

    const failed = mount({ failure: new Error('offline') })
    ;(failed.byId('page-state-error')!.props.onRetry as () => void)()
    expect(failed.refetch).toHaveBeenCalledTimes(1)
    expect(failed.byId('hr-shift-request-apply')).toBeUndefined()
    expect(failed.byId('hr-shift-request-reject')).toBeTruthy()
  })
})
