import { PurchaseBillingStatusSchema, PurchaseOrderStateSchema, PurchaseReceiptStatusSchema, type PurchaseBillingStatus, type PurchaseOrderState, type PurchaseReceiptStatus } from '@liwan/contracts'
import { listPageNumber, singleQueryValue as single } from '../useRouteListFilters'

export const PURCHASE_LIST_PATH = '/purchase'
export const PURCHASE_PAGE_SIZE = 25
/** The query keys of the list itself: the way back to it keeps these and drops the rest. */
export const PURCHASE_LIST_KEYS = ['q', 'state', 'receipt', 'billing', 'page'] as const

export interface PurchaseListState {
  q: string
  state: PurchaseOrderState | null
  receipt: PurchaseReceiptStatus | null
  billing: PurchaseBillingStatus | null
  page: number
}

type Query = Record<string, unknown>

/** The list state of `/purchase` from its URL query: anything unknown falls back to no filter. */
export function parsePurchaseListQuery(query: Query): PurchaseListState {
  const state = PurchaseOrderStateSchema.safeParse(single(query.state))
  const receipt = PurchaseReceiptStatusSchema.safeParse(single(query.receipt))
  const billing = PurchaseBillingStatusSchema.safeParse(single(query.billing))
  return {
    q: single(query.q).trim(),
    state: state.success ? state.data : null,
    receipt: receipt.success ? receipt.data : null,
    billing: billing.success ? billing.data : null,
    page: listPageNumber(single(query.page)),
  }
}

/** The API query of one list page: the filters, then `limit` and `offset`. */
export function purchaseApiQuery(state: PurchaseListState): Record<string, string | number> {
  return {
    ...(state.q ? { q: state.q } : {}),
    ...(state.state ? { state: state.state } : {}),
    ...(state.receipt ? { receipt_status: state.receipt } : {}),
    ...(state.billing ? { billing_status: state.billing } : {}),
    limit: PURCHASE_PAGE_SIZE,
    offset: (state.page - 1) * PURCHASE_PAGE_SIZE,
  }
}
