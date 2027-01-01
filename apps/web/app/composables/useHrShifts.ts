import { useHrOwnIdentity } from './useHrOwnIdentity'
import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import {
  HrShiftAssignmentListSchema,
  HrShiftAssignmentSchema,
  HrShiftMyWeekSchema,
  HrShiftRosterSchema,
  HrShiftScheduleListSchema,
  HrShiftScheduleSchema,
  HrShiftSettingsSchema,
  type HrShiftSettingsPatch,
  type HrShiftAssignment,
  type HrShiftAssignmentCreate,
  type HrShiftAssignmentPatch,
  type HrShiftSchedule,
  type HrShiftWeek,
  type HrShiftWeekSet,
  type HrShiftScheduleCreate,
  type HrShiftSchedulePatch,
} from '@liwan/contracts'
import { fetchAllPages } from '../utils/pagedList'

export type { HrShiftAssignment, HrShiftSchedule, HrShiftWeek }

/** One page of a list route; the pages own the actual size. */
export const HR_SHIFTS_PAGE_SIZE = 25

/** `true`/`false` list only that side; `all` includes the archived schedules. */
export type HrShiftScheduleActive = 'true' | 'false' | 'all'

export interface HrShiftScheduleListParams {
  active: HrShiftScheduleActive
  limit: number
  offset: number
}

export interface HrShiftAssignmentListParams {
  employee_id: number | null
  schedule_id: number | null
  on_date: string | null
  limit: number
  offset: number
}

export const hrShiftKeys = {
  all: ['hr', 'shifts'] as const,
  schedules: (params: HrShiftScheduleListParams) => ['hr', 'shifts', 'schedules', params] as const,
  schedule: (id: number) => ['hr', 'shifts', 'schedule', id] as const,
  assignments: (params: HrShiftAssignmentListParams) => ['hr', 'shifts', 'assignments', params] as const,
  assignment: (id: number) => ['hr', 'shifts', 'assignment', id] as const,
  mine: ['hr', 'shifts', 'me'] as const,
  roster: (weekStart: string, offset: number) => ['hr', 'shifts', 'roster', weekStart, offset] as const,
  myWeek: ['hr', 'shifts', 'me', 'week'] as const,
  settings: ['hr', 'shifts', 'settings'] as const,
}

/** The schedule list query: the default is "active only", so `true` sends no filter. */
export function hrShiftScheduleQuery(params: HrShiftScheduleListParams) {
  return {
    active: params.active === 'true' ? undefined : params.active,
    limit: params.limit,
    offset: params.offset,
  }
}

/** The assignment list query: every filter is optional and absent when unset. */
export function hrShiftAssignmentQuery(params: HrShiftAssignmentListParams) {
  return {
    employee_id: params.employee_id ?? undefined,
    schedule_id: params.schedule_id ?? undefined,
    on_date: params.on_date ?? undefined,
    limit: params.limit,
    offset: params.offset,
  }
}

/** The date range of an assignment as words; either end may be open. */
export function useHrShiftPeriod() {
  const { t } = useI18n()
  return (row: Pick<HrShiftAssignment, 'date_start' | 'date_end'>) => {
    if (row.date_start && row.date_end) return t('hrShifts.range', { from: row.date_start, to: row.date_end })
    if (row.date_start) return t('hrShifts.rangeFrom', { from: row.date_start })
    if (row.date_end) return t('hrShifts.rangeUntil', { to: row.date_end })
    return t('hrShifts.rangeOpen')
  }
}

async function refreshShifts(qc: QueryClient) {
  await qc.invalidateQueries({ queryKey: hrShiftKeys.all })
}

export function useHrShiftSchedules(params: MaybeRefOrGetter<HrShiftScheduleListParams>) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrShiftKeys.schedules(toValue(params))),
    placeholderData: keepPreviousData,
    enabled: computed(() => can('hr.shifts.read')),
    queryFn: () => $api('/api/v1/hr/shifts/schedules', {
      query: hrShiftScheduleQuery(toValue(params)),
      schema: HrShiftScheduleListSchema,
    }),
  })
}

const SCHEDULE_OPTIONS_PAGE_SIZE = 200

