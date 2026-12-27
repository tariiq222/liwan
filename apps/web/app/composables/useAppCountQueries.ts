import { computed, watch, type ComputedRef } from 'vue'
import { CancelledError, hashKey, useQueries, useQueryClient } from '@tanstack/vue-query'
import type { AppCountQuery } from '../modules/types'
import { captureSessionQueryOwner } from '../lib/sessionQueryScope'

type CountOwner = { companyId: number | null; userId: number | null }

/** One observer per whole response; cards and badges share the same session-owned cache. */
export function useAppCountQueries(entries: ComputedRef<readonly AppCountQuery[]>, owner: ComputedRef<CountOwner>, ready: ComputedRef<boolean>, options: { poll?: boolean } = {}) {
  const { $api } = useApi()
  const client = useQueryClient()
  const captureOwner = captureSessionQueryOwner()
  let generation = 0
  watch(() => `${owner.value.companyId}:${owner.value.userId}`, () => { generation++ }, { flush: 'sync' })
  const queryKey = (entry: AppCountQuery) => [...entry.queryKey, owner.value]
  const queries = computed(() => [...new Map(entries.value.map(entry => [hashKey(entry.queryKey), entry])).values()].map(entry => {
    const asked = owner.value
    return {
      queryKey: [...entry.queryKey, asked],
      queryFn: async ({ signal }: { signal: AbortSignal }) => {
        const active = captureOwner()
        const askedGeneration = generation
        const current = () => active() && !signal.aborted && ready.value && askedGeneration === generation && asked.companyId === owner.value.companyId && asked.userId === owner.value.userId
        if (!current()) throw new CancelledError({ revert: true })
        const response = await entry.load((url, options) => $api(url, { ...options, signal }))
        if (!current()) throw new CancelledError({ revert: true })
        return response
      },
      enabled: ready.value,
      retry: options.poll ? undefined : false,
      staleTime: 30_000,
      refetchInterval: options.poll ? 30_000 : false as const,
      refetchIntervalInBackground: false,
    }
  }))
  const results = useQueries({ queries })
  return (entry: AppCountQuery): number | null => {
    // Observer updates are queued: read by the current owner key to hide a retired owner's data immediately.
    void results.value
    const response = ready.value ? client.getQueryData(queryKey(entry)) : undefined
    return response === undefined ? null : entry.select(response)
  }
}
