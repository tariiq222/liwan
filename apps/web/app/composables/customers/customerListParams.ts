import { CustomerOwnerFilterSchema, type CustomerOwnerFilter } from '@liwan/contracts'
import { listPageNumber, singleQueryValue as single } from '../useRouteListFilters'

export const CUSTOMERS_LIST_PATH = '/customers'
export const CUSTOMER_PAGE_SIZE = 25
/** The query keys of the list itself: the way back to it keeps these and drops the rest. */
export const CUSTOMER_LIST_KEYS = ['q', 'archived', 'owner_id', 'page'] as const
/** The `owner_id` value that asks for the customers nobody is responsible for. */
export const NO_OWNER = 'none' satisfies CustomerOwnerFilter

export interface CustomerListState {
  q: string
  archived: boolean
  /** The responsible employee's user id, `none` for customers without one, or null for every customer. */
  owner: CustomerOwnerFilter | null
  page: number
}

type Query = Record<string, unknown>

function ownerFilter(value: string): CustomerListState['owner'] {
  const filter = CustomerOwnerFilterSchema.safeParse(value === NO_OWNER ? value : Number(value))
  return filter.success ? filter.data : null
}

/** The list state of `/customers` from its URL query: anything unknown (a repeated key, a bad page) falls back to the default. */
export function parseCustomerListQuery(query: Query): CustomerListState {
  return {
    q: single(query.q).trim(),
    archived: single(query.archived) === '1',
    owner: ownerFilter(single(query.owner_id)),
    page: listPageNumber(single(query.page)),
  }
}

/** The API query of the list and of its export: the same filters, the export without paging. */
export function customerApiQuery(state: Pick<CustomerListState, 'q' | 'archived' | 'owner'>): Record<string, string> {
  return {
    ...(state.q ? { q: state.q } : {}),
    ...(state.archived ? { archived: 'true' } : {}),
    ...(state.owner !== null ? { owner_id: String(state.owner) } : {}),
  }
}
