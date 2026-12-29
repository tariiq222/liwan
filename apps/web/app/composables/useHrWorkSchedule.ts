import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import { HrWorkScheduleSchema, type HrWorkSchedule, type HrWorkSchedulePatch, type HrWorkScheduleDefault } from '@liwan/contracts'

export const hrWorkScheduleKey = ['hr', 'work-schedule'] as const
const path = '/api/v1/hr/work-schedule'

export function useHrWorkSchedule(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: hrWorkScheduleKey,
    enabled: computed(() => toValue(enabled) && can('hr.employees.manage')),
    queryFn: () => $api(path, { schema: HrWorkScheduleSchema }),
  })
}
async function storeWorkSchedule(qc: QueryClient, result: HrWorkSchedule) {
  await qc.cancelQueries({ queryKey: hrWorkScheduleKey, exact: true })
  qc.setQueryData(hrWorkScheduleKey, result)
  await Promise.all([
    qc.invalidateQueries({ queryKey: ['hr', 'shifts'] }),
    qc.invalidateQueries({ queryKey: ['hr', 'leave'] }),
  ])
}
export function usePatchHrWorkSchedule() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: HrWorkSchedulePatch) => $api(path, { method: 'PATCH', body, schema: HrWorkScheduleSchema }),
    onSuccess: result => storeWorkSchedule(qc, result),
  })
}
export function useSwitchHrWorkScheduleDefault() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: HrWorkScheduleDefault) => $api(`${path}/default`, { method: 'PUT', body, schema: HrWorkScheduleSchema }),
    onSuccess: result => storeWorkSchedule(qc, result),
  })
}
