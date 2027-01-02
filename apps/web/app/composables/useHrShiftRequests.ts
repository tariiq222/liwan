import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import {
  HrShiftRequestListSchema,
  HrShiftRequestSchema,
  type HrShiftRequest,
  type HrShiftRequestApply,
  type HrShiftRequestReject,
} from '@liwan/contracts'
import { hrShiftKeys } from './useHrShifts'

export type { HrShiftRequest }

export interface HrShiftRequestListParams {
  /** Absent lists every state. */
  state?: HrShiftRequest['state']
  /** Only the requests the caller raised. */
  mine?: boolean
  limit: number
  offset: number
}

// Under the shifts root, so every shift write also refreshes the requests.
export const hrShiftRequestKeys = {
  list: (params: HrShiftRequestListParams) => [...hrShiftKeys.all, 'requests', params] as const,
  detail: (id: number) => [...hrShiftKeys.all, 'request', id] as const,
}

export function useHrShiftRequests(params: MaybeRefOrGetter<HrShiftRequestListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrShiftRequestKeys.list(toValue(params))),
    placeholderData: keepPreviousData,
    enabled: computed(() => can('hr.shifts.read') && toValue(enabled)),
    queryFn: () => $api('/api/v1/hr/shifts/requests', { query: { ...toValue(params) }, schema: HrShiftRequestListSchema }),
  })
}

export function useHrShiftRequest(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  const { can } = useAccess()
  return useQuery({
    queryKey: computed(() => hrShiftRequestKeys.detail(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id) && can('hr.shifts.read')),
    queryFn: () => $api(`/api/v1/hr/shifts/requests/${toValue(id)}`, { schema: HrShiftRequestSchema }),
  })
}

/** A decision or withdrawal stays pending until the server confirms it; its response replaces the cached request. */
async function storeDecision(qc: QueryClient, request: HrShiftRequest) {
  qc.setQueryData(hrShiftRequestKeys.detail(request.id), request)
  await qc.invalidateQueries({ queryKey: hrShiftKeys.all })
}

export function useApplyHrShiftRequest() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, ...body }: HrShiftRequestApply & { id: number }) =>
      $api(`/api/v1/hr/shifts/requests/${id}/apply`, { method: 'POST', body, schema: HrShiftRequestSchema }),
    onSuccess: request => storeDecision(qc, request),
  })
}

export function useRejectHrShiftRequest() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, ...body }: HrShiftRequestReject & { id: number }) =>
      $api(`/api/v1/hr/shifts/requests/${id}/reject`, { method: 'POST', body, schema: HrShiftRequestSchema }),
    onSuccess: request => storeDecision(qc, request),
  })
}

export function useWithdrawHrShiftRequest() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/hr/shifts/requests/${id}/withdraw`, { method: 'POST', body: {}, schema: HrShiftRequestSchema }),
    onSuccess: request => storeDecision(qc, request),
  })
}
