import { daysBetween, MAX_USERS, riyadhDate, vat, type EmailCheckResult, type Money, type Order, type Quote, type SignupApp, type SignupIncludedApp, type SignupOffer, type SignupOptionalApp, type SignupSetupDraft, type SignupStatus, type SubscriptionDisplayState, type SubscriptionState, type SubscriptionView, type TrialEndPreview, type UsageMetric, type UsageSnapshot } from '@liwan/commercial-contracts'
export type { EmailCheckResult, SignupApp, SignupIncludedApp, SignupOffer, SignupOptionalApp, SignupSetupDraft, SignupStatus }

export type SignupBillingCadence = 'month' | 'year'

/** True when the signup offer quotes annual prices for both the base plan and every optional application. */
export function hasAnnualSignupPricing(offer: SignupOffer): boolean {
  return offer.base_annual_minor !== undefined && offer.apps.every(app => app.annual_minor !== undefined)
}

/** Post-trial totals (monthly or annual when available) and app-selection requirement for a dynamic signup offer. */
export function signupOfferTotals(
  offer: SignupOffer,
  selectedApps: readonly SignupApp[],
  cadence: SignupBillingCadence = 'month',
) {
  const useAnnual = cadence === 'year' && hasAnnualSignupPricing(offer)
  const selected = new Set(selectedApps)
  const baseMinor = useAnnual ? (offer.base_annual_minor ?? offer.base_monthly_minor) : offer.base_monthly_minor
  const appsMinor = offer.apps.reduce((sum, app) => {
    if (!selected.has(app.id)) return sum
    return sum + (useAnnual ? (app.annual_minor ?? app.monthly_minor) : app.monthly_minor)
  }, 0)
  const subtotalMinor = baseMinor + appsMinor
  const taxMinor = offer.tax.kind === 'vat_exclusive' ? vat(subtotalMinor, offer.tax.rate_bps) : 0
  const totalMinor = subtotalMinor + taxMinor
  const requiresAppSelection = offer.apps.length > 0 && offer.included_apps.length === 0 && offer.base_monthly_minor === 0
  return { subtotalMinor, taxMinor, totalMinor, requiresAppSelection }
}

