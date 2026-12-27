import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  AppointmentResourceListSchema, AppointmentResourceSchema,
  AppointmentTypeListSchema, AppointmentTypeSchema,
} from '@liwan/contracts'
import {
  appointmentTypeKeys, useAppointmentType, useAppointmentTypeMutation, useAppointmentTypes,
} from '../useAppointmentTypes'
import {
  appointmentResourceKeys, useAppointmentResourceMutation, useAppointmentResources,
} from '../useAppointmentResources'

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

describe('useAppointmentTypes', () => {
  it('lists types with company-scoped query key and active filter', async () => {
    stubNuxt()
    const q = useAppointmentTypes({ active: 'false', limit: 25, offset: 0 }, true) as unknown as QueryOptions
    expect(q.queryKey.value).toEqual(appointmentTypeKeys.list(7, { active: 'false', limit: 25, offset: 0 }))
    expect(q.enabled.value).toBe(true)
    mocks.api.mockResolvedValue({ items: [], total: 0 })
    await q.queryFn()
    expect(mocks.api).toHaveBeenCalledWith('/api/v1/appointments/types', {
      query: { active: 'false', limit: 25, offset: 0 },
      schema: AppointmentTypeListSchema,
    })
  })

  it('reads a single type only when id is positive and enabled', async () => {
    stubNuxt()
    const invalid = useAppointmentType(null, true) as unknown as QueryOptions
    expect(invalid.enabled.value).toBe(false)
    const valid = useAppointmentType(12, true) as unknown as QueryOptions
    expect(valid.enabled.value).toBe(true)
    expect(valid.queryKey.value).toEqual(appointmentTypeKeys.detail(7, 12))
    mocks.api.mockResolvedValue({})
    await valid.queryFn()
    expect(mocks.api).toHaveBeenCalledWith('/api/v1/appointments/types/12', { schema: AppointmentTypeSchema })
  })

  it('supports create, update, archive and unarchive and invalidates type queries', async () => {
    stubNuxt()
    const m = useAppointmentTypeMutation() as unknown as MutationOptions
    mocks.api.mockResolvedValue({})
    await m.mutationFn({ action: 'create', body: { name: 'استشارة', duration_minutes: 30, slot_minutes: 30 } })
    await m.mutationFn({ action: 'update', id: 4, body: { name: 'استشارة أولية', own_deadline_hours: 12 } })
    await m.mutationFn({ action: 'archive', id: 4 })
    await m.mutationFn({ action: 'unarchive', id: 4 })

    expect(mocks.api).toHaveBeenNthCalledWith(1, '/api/v1/appointments/types', {
      method: 'POST',
      body: { name: 'استشارة', duration_minutes: 30, slot_minutes: 30 },
      schema: AppointmentTypeSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(2, '/api/v1/appointments/types/4', {
      method: 'PATCH',
      body: { name: 'استشارة أولية', own_deadline_hours: 12 },
      schema: AppointmentTypeSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(3, '/api/v1/appointments/types/4/archive', {
      method: 'POST',
      body: {},
      schema: AppointmentTypeSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(4, '/api/v1/appointments/types/4/unarchive', {
      method: 'POST',
      body: {},
      schema: AppointmentTypeSchema,
    })
    await m.onSuccess()
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['appointments', 'types'] })
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['appointments', 'type'] })
  })
})

describe('useAppointmentResources', () => {
  it('lists resources with type and q filters', async () => {
    stubNuxt()
    const q = useAppointmentResources({ active: 'true', type: 'material', q: 'Room' }, true) as unknown as QueryOptions
    expect(q.queryKey.value).toEqual(appointmentResourceKeys.list(7, { active: 'true', type: 'material', q: 'Room' }))
    mocks.api.mockResolvedValue({ items: [], total: 0 })
    await q.queryFn()
    expect(mocks.api).toHaveBeenCalledWith('/api/v1/appointments/resources', {
      query: { active: 'true', type: 'material', q: 'Room' },
      schema: AppointmentResourceListSchema,
    })
  })

  it('supports create, update, archive and unarchive for material resources', async () => {
    stubNuxt()
    const m = useAppointmentResourceMutation() as unknown as MutationOptions
    mocks.api.mockResolvedValue({})
    await m.mutationFn({ action: 'create', body: { name: 'عيادة 1' } })
    await m.mutationFn({ action: 'update', id: 9, body: { name: 'عيادة 2' } })
    await m.mutationFn({ action: 'archive', id: 9 })
    await m.mutationFn({ action: 'unarchive', id: 9 })

    expect(mocks.api).toHaveBeenNthCalledWith(1, '/api/v1/appointments/resources', {
      method: 'POST',
      body: { name: 'عيادة 1' },
      schema: AppointmentResourceSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(2, '/api/v1/appointments/resources/9', {
      method: 'PATCH',
      body: { name: 'عيادة 2' },
      schema: AppointmentResourceSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(3, '/api/v1/appointments/resources/9/archive', {
      method: 'POST',
      body: {},
      schema: AppointmentResourceSchema,
    })
    expect(mocks.api).toHaveBeenNthCalledWith(4, '/api/v1/appointments/resources/9/unarchive', {
      method: 'POST',
      body: {},
      schema: AppointmentResourceSchema,
    })
    await m.onSuccess()
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({ queryKey: ['appointments', 'resources'] })
  })
})

// A pending booking has no start; any day bounds would filter it out on the server.
it('omits date bounds when requesting pending bookings', async () => {
  stubNuxt()
  const { useAppointmentBookings } = await import('../useAppointments')
  const q = useAppointmentBookings({ state: 'pending', from: '2026-12-26', to: '2026-12-26', limit: 25 }) as unknown as QueryOptions
  await q.queryFn()
  expect(mocks.api.mock.calls[0]?.[1].query).toEqual({ state: 'pending', limit: 25 })
})

it('loads all accessible active combinations beyond the first page', async () => {
  stubNuxt()
  const { useAppointmentCombinations } = await import('../useAppointmentCombinations')
  const q = useAppointmentCombinations() as unknown as QueryOptions
  const first = { id: 5, name: 'Room A', resource_ids: [1], forced_calendar_id: null, active: true }
  const second = { id: 6, name: 'Room B', resource_ids: [2], forced_calendar_id: null, active: true }
  mocks.api.mockResolvedValueOnce({ items: [first], total: 2 }).mockResolvedValueOnce({ items: [second], total: 2 })
  expect(await q.queryFn()).toEqual({ items: [first, second], total: 2 })
  expect(mocks.api.mock.calls.map(call => call[1].query)).toEqual([
    { active: 'true', limit: 200, offset: 0 }, { active: 'true', limit: 200, offset: 1 },
  ])
})
