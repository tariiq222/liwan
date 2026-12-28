import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import type { ZodType } from 'zod'
import {
  SubscriptionCreateSchema,
  SubscriptionCycleChangeSchema,
  SubscriptionFoundingEndSchema,
  SubscriptionEditSchema,
  SubscriptionListSchema,
  SubscriptionLogListSchema,
  SubscriptionReasonBodySchema,
  SubscriptionSchema,
  SubscriptionSetLinesSchema,
  SubscriptionSettleBodySchema,
  type Subscription,
  type SubscriptionCreate,
  type SubscriptionCycleChange,
  type SubscriptionFoundingEnd,
  type SubscriptionEdit,
  type SubscriptionSetLines,
  type SubscriptionReasonBody,
  type SubscriptionSettleBody,
} from '@liwan/contracts'
import { subscriptionsKeys } from './subscriptionsKeys'
import { subscriptionsApiQuery, type SubscriptionsListState } from './subscriptionsListParams'
import type { SubscriptionAction, SubscriptionReasonAction, SubscriptionSettleAction } from './subscriptionsActions'

export const SUBSCRIPTION_LOG_PAGE_SIZE = 20

export function useSubscriptionsList(state: MaybeRefOrGetter<SubscriptionsListState>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => subscriptionsKeys.list(toValue(state))),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/subscriptions', { query: subscriptionsApiQuery(toValue(state)), schema: SubscriptionListSchema }),
  })
}

export function useSubscription(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => subscriptionsKeys.detail(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`/api/v1/subscriptions/${toValue(id)}`, { schema: SubscriptionSchema }),
  })
}

/** One page of a subscription's activity log, newest first. */
export function useSubscriptionLog(id: MaybeRefOrGetter<number>, page: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const query = () => ({ limit: SUBSCRIPTION_LOG_PAGE_SIZE, offset: (toValue(page) - 1) * SUBSCRIPTION_LOG_PAGE_SIZE })
  return useQuery({
    queryKey: computed(() => subscriptionsKeys.log(toValue(id), query())),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`/api/v1/subscriptions/${toValue(id)}/log`, { query: query(), schema: SubscriptionLogListSchema }),
  })
}

/**
 * Every write answers the subscription as saved: it replaces the record's cache entry, and the lists and the log refetch.
 * The mutation stays pending until the server answers, so a button cannot be pressed twice. A refused write on an existing
 * subscription refetches it, so its actions show what the server now allows.
 */
function useSubscriptionWrite<Args extends { id?: number }>(send: (api: ReturnType<typeof useApi>['$api'], args: Args) => Promise<Subscription>) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (args: Args) => send($api, args),
    onSuccess: async (saved) => {
      qc.setQueryData(subscriptionsKeys.detail(saved.id), saved)
      await qc.invalidateQueries({ queryKey: subscriptionsKeys.logs(saved.id) })
      await qc.invalidateQueries({ queryKey: subscriptionsKeys.all, predicate: query => query.queryKey[1] === 'list' })
    },
    onError: async (_failure, args) => {
      if (args.id) await qc.invalidateQueries({ queryKey: subscriptionsKeys.detail(args.id) })
    },
  })
}

/** The body of a new subscription is checked against the contract before it leaves. */
export const useCreateSubscription = () => useSubscriptionWrite<{ id?: undefined; body: SubscriptionCreate }>(
  (api, { body }) => api('/api/v1/subscriptions', { method: 'POST', body: SubscriptionCreateSchema.parse(body), schema: SubscriptionSchema }),
)

/** A reviewed edit of the founding contact and workspace address. */
export const useEditSubscription = () => useSubscriptionWrite<{ id: number; body: SubscriptionEdit }>(
  (api, { id, body }) => api(`/api/v1/subscriptions/${id}`, { method: 'PATCH', body: SubscriptionEditSchema.parse(body), schema: SubscriptionSchema }),
)

/** The server route of each move: its method, its path under the subscription and the contract its body is checked against. */
const ACTION_ROUTES: Record<SubscriptionAction, { method: 'POST' | 'PUT'; path: string; body: ZodType }> = {
  foundingEnd: { method: 'POST', path: 'founding-end', body: SubscriptionFoundingEndSchema },
  stopRenewal: { method: 'POST', path: 'renewal/stop', body: SubscriptionReasonBodySchema },
  resumeRenewal: { method: 'POST', path: 'renewal/resume', body: SubscriptionReasonBodySchema },
  cycle: { method: 'POST', path: 'cycle', body: SubscriptionCycleChangeSchema },
  lines: { method: 'PUT', path: 'lines', body: SubscriptionSetLinesSchema },
  activate: { method: 'POST', path: 'activate', body: SubscriptionSettleBodySchema },
  cover: { method: 'POST', path: 'cover', body: SubscriptionSettleBodySchema },
  end: { method: 'POST', path: 'end', body: SubscriptionReasonBodySchema },
}

export type SubscriptionActionRequest =
  | { id: number; action: 'foundingEnd'; body: SubscriptionFoundingEnd }
  | { id: number; action: 'cycle'; body: SubscriptionCycleChange }
  | { id: number; action: 'lines'; body: SubscriptionSetLines }
  | { id: number; action: SubscriptionSettleAction; body: SubscriptionSettleBody }
  | { id: number; action: Exclude<SubscriptionReasonAction, SubscriptionSettleAction>; body: SubscriptionReasonBody }

/** One of the seller's moves on a subscription, with the reason it needs, answering the subscription as saved. */
export const useSubscriptionAction = () => useSubscriptionWrite<SubscriptionActionRequest>((api, { id, action, body }) => {
  const route = ACTION_ROUTES[action]
  return api(`/api/v1/subscriptions/${id}/${route.path}`, { method: route.method, body: route.body.parse(body), schema: SubscriptionSchema })
})
