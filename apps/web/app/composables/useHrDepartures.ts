import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import { ApiError } from './useApi'
import { HrEmployeeDepartureSchema, HrDepartureReasonListSchema, type HrDepartureCreate, type HrDeparturePatch } from '@liwan/contracts'

export const hrEmployeeDepartureKeys = {
  all: ['hr', 'employee-departures'] as const,
  employee: (id: number) => ['hr', 'employee-departures', id] as const,
  reasons: ['hr', 'departure-reasons'] as const,
}
const path = (id: number) => `/api/v1/hr/employees/${id}/departure`

/** A peer-company employee may be readable in the directory while departure fields are unavailable. */
export async function fetchHrEmployeeDeparture($api: ReturnType<typeof useApi>['$api'], employeeId: number) {
  try {
    return await $api(path(employeeId), { schema: HrEmployeeDepartureSchema })
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null
    throw error
  }
}

export function useHrEmployeeDeparture(employeeId: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrEmployeeDepartureKeys.employee(toValue(employeeId) ?? 0)),
    enabled: computed(() => Number.isSafeInteger(toValue(employeeId)) && (toValue(employeeId) ?? 0) > 0 && (can('hr.employees.manage') || can('hr.offboarding.read') || can('hr.payroll.read'))),
    queryFn: () => fetchHrEmployeeDeparture($api, toValue(employeeId) as number),
  })
}

export function useHrDepartureReasons() {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: hrEmployeeDepartureKeys.reasons,
    enabled: computed(() => can('hr.employees.manage')),
    queryFn: () => $api('/api/v1/hr/departure-reasons', { schema: HrDepartureReasonListSchema }),
  })
}

async function refreshDeparture(qc: QueryClient) {
  await Promise.all([
    qc.invalidateQueries({ queryKey: hrEmployeeDepartureKeys.all }),
    qc.invalidateQueries({ queryKey: ['hr', 'employees'] }),
    qc.invalidateQueries({ queryKey: ['hr', 'employee'] }),
    qc.invalidateQueries({ queryKey: ['hr', 'offboarding'] }),
    qc.invalidateQueries({ queryKey: ['hr', 'payroll'] }),
  ])
}
export function useRegisterHrDeparture() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ employeeId, body }: { employeeId: number; body: HrDepartureCreate }) => $api(path(employeeId), { method: 'POST', body, schema: HrEmployeeDepartureSchema }),
    onSuccess: () => refreshDeparture(qc),
  })
}
export function usePatchHrDeparture() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ employeeId, patch }: { employeeId: number; patch: HrDeparturePatch }) => $api(path(employeeId), { method: 'PATCH', body: patch, schema: HrEmployeeDepartureSchema }),
    onSuccess: () => refreshDeparture(qc),
  })
}