import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { safeSameAppPath } from '@liwan/ui/app/utils/safeReturnTo'
import { canReachPath, type AccessIdentity } from './accessPolicy'
import { statusBadgeEntry, type StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'

export type { SubscriptionDisplayState }
export const DISPLAY_STATE_KEYS: Record<SubscriptionDisplayState, string> = {
  awaiting_payment: 'subscription.state.awaitingPayment', activating: 'subscription.state.activating',
  active: 'subscription.state.active', failed: 'subscription.state.failed', inactive: 'subscription.state.inactive',
}
const DISPLAY_STATE_TONES: Record<SubscriptionDisplayState, StatusBadgeEntry['tone']> = {
  awaiting_payment: 'warning', activating: 'info', active: 'success', failed: 'destructive', inactive: 'neutral',
}

/** A workspace on the free base after an unpaid trial: nothing is billed and nothing renews, so it never reads as a paying one. */
export const FREE_BASE_BADGE: StatusBadgeEntry = { tone: 'neutral', labelKey: 'subscription.state.freeBase' }

/** The label key of the pay page's «why» row: the first payment of a trial checkout is the customer's first subscription payment. */
export function payKindKey(kind: string, state: SubscriptionState | null | undefined): string {
  return kind === 'renewal' && state === 'trialing' ? 'subscription.pay.kinds.first_payment' : `subscription.pay.kinds.${kind}`
}

/** A trial checkout is payable only on the Riyadh day it was opened: the order's `created_at` is that moment. The server stays the authority. */
export function isStaleTrialCheckout(state: SubscriptionState | null | undefined, openedAt: string | null | undefined, now: Date = new Date()): boolean {
  return state === 'trialing' && Boolean(openedAt) && riyadhDate(openedAt!) !== riyadhDate(now)
}

export function subscriptionStateBadge(state: SubscriptionDisplayState): StatusBadgeEntry {
  return statusBadgeEntry(
    Object.fromEntries((Object.keys(DISPLAY_STATE_TONES) as SubscriptionDisplayState[]).map(key => [key, { tone: DISPLAY_STATE_TONES[key], labelKey: DISPLAY_STATE_KEYS[key] }])) as Record<SubscriptionDisplayState, StatusBadgeEntry>,
    state,
  )
}

export function formatSubscriptionMoney(money: Money, locale = 'ar'): string {
  const intl = locale.startsWith('ar') ? 'ar-SA-u-nu-latn' : 'en-US'
  return new Intl.NumberFormat(intl, { style: 'currency', currency: money.currency, minimumFractionDigits: money.exponent, maximumFractionDigits: money.exponent }).format(money.minor / 10 ** money.exponent)
}

/** A usage figure for display. `value: null` means unknown: never rendered as 0. */
export function usageFigure(metric: UsageMetric, freshness: UsageSnapshot['freshness']): { value: number | null; limit: number | null; known: boolean; stale: boolean } {
  const known = freshness !== 'unavailable' && metric.used !== null
  return { value: known ? metric.used : null, limit: metric.limit, known, stale: known && freshness === 'stale' }
}

/** The calendar day before an ISO date (`YYYY-MM-DD`): the last day a cancelled subscription's paid applications stay available. */
export function dayBefore(iso: string): string {
  return new Date(Date.parse(`${iso}T00:00:00Z`) - 86_400_000).toISOString().slice(0, 10)
}

/** The refusal code `createError({statusCode,data})` produces on the client: the body is nested one level. */
export function refusalCode(cause: unknown): string | null {
  const e = cause as { data?: { code?: string; data?: { code?: string } } } | null
  const code = e?.data?.data?.code ?? e?.data?.code
  return typeof code === 'string' ? code : null
}

/** Refusal codes that need a specific explanation; everything else falls back to the generic message. */
export function refusalKey(code: unknown): string | null {
  // Release 1: the server refuses a quote above MAX_USERS; the customer is told the cap and who to contact.
  if (code === 'users_limit_exceeded') return 'subscription.change.usersCapNote'
  if (code === 'storage_step_invalid') return 'subscription.change.storageStepInvalid'
  if (code === 'usage_unavailable') return 'subscription.change.usageUnavailable'
  if (code === 'root_company_required') return 'subscription.change.rootCompanyRequired'
  if (code === 'downgrade_below_usage') return 'subscription.change.downgradeBelowUsage'
  if (code === 'value_date_in_future' || code === 'value_date_before_invoice' || code === 'invalid_value_date' || code === 'invalid_sender_reference' || code === 'invoice_not_payable')
    return `subscription.bankTransfer.claim.${code}`
  // A receipt the sales team recorded waits for finance: nothing else can be done with the invoice meanwhile.
  if (code === 'transfer_review_pending') return 'subscription.bankTransfer.review.pending'
  if (code === 'trial_ending' || code === 'lock_pending') return `subscription.trialEnd.details.${code}`
  if (code === 'subscription_cancelling' || code === 'nothing_to_cancel' || code === 'subscription_past_due' || code === 'subscription_suspended' || code === 'subscription_change_pending'
    || code === 'cancel_trial_unsupported' || code === 'cancel_already_effective') return `subscription.cancel.refusals.${code}`
  return code === 'tenant_upgrade_required' || code === 'tenant_binding_unavailable' || code === 'trial_order_unavailable'
    ? `subscription.trial.${code === 'tenant_upgrade_required' ? 'upgradeRequired' : 'notConfigured'}`
    : null
}

/**
 * The trial-end preview exists while a trial runs, after it settles, and during an unresolved trial lock (trial_ends_at is
 * already cleared then). A refund lock on a subscription that never had a trial has no trial to preview.
 */
export function hasTrialPreview(sub: SubscriptionView | null) {
  const trialLock = sub?.pending_free_base_lock === 'trial_end' || sub?.pending_free_base_lock === 'first_invoice_unpaid'
  return Boolean(sub?.applied && (sub.trial_ends_at || sub.trial_outcome || trialLock))
}

export function trialEndActions(status: TrialEndPreview['status'] | null, state: SubscriptionState | null, canManage: boolean) {
  return {
    blocked: state === 'suspended' || status === 'trial_ending' || status === 'lock_pending',
    canConvert: canManage && state === 'trialing' && (status === null || status === 'trialing' || status === 'trial_ending'),
    canRetry: canManage && state !== 'suspended' && status === 'lock_pending',
  }
}

/** Old or unavailable catalog revisions have no display name. Keep their IDs out of customer-facing text. */
export function trialBundleNames(bundles: ReadonlyArray<Record<string, unknown>>): Record<string, string> {
  return Object.fromEntries(bundles.flatMap(bundle =>
    typeof bundle.id === 'string' && typeof bundle.name === 'string' ? [[bundle.id, bundle.name]] : [],
  ))
}

/** The commercial facts of a quote, ignoring its identity and expiry, so a re-quote of the
 * same selection compares equal even though `expires_at` moves the digest. */
export function quoteEconomics(q: Quote) {
  return {
    plan: q.plan_revision_id, bundles: [...q.bundle_revision_ids].sort(), terms: q.terms_revision_id,
    cadence: q.cadence, users: q.requested_users, storage: q.requested_storage_mb,
    branches: q.requested_extra_branches, due: q.due_now.minor, renewal: q.next_renewal.minor,
    lines: q.lines.map(l => [l.kind, l.key, l.amount.minor, l.quantity]),
  }
}

export function sameQuoteEconomics(a: Quote, b: Quote): boolean {
  return JSON.stringify(quoteEconomics(a)) === JSON.stringify(quoteEconomics(b))
}

/**
 * A11 (owner decision 2026-11-07): extra storage is bought in steps, and these are the only quantities the server quotes
 * (`fitsStorageSteps` in `@liwan/commercial-contracts`, which throws `CommercialError('storage_step_invalid')`).
 * Above `included_storage_mb`, an extra BELOW `storage_step_threshold_mb` must be a whole multiple of `storage_step_mb`;
 * at or above the threshold it must be a whole multiple of `storage_large_step_mb`. Zero extra is always legal.
 * With the seeded plan (20 GiB included, 10 GiB / 100 GiB threshold / 100 GiB large step) that is 20 GiB, 30 GiB …
 * 120 GiB of total storage, then 220 GiB, 320 GiB … — 130 GiB is refused. All three steps are vendor-editable plan
 * values, so the options are computed from the plan and never from constants.
 */
export const STORAGE_MB_PER_GB = 1024
/** The list caps at 20 options (with the seeds: 20 GiB, then 30 … 120 GiB, then 220 … 1,020 GiB) so a small step cannot build an unusable menu. */
export const STORAGE_OPTIONS_MAX = 20
export type StoragePlanValues = {
  included_storage_mb: number
  storage_step_mb: number
  storage_step_threshold_mb: number
  storage_large_step_mb: number
}
export type StorageOption = {
  /** The `requested_storage_mb` the page sends: the included amount plus the chosen extra. */
  storageMb: number
  extraMb: number
  totalGb: number
  extraGb: number
  /** The `storage_prices` amount for this cadence that `extraMb` costs, or null when the option carries no extra. */
  amount: Quote['due_now'] | null
}

/** Whole-GiB options only: the plan minimum itself must be whole GB, so a fractional total can never be sent. */
function wholeGb(mb: number): number | null {
  const gb = mb / STORAGE_MB_PER_GB
  return Number.isSafeInteger(gb) && gb >= 0 ? gb : null
}

/**
 * Every storage quantity the plan accepts, ascending, with the price of its extra storage.
 *
 * The list starts at `included_storage_mb` with no extra (zero is always legal), adds `storage_step_mb` while the extra is
 * below `storage_step_threshold_mb`, then adds `storage_large_step_mb`, and stops after `STORAGE_OPTIONS_MAX` options.
 * That cap follows the server rule (it never trims a legal step); quantities beyond the last row stay unbuyable from the
 * change page. `storage_prices` supplies the per-step amount for the cadence being quoted; a cadence without a storage
 * price yields `amount: null` (the unit price row is missing, so the option shows no price rather than zero).
 */
export function storageOptions(
  plan: Partial<StoragePlanValues>,
  prices: Array<{ cadence: { unit: string; count: number }; amount: Quote['due_now'] }> | undefined,
  cadence: { unit: string; count: number },
  max = STORAGE_OPTIONS_MAX,
): StorageOption[] {
  const included = wholeGb(plan.included_storage_mb ?? 0); const small = wholeGb(plan.storage_step_mb ?? 0)
  const threshold = wholeGb(plan.storage_step_threshold_mb ?? 0); const large = wholeGb(plan.storage_large_step_mb ?? 0)
  if (included === null || !small || threshold === null || !large) return []
  const unit = prices?.find(p => p.cadence.unit === cadence.unit && p.cadence.count === cadence.count)?.amount ?? null
  const options: StorageOption[] = [{ storageMb: included * STORAGE_MB_PER_GB, extraMb: 0, totalGb: included, extraGb: 0, amount: null }]
  let extraGb = 0
  while (options.length < Math.max(1, max)) {
    const step = extraGb < threshold ? small : large
    extraGb += step
    const totalGb = included + extraGb
    if (!Number.isSafeInteger(totalGb)) break
    // The option's own price: the unit price times the extra gigabytes it adds. `unit` is the price per GiB.
    options.push({ storageMb: totalGb * STORAGE_MB_PER_GB, extraMb: extraGb * STORAGE_MB_PER_GB, totalGb, extraGb,
      amount: unit ? { ...unit, minor: unit.minor * extraGb } : null })
  }
  return options
}

/** Brings a stored or server-provided quantity onto the option list: an accepted figure stays, anything else steps up
 * to the nearest option (so the page never submits a quantity the server would refuse). */
export function nearestStorageOption(options: StorageOption[], storageMb: number): StorageOption | null {
  if (!options.length) return null
  // An accepted figure stays; anything else steps UP to the nearest option. Never down: the fallback used to be the
  // largest option, which quietly reduced a customer who already had more than the list reaches.
  return options.find(o => o.storageMb >= storageMb) ?? null
}

/** The quantity the page keeps after the options change: the nearest option at or above it, and the quantity itself when it
 * is above the last option (a subscription that already holds more than the list reaches is never shrunk by the form). */
export function fitStorageMb(options: StorageOption[], storageMb: number): number {
  return nearestStorageOption(options, storageMb)?.storageMb ?? storageMb
}

/** True when the quantity is not one of the options, so the select cannot show it and the customer must contact us to change it. */
export function storageUnlisted(options: StorageOption[], storageMb: number): boolean {
  return options.length > 0 && !options.some(o => o.storageMb === storageMb)
}

/**
 * What the invoice page shows for the transfer section. One decision, taken from the outcome, so the page cannot render
 * an error where there is only an unconfigured account (or the reverse).
 */
export function transferNotice(outcome: BankTransferOutcome<BankTransferInstructionsLike>): 'none' | 'unavailable' | 'failed' {
  if (outcome.kind === 'failed') return 'failed'
  if (outcome.kind === 'unavailable') return 'unavailable'
  return 'none'
}

/** The release sells up to MAX_USERS; above it the customer is asked to contact us rather than being told "failed". */
export const usersOverCap = (users: number, max = MAX_USERS) => users > max

export const QUOTE_IS_EXPIRED = (quote: Pick<Quote, 'expires_at'>, now = Date.now()): boolean => Date.parse(quote.expires_at) <= now

/** Body for POST /quotes and /branch-quotes never carries tenant/customer identity (the BFF rejects those keys). */
export function sanitizeBody<T extends Record<string, unknown>>(body: T): T {
  const forbidden = new Set(['tenant_id', 'customer_id', 'capabilities', 'principal', 'actor_id'])
  return Object.fromEntries(Object.entries(body).filter(([k]) => !forbidden.has(k))) as T
}

/**
 * One idempotency key per user action, kept in sessionStorage so a retry or page refresh re-sends the same key
 * (the control plane then returns the original order instead of charging again). Call `forget` after the action settles.
 */
/**
 * The double-submit token for a mutation. When the page's first read ran during SSR its Set-Cookie never
 * reached the browser, so a missing token is requested over the browser before the request is sent, and the
 * token that request answers is the one used.
 */
export async function csrfTokenFor(current: string | null | undefined, issue: () => Promise<string | null | undefined>): Promise<string | null> {
  return current || (await issue()) || null
}

export type KeyStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>
export function idempotencyKey(store: KeyStore | null, action: string, make: () => string = () => crypto.randomUUID()): string {
  const name = `liwan:idem:${action}`
  const existing = store?.getItem(name)
  if (existing) return existing
  const fresh = make()
  store?.setItem(name, fresh)
  return fresh
}
/** The session cookie that holds the settled trial-activation check: `{ value }` is what `useCookie` exposes. */
export type TrialActivationCookie = { value: string | null }
/** The user id whose trial-activation check this browser session settled; null when the check is still open (or the
 *  stored value is not a user id). */
export function trialActivationCheck(cookie: TrialActivationCookie | null): number | null {
  const identity = Number(cookie?.value ?? Number.NaN)
  return Number.isSafeInteger(identity) && identity > 0 ? identity : null
}
/** Settles the check for one identity; null opens it again (a signed-out visitor carries no settled check). */
export function rememberTrialActivationCheck(cookie: TrialActivationCookie | null, identity: number | null) {
  if (cookie) cookie.value = identity === null ? null : String(identity)
}
const TRIAL_ACTIVATION_PATH = '/subscription/activate'
/** Only resolves `.` and `..` segments; its host is never used. */
const RETURN_PATH_BASE = 'http://liwan.local'
/** The page of this workspace `next` names, or null when it names none (a missing value, another origin, the
 *  activation page). The path is judged as the browser will read it, decoded and with its `.` and `..` segments
 *  resolved: an encoded separator (`/%2F%2Fhost`, `/%5Chost`) is refused like the plain one, and the activation page
 *  is refused however its path is spelled (`/subscription/./activate`). The home page is a page like any other. */
function trialActivationDeepLink(next: unknown): string | null {
  const blocked = [TRIAL_ACTIVATION_PATH]
  const path = safeSameAppPath(next, blocked)
  if (!path) return null
  try {
    const decoded = decodeURIComponent(path.split(/[?#]/, 1)[0] ?? '')
    if (decoded.includes('//') || !safeSameAppPath(decoded, blocked)) return null
    return safeSameAppPath(new URL(decoded, RETURN_PATH_BASE).pathname, blocked) ? path : null
  } catch { return null }
}
/** Where the trial activation page returns: the `next` the route guard recorded, or the home page when it names no
 *  page of this workspace. */
export function trialActivationReturnPath(next: unknown): string {
  return trialActivationDeepLink(next) ?? '/'
}
/** The applications a founder whose trial is ready opens first, in this order, when no deep link applies: `/inbox`, then
 *  `/crm`, else the home page `/` when the identity may open neither. */
const TRIAL_FIRST_APPS = ['/inbox', '/crm']
/** What the readiness rule reads from the running app: whether a path matches an app route. */
export type TrialReadyReads = {
  routeExists: (path: string) => boolean
}
/** Where a founder goes once their trial workspace is ready; the route guard and the activation page share this one
 *  rule. A deep link (`next`) the identity may open wins, so a founder who chose that page keeps it. Otherwise the
 *  founder lands directly on `/` when reachable (where `SetupHeaderBar` and `SetupWizardModal` guide first-run setup), falling back
 *  to `/inbox` then `/crm` if `/` is not reachable. */
export async function trialReadyDestination(identity: NonNullable<AccessIdentity>, next: unknown, reads: TrialReadyReads): Promise<string> {
  const deepLink = trialActivationDeepLink(next)
  const reachable = deepLink && reads.routeExists(deepLink) && canReachPath(identity, deepLink) ? deepLink : null
  if (reachable) return reachable
  if (canReachPath(identity, '/')) return '/'
  return TRIAL_FIRST_APPS.find(path => canReachPath(identity, path)) ?? '/'
}
export function forgetIdempotencyKey(store: KeyStore | null, action: string) { store?.removeItem(`liwan:idem:${action}`) }

/** Stable action name: same inputs (subscription, revision, request content) → same key across refresh/retry. */
export function safeIdemAction(kind: string, subscriptionId: string, revision: number, content: string): string {
  let h = 5381
  for (const ch of `${subscriptionId}|${revision}|${content}`) h = ((h << 5) + h + ch.charCodeAt(0)) | 0
  return `${kind}:${(h >>> 0).toString(36)}`
}

/** A usage row's label: its limit key's translation, else its unit's, else a readable id. */
export function usageMetricLabel(metric: Pick<UsageMetric, 'key' | 'unit'>, t: (key: string) => string, te: (key: string) => boolean): string {
  const byKey = `subscription.usage.keys.${metric.key.replace(/\./g, '_')}`
  if (te(byKey)) return t(byKey)
  const byUnit = `subscription.usage.${metric.unit}`
  if (te(byUnit)) return t(byUnit)
  return humanizeId(metric.key)
}

export type OrderOutcome = 'applied' | 'cancelled' | 'awaiting_payment' | 'processing' | 'recovering' | 'activation_failed' | 'refund' | 'reversed'

/** What the customer should see for an order, whether it is still open or already closed. */
export function orderOutcome(order: Pick<Order, 'payment_state' | 'fulfillment_state'> & { cancelled?: boolean }): OrderOutcome {
  // A refund can follow activation and leaves fulfillment_state as it was, so the payment outcome wins.
  if (order.payment_state === 'refund_pending' || order.payment_state === 'refunded') return 'refund'
  // Finance did not confirm the transfer that paid this order: no money is owed back, and a replacement invoice collects it.
  if (order.payment_state === 'reversed') return 'reversed'
  if (order.fulfillment_state === 'applied') return 'applied'
  if (order.fulfillment_state === 'failed' || order.fulfillment_state === 'needs_intervention') {
    return order.payment_state === 'paid' && !order.cancelled ? 'recovering' : 'activation_failed'
  }
  if (order.cancelled) return 'cancelled'
  if (order.payment_state === 'awaiting_payment') return 'awaiting_payment'
  return 'processing'
}

/** Whole Riyadh calendar days left until `endsAt`, never below zero. */
export function trialDaysRemaining(endsAt: string | null | undefined, now: Date = new Date()): number | null {
  return endsAt ? Math.max(0, daysBetween(riyadhDate(now), riyadhDate(endsAt))) : null
}

/** The invoice page asks for bank-transfer instructions only for a permitted reader of an invoice that is still `issued`. */
export function invoiceWantsTransfer(allowed: boolean, invoice: { status: string } | null | undefined): boolean {
  return allowed && invoice?.status === 'issued'
}

/**
 * Whether a receipt the sales team recorded for this invoice waits for finance. The transfer details are optional on the pages that ask
 * (no bank account is a normal answer), so a failed read only means "not known": the page then behaves as it did before.
 */
export async function invoiceUnderReview(read: (invoiceId: string) => Promise<{ transfer_under_review?: boolean }>, invoiceId: string): Promise<boolean> {
  try { return (await read(invoiceId)).transfer_under_review === true } catch { return false }
}

/** The day an unpaid invoice falls due, on the Riyadh calendar, as the control plane states it (a rejected transfer moves it); empty for any other invoice. */
export function invoiceDueOn(invoice: { status: string; due_at: string | null } | null | undefined, locale: string): string {
  if (invoice?.status !== 'issued' || !invoice.due_at) return ''
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeZone: 'Asia/Riyadh' }).format(new Date(invoice.due_at))
}

/** Today's calendar day in Riyadh, the latest date a transfer can carry. */
export const riyadhToday = (): string => riyadhDate(new Date())
/** The Riyadh calendar day (`YYYY-MM-DD`) an instant falls on. */
export const riyadhDay = (instant: string): string => riyadhDate(instant)

/** The customer's own "I made the transfer", as the control plane answers it with the instructions. */
export type BankTransferClaimLike = { value_date: string; sender_reference: string | null; claimed_at: string }

/**
 * What the invoice page tells the customer about the transfer: the instructions alone until they say they paid, then
 * "awaiting confirmation since <day>" (the day they first said it) with the date and reference they gave.
 */
export function transferClaimState(claim: BankTransferClaimLike | null | undefined, locale: string) {
  if (!claim) return { stage: 'instructions' as const }
  const day = (value: string | Date) => new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeZone: 'Asia/Riyadh' }).format(new Date(value))
  return { stage: 'awaiting' as const, since: day(claim.claimed_at), valueDate: day(`${claim.value_date}T12:00:00+03:00`), reference: claim.sender_reference }
}

