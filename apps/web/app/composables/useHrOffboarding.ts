import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useQuery } from '@tanstack/vue-query'
import {
  HrDepartureListSchema,
  HrDepartureSchema,
  type HrDeparture,
  type HrDepartureList,
} from '@liwan/contracts'
import {
  hrLifecycleKeys,
  useHrActivityPlan,
  useHrActivityPlans,
  useCancelHrPlanRun,
  useCompleteHrPlanStep,
  useLaunchHrPlanRun,
  usePatchHrActivityPlan,
  useHrPlanRun,
  type HrPlanListParams,
} from './useHrOnboarding'

export type { HrDeparture, HrDepartureList } from '@liwan/contracts'

/** GET /departures query: the register of the current company, with its clearance filter. */
export interface HrDepartureListParams {
  q?: string
  cleared?: 'true' | 'false'
  limit: number
  offset: number
}

export const hrDepartureKeys = {
  all: hrLifecycleKeys.area('offboarding'),
  departures: (params: HrDepartureListParams) => ['hr', 'offboarding', 'departures', params] as const,
  departure: (employeeId: number) => ['hr', 'offboarding', 'departure', employeeId] as const,
}

export function hrDepartureListQuery(params: HrDepartureListParams) {
  return {
    q: params.q?.trim() || undefined,
    cleared: params.cleared,
    limit: params.limit,
    offset: params.offset,
  }
}

export function useHrOffboardingPlans(params: MaybeRefOrGetter<HrPlanListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  return useHrActivityPlans('offboarding', params, enabled)
}

export function useHrOffboardingPlan(id: MaybeRefOrGetter<number | null>) {
  return useHrActivityPlan('offboarding', id)
}

export function useHrOffboardingRun(id: MaybeRefOrGetter<number | null>) {
  return useHrPlanRun('offboarding', id)
}

export function usePatchHrOffboardingPlan() {
  return usePatchHrActivityPlan('offboarding')
}

export function useLaunchHrOffboardingRun() {
  return useLaunchHrPlanRun('offboarding')
}

export function useCompleteHrOffboardingStep() {
  return useCompleteHrPlanStep('offboarding')
}

export function useCancelHrOffboardingRun() {
  return useCancelHrPlanRun('offboarding')
}

export function useHrDepartures(params: MaybeRefOrGetter<HrDepartureListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrDepartureKeys.departures(toValue(params))),
    placeholderData: keepPreviousData,
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api('/api/v1/hr/offboarding/departures', {
      query: hrDepartureListQuery(toValue(params)),
      schema: HrDepartureListSchema,
    }),
  })
}

export function useHrDeparture(employeeId: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrDepartureKeys.departure(toValue(employeeId) ?? 0)),
    enabled: computed(() => Number.isSafeInteger(toValue(employeeId)) && (toValue(employeeId) ?? 0) > 0),
    queryFn: () => $api(`/api/v1/hr/offboarding/departures/${toValue(employeeId)}`, { schema: HrDepartureSchema }),
  })
}
