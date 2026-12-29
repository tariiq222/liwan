import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { AppointmentBookingCreateSchema } from '@liwan/contracts'
import { bookingDateTime, bookingParts, bookingTimestamp } from '../../../utils/appointmentTime'
import { useCustomerConflict } from '../../../composables/customers/useCustomerConflict'
import { ApiError } from '../../../composables/useApi'
import manifest from '../../../modules/appointments/manifest'

function setup(relative: string, extra: Record<string, unknown> = {}, props = {}) {
  const file = resolve(import.meta.dirname, relative)
  const descriptor = parse(readFileSync(file, 'utf8'), { filename: file }).descriptor
  const script = compileScript(descriptor, { id: 'appointment-workflow' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const read = (data: unknown) => ({ data: Vue.ref(data), error: Vue.ref(null), isLoading: Vue.ref(false), isError: Vue.ref(false), isFetching: Vue.ref(false), refetch: vi.fn() })
  const mutateAsync = vi.fn().mockResolvedValue({ id: 12 })
  const settings = { phone_field: 'optional', email_field: 'optional', national_id_field: 'optional', notes_field: 'optional', visit_reason_field: 'optional', walk_in_allowed: true }
  const known: Record<string, unknown> = {
    ...Vue, _defineComponent: Vue.defineComponent, _unref: Vue.unref,
    useRoute: () => ({ query: {}, params: {}, path: '/appointments/new', fullPath: '/appointments' }),
    useRouter: () => ({ replace: vi.fn() }), useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }),
    useAccess: () => ({ can: (key: string) => key !== 'appointments.bookings.manage' }), useHydrated: () => Vue.ref(true), useNow: () => Vue.ref(new Date()),
    safeReturnTo: () => '/appointments', navigateTo: vi.fn(), bookingDateTime, bookingParts, bookingTimestamp, focusFormField: vi.fn(), useCustomerConflict,
    useAppointmentTypes: () => read({ items: [{ id: 1, name: 'Consultation', timezone: 'Asia/Riyadh' }], total: 1 }),
    useAppointmentReasons: () => read({ items: [{ id: 3, name: 'Checkup' }], total: 1 }),
    useAppointmentCombinations: () => read({ items: [{ id: 5, name: 'Room', active: true }], total: 1 }),
    useAppointmentSettings: () => read(settings),
    useAppointmentBookingMutation: () => ({ mutateAsync, isPending: Vue.ref(false) }),
    useAppointmentTypeMutation: () => ({ mutateAsync, isPending: Vue.ref(false) }),
    ...extra,
  }
  const scope = new Proxy(known, { has: () => true, get: (target, name) => typeof name === 'string' ? name in target ? target[name] : (globalThis as Record<string, unknown>)[name] : undefined })
  const component = new Function('scope', `with (scope) { ${code} }`)(scope)
  const state = Vue.proxyRefs(component.setup(props, { expose: () => {}, emit: () => {} }))
  return { state, mutateAsync }
}

function fill(state: Record<string, unknown>) {
  state.typeId = '1'; state.requesterName = 'Sara'; state.day = '2027-01-04'; state.time = '10:00'
}