/**
 * Which of the three bank-transfer answers the invoice page shows. The control plane answers 409 `bank_account_unavailable`
 * until the vendor fills the bank account in: that is "not configured" (the unavailable note), never an error. Any other
 * refusal is a real failure the customer must see, and is never swallowed.
 */
export interface BankTransferInstructionsLike {
  reference: string
  amount_minor: number
  currency: string
  exponent: number
  /** Null only while a receipt waits for review and the vendor has no account configured. */
  bank: { account_name: string; account_number: string; iban: string; instructions_ar: string; instructions_en: string } | null
}
export type BankTransferOutcome<T extends BankTransferInstructionsLike> =
  | { kind: 'not_requested' }
  | { kind: 'unavailable' }
  | { kind: 'failed'; cause: unknown }
  | { kind: 'instructions'; instructions: T }

/** `cause` is absent when the request resolved: then `instructions` is what it answered, or null when it answered nothing. */
export function bankTransferOutcome<T extends BankTransferInstructionsLike>(wanted: boolean, result: { instructions?: T | null; cause?: unknown }): BankTransferOutcome<T> {
  if (!wanted) return { kind: 'not_requested' }
  if (result.cause !== undefined) return refusalCode(result.cause) === 'bank_account_unavailable' ? { kind: 'unavailable' } : { kind: 'failed', cause: result.cause }
  return result.instructions ? { kind: 'instructions', instructions: result.instructions } : { kind: 'unavailable' }
}

