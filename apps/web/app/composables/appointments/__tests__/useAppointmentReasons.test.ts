import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  AppointmentBookingCancelSchema, AppointmentBookingSchema,
  AppointmentReasonListSchema, AppointmentReasonSchema,
} from '@liwan/contracts'
import {
  appointmentReasonKeys, bookingCancelBody, bookingCancelGate, canSubmitBookingCancel, isCancelReasonRefusal,
  isCancelReasonRequired, mergeReasonRows, useAppointmentReasonMutation, useAppointmentReasons,
} from '../useAppointmentReasons'
import { useAppointmentBookingMutation } from '../useAppointments'

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  client: { invalidateQueries: vi.fn() },
}))
const companyId = ref<number | undefined>(7)

vi.mock('@tanstack/vue-query', async original => ({
  ...await original<object>(),
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => mocks.client,
}))

type QueryOptions = {
  queryKey: { value: unknown }
  enabled: { value: boolean }
  queryFn: () => Promise<unknown>
}
type MutationOptions = {
  mutationFn: (cmd: unknown) => Promise<unknown>
  onSuccess: () => Promise<void>
}

function stubNuxt() {
  vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
  vi.stubGlobal('useMe', () => ({ me: ref({ company: { id: companyId.value } }) }))
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('useAppointmentReasons', () => {
  it('lists reasons with company-scoped query key and kind/active filters', async () => {
    stubNuxt()
    const q = useAppointmentReasons({ kind: 'cancel', active: 'true', limit: 200 }, true) as unknown as QueryOptions
    expect(q.queryKey.value).toEqual(appointmentReasonKeys.list(7, { kind: 'cancel', active: 'true', limit: 200 }))
    expect(q.enabled.value).toBe(true)
    mocks.api.mockResolvedValue({ items: [], total: 0 })
    await q.queryFn()
    expect(mocks.api).toHaveBeenCalledWith('/api/v1/appointments/reasons', {
      query: { kind: 'cancel', active: 'true', limit: 200 },
      schema: AppointmentReasonListSchema,
    })
  })

  it('stays disabled when enabled is false or session has no user', () => {
    vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
    vi.stubGlobal('useMe', () => ({ me: ref(null) }))
    const q = useAppointmentReasons({ kind: 'cancel' }, true) as unknown as QueryOptions
    expect(q.enabled.value).toBe(false)
  })

  it('supports create, update, archive and unarchive and invalidates reason queries', async () => {
    stubNuxt()
    const m = useAppointmentReasonMutation() as unknown as MutationOptions
    mocks.api.mockResolvedValue({})
    await m.mutationFn({ action: 'create', body: { kind: 'cancel', name: 'تغيّر الموعد' } })
    await m.mutationFn({ action: 'update', id: 12, body: { name: 'تغيّر الظرف' } })
    await m.mutationFn({ action: 'archive', id: 12 })
    await m.mutationFn({ action: 'unarchive', id: 12 })

    expect(mocks.api).toHaveBeenNthCalledWith(1, '/api/v1/appointments/reasons', {
      method: 'POST',
      body: { kind: 'cancel', name: 'تغيّر الموعد' },
      schema: AppointmentReasonSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(2, '/api/v1/appointments/reasons/12', {
      method: 'PATCH',
      body: { name: 'تغيّر الظرف' },
      schema: AppointmentReasonSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(3, '/api/v1/appointments/reasons/12/archive', {
      method: 'POST',
      body: {},
      schema: AppointmentReasonSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(4, '/api/v1/appointments/reasons/12/unarchive', {
      method: 'POST',
      body: {},
      schema: AppointmentReasonSchema,
    })
    await m.onSuccess()
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['appointments', 'reasons'] })
  })
})

describe('staff cancel body in both setting modes', () => {
  const activeReasons = [{ id: 41 }, { id: 42 }]

  it('requires a reason only when the setting is on and active cancel reasons exist', () => {
    expect(isCancelReasonRequired(true, activeReasons)).toBe(true)
    expect(canSubmitBookingCancel(true, activeReasons, undefined)).toBe(false)
    expect(canSubmitBookingCancel(true, activeReasons, 41)).toBe(true)
    expect(AppointmentBookingCancelSchema.parse(bookingCancelBody(41))).toEqual({ reason_id: 41 })

    expect(isCancelReasonRequired(true, [])).toBe(false)
    expect(canSubmitBookingCancel(true, [], undefined)).toBe(true)
    expect(AppointmentBookingCancelSchema.parse(bookingCancelBody(undefined))).toEqual({})
  })

  it('keeps the reason optional when the setting is off, with or without active reasons', () => {
    expect(isCancelReasonRequired(false, activeReasons)).toBe(false)
    expect(canSubmitBookingCancel(false, activeReasons, undefined)).toBe(true)
    expect(canSubmitBookingCancel(false, activeReasons, 42)).toBe(true)
    expect(AppointmentBookingCancelSchema.parse(bookingCancelBody(undefined))).toEqual({})
    expect(AppointmentBookingCancelSchema.parse(bookingCancelBody(42))).toEqual({ reason_id: 42 })

    expect(isCancelReasonRequired(false, [])).toBe(false)
    expect(canSubmitBookingCancel(false, [], undefined)).toBe(true)
  })

  it('sends the contract-typed cancel body through useAppointmentBookingMutation and invalidates booking queries', async () => {
    stubNuxt()
    const m = useAppointmentBookingMutation() as unknown as MutationOptions
    mocks.api.mockResolvedValue({})

    await m.mutationFn({ action: 'cancel', id: 9, body: bookingCancelBody(undefined) })
    await m.mutationFn({ action: 'cancel', id: 9, body: bookingCancelBody(41) })

    expect(mocks.api).toHaveBeenNthCalledWith(1, '/api/v1/appointments/bookings/9/cancel', {
      method: 'POST',
      body: {},
      schema: AppointmentBookingSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(2, '/api/v1/appointments/bookings/9/cancel', {
      method: 'POST',
      body: { reason_id: 41 },
      schema: AppointmentBookingSchema,
    })
    await m.onSuccess()
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['appointments', 'bookings'] })
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['appointments', 'booking'] })
  })
})

describe('bookingCancelGate', () => {
  const answered = { data: {}, isError: false }
  const loading = { data: undefined, isError: false }
  const failed = { data: undefined, isError: true }

  it('waits while either read has no answer yet', () => {
    expect(bookingCancelGate(loading, answered)).toBe('loading')
    expect(bookingCancelGate(answered, loading)).toBe('loading')
    expect(bookingCancelGate(failed, loading)).toBe('loading')
  })

  it('blocks when either read failed with no data', () => {
    expect(bookingCancelGate(failed, answered)).toBe('error')
    expect(bookingCancelGate(answered, failed)).toBe('error')
  })

  it('stays ready on cached data even after a failed refetch', () => {
    expect(bookingCancelGate(answered, answered)).toBe('ready')
    expect(bookingCancelGate({ data: {}, isError: true }, answered)).toBe('ready')
  })

  it('recognises only a 422 on reason_id as a reason refusal', () => {
    expect(isCancelReasonRefusal({ status: 422, field: 'reason_id' })).toBe(true)
    expect(isCancelReasonRefusal({ status: 422, field: 'start' })).toBe(false)
    expect(isCancelReasonRefusal({ status: 409, field: 'reason_id' })).toBe(false)
    expect(isCancelReasonRefusal(undefined)).toBe(false)
  })
})

describe('mergeReasonRows', () => {
  const kept = { id: 1, active: true }
  const moved = (active: boolean) => ({ id: 2, active })
  const old = { id: 3, active: false }

  it('takes an archived row from the archived list when that answer is newer', () => {
    expect(mergeReasonRows(
      { items: [kept, moved(true)], updatedAt: 10 },
      { items: [moved(false), old], updatedAt: 20 },
    )).toEqual([kept, moved(false), old])
  })

  it('takes a restored row from the active list when that answer is newer', () => {
    expect(mergeReasonRows(
      { items: [kept, moved(true)], updatedAt: 30 },
      { items: [moved(false), old], updatedAt: 20 },
    )).toEqual([kept, moved(true), old])
  })
})
