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

function mount({ state = 'pending', manage = true, mayDecide = true, hydrated = true, loading = false, failure = null as Error | null, schedules = [{ id: 5, name: 'evenings' }] } = {}) {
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
        useAllHrShiftSchedules: () => ({ data: Vue.ref({ items: schedules, total: schedules.length }), isLoading: Vue.ref(loading), error: Vue.ref(failure), refetch }),
      },
    },
    globals: { useAccess: () => ({ can: (capability: string) => manage && capability === 'hr.shifts.manage', mayDecide: Vue.ref(mayDecide) }) },
  })
  const app = hostRenderer.createApp({ render: () => Vue.h(Component, { request: { id: 12, state }, onStale: stale }) })
  const stubs = {
    ...DEFAULT_STUBS, UAlert: passthrough('alert'), UButton: passthrough('button'), UFormField: passthrough('field'),
    USelectMenu: control('select-menu'), UTextarea: control('text-area'), SharedFormSection: passthrough('section'),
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
  it('apply and reject render only with hr.shifts.manage, for an identity that may decide and for a pending request', () => {
    const pending = mount()
    expect(pending.byId('hr-shift-request-apply')).toBeTruthy()
    expect(pending.byId('hr-shift-request-reject')).toBeTruthy()
    for (const options of [{ manage: false }, { mayDecide: false }, { state: 'applied' }, { state: 'rejected' }, { state: 'withdrawn' }]) {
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

  it.each([
    [403, 'shift_request_own_decision', 'ownRequest'],
    [409, 'shift_request_employee_unavailable', 'employeeUnavailable'],
    [422, 'shift_request_schedule_unavailable', 'scheduleUnavailable'],
  ])('a %i %s shows its own text', async (status, code, key) => {
    const form = await refused(new ApiError(status, code, 'raw'))
    expect(form.error()).toBe(`hrShifts.requests.${key}`)
    expect(form.stale).not.toHaveBeenCalled()
  })

  // useApi has already worded these in the UI language: a generic refusal is the app's forbidden message.
  it.each(['forbidden', 'support_cannot_decide'])('a 403 %s shows the message useApi gave it', async (code) => {
    const form = await refused(new ApiError(403, code, 'the app forbidden text'))
    expect(form.error()).toBe('the app forbidden text')
  })

  it('searches every active schedule in the picker, past the first page', () => {
    const many = Array.from({ length: 201 }, (_, index) => ({ id: index + 1, name: `schedule ${index + 1}` }))
    const picker = mount({ schedules: many }).node('schedule')
    expect(picker.type).toBe('select-menu')
    expect(picker.props.items).toHaveLength(201)
    expect((picker.props.items as { value: string; label: string }[]).at(-1)).toEqual({ value: '201', label: 'schedule 201' })
    expect(picker.props['value-key'] ?? picker.props.valueKey).toBe('value')
  })

  it('a 422 shift_request_schedule_unavailable refetches the schedules and clears the choice', async () => {
    const form = await refused(new ApiError(422, 'shift_request_schedule_unavailable', 'raw'))
    expect(form.refetch).toHaveBeenCalledTimes(1)
    expect(form.node('schedule').props['model-value'] ?? form.node('schedule').props.modelValue).toBeUndefined()
    expect(form.disabled('apply')).toBe(true)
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