/**
 * Keeps only the answer to the newest request: every `next()` supersedes the earlier tickets, so a slow response for an
 * earlier selection is dropped instead of replacing the one the customer is looking at.
 */
export function latestOnly() {
  let latest = 0
  return { next: () => ++latest, isCurrent: (ticket: number) => ticket === latest, cancel: () => { latest++ } }
}

/** The sentence for a workspace-deletion refusal the control plane answers; an unknown code gets the generic one. */
export function deletionErrorKey(code: unknown): string {
  return ['invalid_code', 'company_name_mismatch', 'rate_limited', 'deletion_pending', 'deletion_in_progress', 'tenant_retired', 'tenant_retiring', 'no_workspace', 'no_manager_address'].includes(String(code))
    ? `subscription.deletion.errors.${code}` : 'subscription.deletion.failed'
}

/**
 * Initial selected add-on bundle revisions for `/subscription/change`: keeps the applied subscription's selectable
 * add-ons and pre-selects an optional `?add=<bundleId>` query target when selectable and not already included.
 */
export function initialBundleSelection(input: {
  appliedBundleIds: readonly string[]
  allowedBundleIds: ReadonlySet<string>
  includedBundleIds: ReadonlySet<string>
  requestedAddId?: string | null
}): string[] {
  const isSelectable = (id: string) => input.allowedBundleIds.has(id) && !input.includedBundleIds.has(id)
  const selected = [...new Set(input.appliedBundleIds.filter(isSelectable))]
  const addId = input.requestedAddId?.trim() || null
  if (addId && isSelectable(addId) && !selected.includes(addId)) selected.push(addId)
  return selected
}
