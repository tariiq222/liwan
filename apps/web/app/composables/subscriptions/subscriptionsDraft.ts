import {
  AdminLoginSchema,
  SUBSCRIPTION_LIMITS,
  WorkspaceSlugSchema,
  type Subscription,
  type SubscriptionCreate,
  type SubscriptionCycle,
  type SubscriptionLineWrite,
} from '@liwan/contracts'
import { parseDecimal, type LineEditorLine, type LineEditorProduct } from '../../components/shared/form/lineEditor'

/** The longest reason the server keeps (`REASON_MAX` of the addon); a longer one is refused as `reason`. */
export const SUBSCRIPTION_REASON_MAX = 500
/** The longest administrator name the server keeps. */
export const SUBSCRIPTION_ADMIN_NAME_MAX = 200

/**
 * One line of a subscription as the editors hold it. Numbers stay strings until they are validated; `priceUnit` blank means
 * "the product's own price", which the server then reads, and `listPrice` is only what a picked product costs, to show as the hint.
 * `discount` is the shared line editor's own field and stays unused here.
 */
export interface SubscriptionLineDraft extends LineEditorLine {
  freeUntil: string | null
  listPrice: number | null
  currency: string | null
}

export interface SubscriptionDraft {
  customerId: number | null
  customerName: string
  lines: SubscriptionLineDraft[]
  adminName: string
  adminLogin: string
  /** Blank while the seller has not chosen: the address is generated. */
  workspaceSlug: string
  /** Null while the seller has not chosen: the tenant's default cycle applies. */
  cycle: SubscriptionCycle | null
  /** Null while the seller has not chosen: the tenant's default founding days apply. */
  foundingEndsOn: string | null
  /** The salesperson (a user id); null is the caller. */
  sellerId: number | null
}

export type SubscriptionLineProblem = 'product' | 'quantity' | 'price' | 'duplicate'
export type SubscriptionLineErrors = Array<Partial<Record<SubscriptionLineProblem, true>>>
export interface SubscriptionDraftErrors {
  customer: boolean
  noLines: boolean
  adminName: boolean
  adminLogin: boolean
  workspaceSlug: boolean
  lines: SubscriptionLineErrors
}

let nextKey = 1

export function newSubscriptionLine(): SubscriptionLineDraft {
  return { key: nextKey++, name: '', quantity: '1', discount: '0', priceUnit: '', productId: null, productName: '', freeUntil: null, listPrice: null, currency: null }
}

export function emptySubscriptionDraft(): SubscriptionDraft {
  return { customerId: null, customerName: '', lines: [newSubscriptionLine()], adminName: '', adminLogin: '', workspaceSlug: '', cycle: null, foundingEndsOn: null, sellerId: null }
}

/** The editor lines of a saved subscription: its agreed price stays explicit, so saving the lines never re-prices them. */
export function subscriptionLinesDraft(subscription: Pick<Subscription, 'lines' | 'currency'>): SubscriptionLineDraft[] {
  return subscription.lines.map(line => ({
    ...newSubscriptionLine(),
    quantity: String(line.quantity),
    priceUnit: String(line.unit_price),
    productId: line.product_id,
    productName: line.product_name,
    freeUntil: line.free_until,
    listPrice: line.unit_price,
    currency: subscription.currency,
  }))
}

/** A line with the product just picked (or none): the price goes blank, so the server prices it from the product. */
export function withPickedSubscriptionProduct(line: SubscriptionLineDraft, product: LineEditorProduct | null): SubscriptionLineDraft {
  return { ...line, productId: product?.id ?? null, productName: product?.name ?? '', priceUnit: '', listPrice: product?.unit_price ?? null, currency: product?.currency.name ?? null }
}

const validQuantity = (value: string) => {
  const quantity = parseDecimal(value)
  return Number.isInteger(quantity) && quantity >= 1 && quantity <= SUBSCRIPTION_LIMITS.quantity
}
const blank = (value: string | undefined) => !(value ?? '').trim()
const validPrice = (value: string | undefined) => {
  if (blank(value)) return true
  const price = parseDecimal(value ?? '')
  return Number.isFinite(price) && price >= 0 && price <= SUBSCRIPTION_LIMITS.price
}

