import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { SubscriptionContractSchema, type SubscriptionContract } from '@liwan/contracts'
import { ApiError } from '../useApi'

type Api = ReturnType<typeof useApi>['$api']

export const subscriptionContractKey = (id: number) => ['subscriptions', 'record', id, 'contract'] as const
export const subscriptionContractPdfPath = (id: number) => `/api/v1/subscriptions/${id}/contract/pdf`

/** A 403 or 404 means this subscription has no contract to show the caller (manual subscription or closed bridge), not an error. */
export function isContractHiddenError(error: unknown): boolean {
  const status = error instanceof ApiError ? error.status : (error as { status?: unknown } | null)?.status
  return status === 403 || status === 404
}

/** Whether the caller holds both applications' read rights and both features are on (`can` enforces both). */
export function useSubscriptionContractAccess() {
  const { can } = useAccess()
  return computed(() => can('sales.read') && can('subscriptions.read'))
}

/** Fetches the signed quotation behind a subscription; a 403 or 404 resolves to null so the card hides quietly. */
export async function fetchSubscriptionContract($api: Api, id: number, signal?: AbortSignal): Promise<SubscriptionContract | null> {
  try {
    return await $api(`/api/v1/subscriptions/${id}/contract`, { signal, schema: SubscriptionContractSchema })
  } catch (error) {
    if (isContractHiddenError(error)) return null
    throw error
  }
}

export function useSubscriptionContract(id: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const allowed = useSubscriptionContractAccess()
  const active = computed(() => {
    const subscriptionId = toValue(id)
    return typeof subscriptionId === 'number' && Number.isSafeInteger(subscriptionId) && subscriptionId > 0
      && allowed.value
      && toValue(enabled)
  })
  return useQuery({
    queryKey: computed(() => subscriptionContractKey(toValue(id) ?? 0)),
    enabled: active,
    retry: false,
    queryFn: ({ signal }) => fetchSubscriptionContract($api, toValue(id) as number, signal),
  })
}