describe('staff appointment booking contract', () => {
  it('creates a walk-in without a chosen date or start in the request', async () => {
    const { state, mutateAsync } = setup('../new.vue')
    state.typeId = '1'; state.requesterName = 'Sara'; state.walkIn = true
    await state.save()
    expect(mutateAsync).toHaveBeenCalledOnce()
    const body = mutateAsync.mock.calls[0]![0].body
    expect(body).not.toHaveProperty('start')
    expect(AppointmentBookingCreateSchema.safeParse(body).success).toBe(true)
  })
  it('reads the typed day and time in the selected type zone', async () => {
    const { state, mutateAsync } = setup('../new.vue')
    fill(state)
    await state.save()
    expect(mutateAsync.mock.calls[0]![0].body.start).toBe('2027-01-04T07:00:00Z')
  })
  it('round-trips the edit inputs in the booking zone', async () => {
    const record = Vue.ref({ id: 12, start: '2026-12-28T03:00:00Z', timezone: 'Asia/Riyadh', requester_name: 'Sara' })
    const { state, mutateAsync } = setup('../[id]/edit.vue', {
      useRoute: () => ({ params: { id: '12' }, query: {}, path: '/appointments/12/edit' }),
      useAppointmentBooking: () => ({ data: record, error: Vue.ref(null), isLoading: Vue.ref(false) }),
    })
    expect([state.day, state.time, state.dirty]).toEqual(['2026-12-28', '06:00', false])
    state.time = '07:30'
    await state.save()
    expect(mutateAsync.mock.calls[0]![0].body).toEqual({ start: '2026-12-28T04:30:00Z' })
  })
  it('keeps the stored start of an untouched edit form in a repeated hour', async () => {
    // 01:30 on 1 November 2026 happens twice in New York; this booking holds the second one.
    const record = Vue.ref({ id: 12, start: '2026-11-01T06:30:00Z', timezone: 'America/New_York', requester_name: 'Sara' })
    const { state, mutateAsync } = setup('../[id]/edit.vue', {
      useRoute: () => ({ params: { id: '12' }, query: {}, path: '/appointments/12/edit' }),
      useAppointmentBooking: () => ({ data: record, error: Vue.ref(null), isLoading: Vue.ref(false) }),
    })
    expect([state.day, state.time, state.dirty]).toEqual(['2026-11-01', '01:30', false])
    await state.save()
    expect(mutateAsync.mock.calls[0]![0].body).toEqual({ start: '2026-11-01T06:30:00Z' })
  })
  it('asks only for the type when a day and a time are typed before it', async () => {
    const { state, mutateAsync } = setup('../new.vue')
    fill(state)
    state.typeId = ''
    await state.save()
    expect(state.summaryErrors.map((error: { field: string }) => error.field)).toEqual(['appointments-type'])
    expect(mutateAsync).not.toHaveBeenCalled()
  })
  it('keeps scheduled booking timestamps and uses write capability', async () => {
    const { state, mutateAsync } = setup('../new.vue')
    fill(state)
    await state.save()
    expect(mutateAsync.mock.calls[0]![0].body.start).toMatch(/^2027-01-04T/)
    expect(state.canManage).toBe(true)
    expect(manifest.routeCapabilities?.find(rule => rule.pattern.test('/appointments/new'))?.capability).toBe('appointments.bookings.write')
  })
  it('requires company fields and never sends hidden fields', async () => {
    const data = Vue.ref({ phone_field: 'hidden', email_field: 'required', national_id_field: 'required', notes_field: 'hidden', visit_reason_field: 'required', walk_in_allowed: false })
    const { state, mutateAsync } = setup('../new.vue', { useAppointmentSettings: () => ({ data, isLoading: Vue.ref(false), error: Vue.ref(null) }) })
    fill(state)
    await state.save()
    expect(mutateAsync).not.toHaveBeenCalled()
    state.requesterEmail = 'sara@example.com'; state.nationalId = '123'; state.visitReasonId = '3'; state.requesterPhone = '0500000000'; state.notes = 'hidden stale draft'
    await state.save()
    expect(mutateAsync.mock.calls[0]![0].body).toMatchObject({ requester: { name: 'Sara', email: 'sara@example.com' }, national_id: '123', visit_reason_id: 3 })
    expect(mutateAsync.mock.calls[0]![0].body).not.toHaveProperty('notes')
    expect(mutateAsync.mock.calls[0]![0].body.requester).not.toHaveProperty('phone')
  })
  it('names each missing required field on the field and in the summary', async () => {
    const data = Vue.ref({ phone_field: 'required', email_field: 'required', national_id_field: 'required', notes_field: 'required', visit_reason_field: 'required', walk_in_allowed: false })
    const { state } = setup('../new.vue', {
      useAppointmentSettings: () => ({ data, isLoading: Vue.ref(false), error: Vue.ref(null) }),
      useI18n: () => ({ t: (key: string, params?: { field: string }) => params ? `${key}:${params.field}` : key, locale: Vue.ref('en') }),
    })
    fill(state)
    await state.save()
    const messages = [state.phoneError, state.emailError, state.nationalIdError, state.notesError, state.visitReasonError]
    expect(messages).toEqual([
      'appointments.form.fieldRequired:appointments.form.phone',
      'appointments.form.fieldRequired:appointments.settings.requester.fields.email_field',
      'appointments.form.fieldRequired:appointments.settings.requester.fields.national_id_field',
      'appointments.form.fieldRequired:appointments.record.notes',
      'appointments.form.fieldRequired:appointments.form.visitReason',
    ])
    expect(state.summaryErrors.map((error: { message: string }) => error.message)).toEqual(messages)
  })
  it('retries customer conflicts with the selected requester id', async () => {
    const { state, mutateAsync } = setup('../new.vue')
    fill(state)
    mutateAsync.mockRejectedValueOnce(new ApiError(409, 'conflict', 'same phone', undefined, { candidates: [{ id: 4, name: 'Sara', phone_last4: '1234' }] }))
    await state.save()
    expect(state.conflict.candidates.value).toHaveLength(1)
    await state.conflict.choose({ customer_id: 4 })
    expect(mutateAsync.mock.calls[1]![0].body.requester_id).toBe(4)
    expect(mutateAsync.mock.calls[1]![0].body).not.toHaveProperty('requester')
  })
  it('links selected available combinations when creating a type', async () => {
    const { state, mutateAsync } = setup('../../../components/appointments/AppointmentTypeForm.vue', {}, { backTo: '/appointments/types' })
    state.name = 'Consultation'; state.combinationIds = ['5']
    await state.submit()
    expect(mutateAsync.mock.calls[0]![0].body.combination_ids).toEqual([5])
  })
})

describe('booking action eligibility', () => {
  it('shows confirmation and attendance after the modification deadline', () => {
    const record = Vue.ref({ id: 12, state: 'scheduled', attendance: null, is_modifiable: false, start: '2020-01-01T10:00:00Z', requester_name: 'Sara' })
    const { state } = setup('../[id].vue', {
      useRoute: () => ({ params: { id: '12' }, query: {}, path: '/appointments/12' }),
      useToast: () => ({ add: vi.fn() }), useRecentRecords: () => ({ remember: vi.fn() }),
      useAppointmentBooking: () => ({ data: record, error: Vue.ref(null) }),
      useAppointmentSettings: () => ({ data: Vue.ref({ attendance_tracking: true }), isError: Vue.ref(false) }),
      bookingCancelGate: () => 'ready', isCancelReasonRequired: () => false, appointmentAttendanceOptions: () => ['arrived', 'no_show'],
    })
    expect(state.primaryAction?.testId).toBe('appointments-confirm')
    expect(state.secondaryActions.map((action: { label: string }) => action.label)).toContain('appointments.record.markArrived')
  })
})
