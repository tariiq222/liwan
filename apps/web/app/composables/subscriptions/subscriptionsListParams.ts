import { SubscriptionStatusSchema, type SubscriptionStatus } from '@liwan/contracts'
import { listPageNumber, singleQueryValue as single } from '../useRouteListFilters'

export const SUBSCRIPTIONS_LIST_PATH = '/subscriptions'
export const SUBSCRIPTIONS_PAGE_SIZE = 25
/** The query keys of the list itself: the way back to it keeps these and drops the rest. */
export const SUBSCRIPTIONS_LIST_KEYS = ['q', 'status', 'page'] as const

/** The status filter of the list: every subscription, or the ones in one status. */
export const SUBSCRIPTIONS_STATUS_FILTERS = ['all', ...SubscriptionStatusSchema.options] as const
export type SubscriptionsStatusFilter = typeof SUBSCRIPTIONS_STATUS_FILTERS[number]

export interface SubscriptionsListState {
  q: string
  status: SubscriptionStatus | null
  page: number
}

type Query = Record<string, unknown>

/** The list state of `/subscriptions` from its URL query: anything unknown falls back to the default. */
export function parseSubscriptionsListQuery(query: Query): SubscriptionsListState {
  const status = SubscriptionStatusSchema.safeParse(single(query.status))
  return {
    q: single(query.q).trim(),
    status: status.success ? status.data : null,
    page: listPageNumber(single(query.page)),
  }
}

/** The API query of one list page: the filters, then `limit` and `offset`. */
export function subscriptionsApiQuery(state: SubscriptionsListState): Record<string, string | number> {
  return {
    ...(state.q ? { q: state.q } : {}),
    ...(state.status ? { status: state.status } : {}),
    limit: SUBSCRIPTIONS_PAGE_SIZE,
    offset: (state.page - 1) * SUBSCRIPTIONS_PAGE_SIZE,
  }
}
