import { useAsyncData, useRequestFetch } from 'nuxt/app'
import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import type { ZodType } from 'zod'
import { platformDemoActionSchema, platformDemoDropInputSchema, platformDemoExtendInputSchema, type PlatformDemoDropInput, type PlatformDemoExtendInput } from '@liwan/commercial-contracts/platform'
import { platformDeletionWithdrawResultSchema } from '../../shared/platformCenter'
import { platformCenterUrl, type PlatformCenterQuery } from '../utils/platformCenter'

/**
 * Reads one centre route and parses the answer with `schema` (the contract's read schema). `path` is the route below
 * `/api/platform-center` (`/workspaces`, `/workspaces/<id>/state`); `query` holds the route's filters. Returns the
 * `useAsyncData` result: `data`, `error`, `status`, `refresh`. It refetches when the path or the query changes. On the
 * server it forwards the visitor's own session through `useRequestFetch`.
 */
export function usePlatformCenterApi<T>(path: MaybeRefOrGetter<string>, schema: ZodType<T>, options: { query?: MaybeRefOrGetter<PlatformCenterQuery | undefined>; lazy?: boolean } = {}) {
  const requestFetch = useRequestFetch()
  const url = computed(() => platformCenterUrl(toValue(path), toValue(options.query)))
  return useAsyncData(() => `platform-center:${url.value}`, async () => schema.parse(await requestFetch(url.value)), { watch: [url], lazy: options.lazy })
}

/**
 * Withdraws a customer's workspace-deletion request on their behalf; the body is the reason and nothing else. `customerId` is the
 * owning customer's id (a workspace record's `customer_id`), not the workspace id: the control plane reads the path's id as a customer.
 */
export function usePlatformCenterWithdraw() {
  const post = useRequestFetch() as unknown as (url: string, options: { method: 'POST'; body: { reason: string } }) => Promise<unknown>
  return async (customerId: string, reason: string) =>
    platformDeletionWithdrawResultSchema.parse(await post(platformCenterUrl(`/workspaces/${encodeURIComponent(customerId)}/deletion/withdraw`), { method: 'POST', body: { reason } }))
}

/** Extends or drops one demo. The input is parsed with the action's contract before it is sent, and so is the answer. */
export function usePlatformCenterDemoAction() {
  const post = useRequestFetch() as unknown as (url: string, options: { method: 'POST'; body: unknown }) => Promise<unknown>
  return async (slug: string, action: 'extend' | 'drop', input: PlatformDemoExtendInput | PlatformDemoDropInput) => {
    const body = (action === 'extend' ? platformDemoExtendInputSchema : platformDemoDropInputSchema).parse(input)
    return platformDemoActionSchema.parse(await post(platformCenterUrl(`/demos/${encodeURIComponent(slug)}/${action}`), { method: 'POST', body }))
  }
}