/** Every active schedule: the schedules API has no search, so a searchable picker reads all its pages. */
export function fetchActiveHrShiftSchedules($api: ReturnType<typeof useApi>['$api'], signal?: AbortSignal) {
  return fetchAllPages(offset => $api('/api/v1/hr/shifts/schedules', {
    query: { limit: SCHEDULE_OPTIONS_PAGE_SIZE, offset },
    schema: HrShiftScheduleListSchema,
    signal,
  }), signal)
}

export function useAllHrShiftSchedules() {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: [...hrShiftKeys.all, 'schedules', 'every-active'],
    enabled: computed(() => can('hr.shifts.read')),
    queryFn: ({ signal }) => fetchActiveHrShiftSchedules($api, signal),
  })
}

export function useHrShiftSchedule(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrShiftKeys.schedule(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`/api/v1/hr/shifts/schedules/${toValue(id)}`, { schema: HrShiftScheduleSchema }),
  })
}

export function useHrShiftAssignments(params: MaybeRefOrGetter<HrShiftAssignmentListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrShiftKeys.assignments(toValue(params))),
    placeholderData: keepPreviousData,
    enabled: computed(() => can('hr.shifts.read') && toValue(enabled)),
    queryFn: () => $api('/api/v1/hr/shifts/assignments', {
      query: hrShiftAssignmentQuery(toValue(params)),
      schema: HrShiftAssignmentListSchema,
    }),
  })
}

export function useHrShiftAssignment(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrShiftKeys.assignment(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id) && can('hr.shifts.read')),
    queryFn: () => $api(`/api/v1/hr/shifts/assignments/${toValue(id)}`, { schema: HrShiftAssignmentSchema }),
  })
}

/** The caller's own planning rows: the only list an employee without hr.shifts.read may read. */
export function useMyHrShiftAssignments(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const identity = useHrOwnIdentity()
  const { canPersonal } = useAccess()
  return useQuery({
    queryKey: computed(() => [...hrShiftKeys.mine, identity.scope.value]),
    enabled: computed(() => identity.ready.value && toValue(enabled) && canPersonal('hr.employees.read')),
    queryFn: () => $api('/api/v1/hr/shifts/me', { schema: HrShiftAssignmentListSchema }),
  })
}

export function useCreateHrShiftSchedule() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: (body: HrShiftScheduleCreate) =>
      $api('/api/v1/hr/shifts/schedules', { method: 'POST', body, schema: HrShiftScheduleSchema }),
    onSuccess: async (schedule) => {
      qc.setQueryData(hrShiftKeys.schedule(schedule.id), schedule)
      await refreshShifts(qc)
    },
  })
}

export function useUpdateHrShiftSchedule() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: HrShiftSchedulePatch }) =>
      $api(`/api/v1/hr/shifts/schedules/${id}`, { method: 'PATCH', body: patch, schema: HrShiftScheduleSchema }),
    onSuccess: async (schedule) => {
      qc.setQueryData(hrShiftKeys.schedule(schedule.id), schedule)
      await refreshShifts(qc)
    },
  })
}

export function useArchiveHrShiftSchedule() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: (id: number) =>
      $api(`/api/v1/hr/shifts/schedules/${id}/archive`, { method: 'POST', body: {}, schema: HrShiftScheduleSchema }),
    onSuccess: async (schedule) => {
      qc.setQueryData(hrShiftKeys.schedule(schedule.id), schedule)
      await refreshShifts(qc)
    },
  })
}

export function useCreateHrShiftAssignment() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: (body: HrShiftAssignmentCreate) =>
      $api('/api/v1/hr/shifts/assignments', { method: 'POST', body, schema: HrShiftAssignmentSchema }),
    onSuccess: () => refreshShifts(qc),
  })
}

export function useUpdateHrShiftAssignment() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: HrShiftAssignmentPatch }) =>
      $api(`/api/v1/hr/shifts/assignments/${id}`, { method: 'PATCH', body: patch, schema: HrShiftAssignmentSchema }),
    onSuccess: async (assignment) => {
      qc.setQueryData(hrShiftKeys.assignment(assignment.id), assignment)
      await refreshShifts(qc)
    },
  })
}