/** What is wrong with each line: a product, a whole quantity, a price in range, and a product only once in a subscription. */
export function subscriptionLineErrors(lines: readonly SubscriptionLineDraft[]): SubscriptionLineErrors {
  const seen = new Set<number>()
  return lines.map((line) => {
    const problems: Partial<Record<SubscriptionLineProblem, true>> = {}
    if (line.productId === null) problems.product = true
    else if (seen.has(line.productId)) problems.duplicate = true
    else seen.add(line.productId)
    if (!validQuantity(line.quantity)) problems.quantity = true
    if (!validPrice(line.priceUnit)) problems.price = true
    return problems
  })
}

export const hasLineErrors = (errors: SubscriptionLineErrors) => errors.some(problems => Object.keys(problems).length > 0)

export function validateSubscriptionDraft(draft: SubscriptionDraft): SubscriptionDraftErrors {
  return {
    customer: draft.customerId === null,
    noLines: draft.lines.length === 0,
    adminName: blank(draft.adminName) || draft.adminName.trim().length > SUBSCRIPTION_ADMIN_NAME_MAX,
    adminLogin: !AdminLoginSchema.safeParse(draft.adminLogin).success,
    workspaceSlug: !blank(draft.workspaceSlug) && !WorkspaceSlugSchema.safeParse(draft.workspaceSlug).success,
    lines: subscriptionLineErrors(draft.lines),
  }
}

export function hasSubscriptionDraftErrors(errors: SubscriptionDraftErrors): boolean {
  return errors.customer || errors.noLines || errors.adminName || errors.adminLogin || errors.workspaceSlug || hasLineErrors(errors.lines)
}

/** The lines of a write: a blank price is left out (the server prices the line), a blank trial end too. */
export function subscriptionLinesBody(lines: readonly SubscriptionLineDraft[]): SubscriptionLineWrite[] {
  return lines.map(line => ({
    product_id: line.productId!,
    quantity: Number(line.quantity),
    ...(blank(line.priceUnit) ? {} : { unit_price: Number(line.priceUnit) }),
    ...(line.freeUntil ? { free_until: line.freeUntil } : {}),
  }))
}

/** The create body of a valid draft; what the seller left to the tenant's defaults is left out. */
export function subscriptionCreateBody(draft: SubscriptionDraft): SubscriptionCreate {
  return {
    customer_id: draft.customerId!,
    lines: subscriptionLinesBody(draft.lines),
    admin_name: draft.adminName.trim(),
    admin_login: draft.adminLogin.trim(),
    ...(blank(draft.workspaceSlug) ? {} : { workspace_slug: WorkspaceSlugSchema.parse(draft.workspaceSlug) }),
    ...(draft.cycle ? { cycle: draft.cycle } : {}),
    ...(draft.foundingEndsOn ? { founding_ends_on: draft.foundingEndsOn } : {}),
    ...(draft.sellerId !== null ? { user_id: draft.sellerId } : {}),
  }
}

/** What the form saves: it is dirty when this changes. */
export function subscriptionDraftSnapshot(draft: SubscriptionDraft): string {
  return JSON.stringify({ ...draft, lines: draft.lines.map(({ key: _key, ...line }) => line) })
}

/** The new price of each line of a cycle change, as typed: every product of the subscription needs one. */
export interface CyclePriceDraft { productId: number; productName: string; price: string }

export function cyclePricesDraft(subscription: Pick<Subscription, 'lines'>): CyclePriceDraft[] {
  return subscription.lines.map(line => ({ productId: line.product_id, productName: line.product_name, price: String(line.unit_price) }))
}

/** The prices that are not a number in range, by index; an empty list means the change can be sent. */
export function cyclePriceErrors(prices: readonly CyclePriceDraft[]): number[] {
  return prices.flatMap((entry, index) => !blank(entry.price) && validPrice(entry.price) ? [] : [index])
}

export const cyclePricesBody = (prices: readonly CyclePriceDraft[]) => prices.map(entry => ({ product_id: entry.productId, unit_price: Number(entry.price) }))

/** The original reviewed editable state, never reconstructed from a subsequent preflight read. */
export function subscriptionLinesReview(subscription: Pick<Subscription, 'revision' | 'lines'>) {
  return {
    expected_revision: subscription.revision,
    expected_lines: subscription.lines.map(line => ({
      id: line.id, product_id: line.product_id, quantity: line.quantity, unit_price: line.unit_price,
      free_until: line.free_until, options: line.options ? [...line.options] : null,
    })),
  }
}