export function useDeleteHrShiftAssignment() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: (id: number) => $api<{ id: number }>(`/api/v1/hr/shifts/assignments/${id}`, { method: 'DELETE' }),
    onSuccess: () => refreshShifts(qc),
  })
}

/**
 * Policy of the working company for employee readers and shift-policy managers. `mine` is the personal schedule's
 * read: it is served from the home company, where the caller's shifts live, and needs only the personal capability.
 */
export function useHrShiftSettings(enabled: MaybeRefOrGetter<boolean> = true, options: { mine?: boolean } = {}) {
  const { $api } = useApi()
  const identity = useHrOwnIdentity()
  const { can, canPersonal } = useAccess()
  const mine = options.mine === true
  return useQuery({
    queryKey: computed(() => mine ? [...hrShiftKeys.settings, identity.scope.value, 'mine'] : [...hrShiftKeys.settings, identity.scope.value]),
    enabled: computed(() => identity.ready.value && toValue(enabled) && (mine ? canPersonal('hr.employees.read') : can('hr.employees.read') || can('hr.shifts.manage'))),
    queryFn: () => $api('/api/v1/hr/shifts/settings', { query: { mine: mine ? '1' : undefined }, schema: HrShiftSettingsSchema }),
  })
}

export function usePatchHrShiftSettings() {
  const qc = useQueryClient()
  const { $api } = useApi()
  const identity = useHrOwnIdentity()
  return useMutation({
    onMutate: () => identity.scope.value,
    mutationFn: (body: HrShiftSettingsPatch) => $api('/api/v1/hr/shifts/settings', { method: 'PATCH', body, schema: HrShiftSettingsSchema }),
    onSuccess: async (settings, _body, scope) => {
      if (!identity.ready.value || !scope || scope.companyId !== identity.scope.value.companyId || scope.userId !== identity.scope.value.userId) return
      const key = [...hrShiftKeys.settings, scope]
      // An earlier focus/refetch must not overwrite the authoritative write response.
      await qc.cancelQueries({ queryKey: key, exact: true })
      if (!identity.ready.value || scope.companyId !== identity.scope.value.companyId || scope.userId !== identity.scope.value.userId) return
      qc.setQueryData(key, settings)
      // The complete PATCH response is authoritative. Mark related views stale
      // without making this successful save depend on another network request.
      await qc.invalidateQueries({ queryKey: hrShiftKeys.all, refetchType: 'none' })
    },
  })
}

/** The weekly table of the company's employees; `weekStart` is the first of the seven days. */
export function useHrShiftRoster(weekStart: MaybeRefOrGetter<string>, offset: MaybeRefOrGetter<number> = 0) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrShiftKeys.roster(toValue(weekStart), toValue(offset))),
    // Another page of the same week keeps its rows; another week never shows the old one, whose selectors would write
    // to the newly chosen week.
    placeholderData: (previous, previousQuery) => previousQuery?.queryKey[3] === toValue(weekStart) ? previous : undefined,
    enabled: computed(() => !!toValue(weekStart) && can('hr.shifts.read')),
    queryFn: () => $api('/api/v1/hr/shifts/roster', {
      query: { week_start: toValue(weekStart), limit: HR_SHIFTS_PAGE_SIZE, offset: toValue(offset) },
      schema: HrShiftRosterSchema,
    }),
  })
}

/** The caller's own week. */
export function useMyHrShiftWeek(weekStart: MaybeRefOrGetter<string>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const identity = useHrOwnIdentity()
  const { canPersonal } = useAccess()
  return useQuery({
    queryKey: computed(() => [...hrShiftKeys.myWeek, toValue(weekStart), identity.scope.value]),
    enabled: computed(() => identity.ready.value && !!toValue(weekStart) && toValue(enabled) && canPersonal('hr.employees.read')),
    queryFn: () => $api('/api/v1/hr/shifts/me/week', {
      query: { week_start: toValue(weekStart) },
      schema: HrShiftMyWeekSchema,
    }),
  })
}

/** A manager gives one employee a work schedule for the whole week. */
export function useSetHrShiftWeek() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: (body: HrShiftWeekSet) =>
      $api('/api/v1/hr/shifts/roster/week', { method: 'POST', body, schema: HrShiftAssignmentSchema }),
    onSuccess: () => refreshShifts(qc),
  })
}
