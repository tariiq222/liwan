import { AGREEMENT_STORAGE_UNIT_MB, changeRequestBodySchema, daysBetween, riyadhDate, type BranchSummary, type ChangeRequestBody, type ChangeRequestTopic, type AgreementLimit, type CustomerAgreement, type CustomerAgreementFlow, type Money, type Order, type SubscriptionDisplayState, type SubscriptionState, type SubscriptionView, type UsageMetric, type UsageSnapshot } from '@liwan/commercial-contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { humanizeId } from '@liwan/ui/app/utils/humanizeId'
import { statusBadgeEntry, type StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'

export type { SubscriptionDisplayState }
export const DISPLAY_STATE_KEYS: Record<SubscriptionDisplayState, string> = {
  awaiting_payment: 'subscription.state.awaitingPayment', activating: 'subscription.state.activating',
  active: 'subscription.state.active', failed: 'subscription.state.failed', inactive: 'subscription.state.inactive',
}
const DISPLAY_STATE_TONES: Record<SubscriptionDisplayState, StatusBadgeEntry['tone']> = {
  awaiting_payment: 'warning', activating: 'info', active: 'success', failed: 'destructive', inactive: 'neutral',
}

/** The label key of the pay page's «why» row: the first invoice after a trial is the customer's first subscription payment. */
export function payKindKey(kind: string, firstInvoice: boolean): string {
  return kind === 'renewal' && firstInvoice ? 'subscription.pay.kinds.first_payment' : `subscription.pay.kinds.${kind}`
}

/** An invoice that bills only an AI top-up (tax aside): it stands beside the subscription's own invoices and is never the one a notice is about. */
export function isTopupOnly(invoice: { lines?: ReadonlyArray<{ kind: string }> }): boolean {
  return Boolean(invoice.lines?.length) && invoice.lines!.every(line => line.kind === 'ai_topup' || line.kind === 'tax')
}

/** The subscription's own unpaid invoice, the earliest due, never an AI top-up that happens to be unpaid beside it. */
export function openSubscriptionInvoice<T extends { status: string; due_at: string | null; lines?: ReadonlyArray<{ kind: string }> }>(invoices: readonly T[] | null | undefined): T | null {
  return [...(invoices ?? [])].filter(invoice => invoice.status === 'issued' && !isTopupOnly(invoice)).sort((a, b) => (a.due_at ?? '').localeCompare(b.due_at ?? ''))[0] ?? null
}

/**
 * Whether an invoice is the first one after a trial: a renewal for the period that starts on the Riyadh day the trial ended. The control
 * plane marks it nowhere else; a trial that was extended re-issues it for the new end day, so the end on the subscription is always the one asked.
 */
export function isFirstInvoice(sub: { trial_ends_at: string | null } | null | undefined, invoice: { kind?: string; period_start: string } | null | undefined): boolean {
  return Boolean(sub?.trial_ends_at && invoice && invoice.kind === 'renewal' && invoice.period_start === riyadhDate(sub.trial_ends_at))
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

/** The last day before an end, from the contract that names it for the agreement too. */
export { lastServiceDay } from '@liwan/commercial-contracts'

/** The refusal code `createError({statusCode,data})` produces on the client: the body is nested one level. */
export function refusalCode(cause: unknown): string | null {
  const e = cause as { data?: { code?: string; data?: { code?: string } } } | null
  const code = e?.data?.data?.code ?? e?.data?.code
  return typeof code === 'string' ? code : null
}

/** Refusal codes that need a specific explanation; everything else falls back to the generic message. */
export function refusalKey(code: unknown): string | null {
  if (code === 'usage_unavailable') return 'subscription.change.usageUnavailable'
  if (code === 'root_company_required') return 'subscription.change.rootCompanyRequired'
  if (code === 'downgrade_below_usage') return 'subscription.change.downgradeBelowUsage'
  if (code === 'value_date_in_future' || code === 'value_date_before_invoice' || code === 'invalid_value_date' || code === 'invalid_sender_reference' || code === 'invoice_not_payable')
    return `subscription.bankTransfer.claim.${code}`
  // A receipt the sales team recorded waits for finance: nothing else can be done with the invoice meanwhile.
  if (code === 'transfer_review_pending') return 'subscription.bankTransfer.review.pending'
  if (code === 'payment_reconciliation_required' || code === 'order_not_cancellable') return `subscription.status.cancelRefusals.${code}`
  if (code === 'trial_ending') return 'subscription.trial.ending'
  if (code === 'subscription_cancelling' || code === 'subscription_cancelled' || code === 'used_period_unpaid' || code === 'nothing_to_cancel' || code === 'subscription_past_due' || code === 'subscription_suspended' || code === 'subscription_change_pending'
    || code === 'cancel_trial_unsupported' || code === 'cancel_already_effective') return `subscription.cancel.refusals.${code}`
  return code === 'tenant_upgrade_required' || code === 'tenant_binding_unavailable'
    ? `subscription.trial.${code === 'tenant_upgrade_required' ? 'upgradeRequired' : 'notConfigured'}`
    : null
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

/** A request body never carries tenant/customer identity (the BFF rejects those keys). */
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

const DIRECT_REFUSALS: Record<string, string> = {
  revision_conflict: 'subscription.change.revisionConflict', idempotency_conflict: 'subscription.change.idempotencyConflict',
  subscription_required: 'subscription.change.subscriptionRequired', tenant_required: 'subscription.change.tenantRequired', tenant_retiring: 'subscription.change.tenantRetiring',
  invalid_billing_period: 'subscription.change.periodEnded',
}
/** The sentence for a refusal every direct change (branches, an AI top-up) can meet: a stale read, a repeated key, the state of the account; else the shared ones. */
function directRefusalKey(code: unknown): string | null {
  return (typeof code === 'string' ? DIRECT_REFUSALS[code] : undefined) ?? refusalKey(code)
}
const BRANCH_REFUSALS = ['branch_name_taken', 'branch_not_archived', 'branch_not_found', 'self_change_disabled', 'mixed_branch_change_unsupported']
/**
 * One key per distinct branch change, kept until its call succeeds: sending it again after a lost answer replays the first order,
 * and another name or another branch gets a new key (the same key with another body is refused). `revision` is the subscription's as the page
 * loaded it: every order moves it, so the same change decided again on a later page is a new one.
 */
export function branchChangeAction(kind: 'add' | 'archive' | 'restore', content: string, revision: number): string {
  return safeIdemAction(`branch-${kind}`, '', revision, content)
}
/** The sentence for a refused branch change. An open change is the customer's to wait out, not to finish or cancel, so it has its own words. */
export function branchRefusalKey(code: unknown): string {
  if (code === 'subscription_change_pending') return 'subscription.branches.refusals.subscription_change_pending'
  const shared = directRefusalKey(code)
  if (shared) return shared
  return typeof code === 'string' && BRANCH_REFUSALS.includes(code) ? `subscription.branches.refusals.${code}` : 'subscription.branches.refusals.failed'
}

/**
 * One key per distinct AI top-up amount on the subscription revision the page loaded, kept until its call succeeds; another amount gets a new key.
 * Every order moves the revision, so buying the same amount again from a later page is a new purchase and never replays the older order.
 */
export const aiTopupAction = (amountMinor: number, revision: number): string => safeIdemAction('ai-topup', '', revision, String(amountMinor))
/** The sentence for a refused AI top-up: the amount it may be ordered for, or the state of the account. */
export function aiTopupRefusalKey(code: unknown): string {
  if (code === 'subscription_change_pending') return 'subscription.topup.refusals.subscription_change_pending'
  const shared = directRefusalKey(code)
  if (shared) return shared
  return code === 'ai_topup_amount_not_offered' || code === 'ai_balance_limit_exceeded' || code === 'currency_mismatch' ? `subscription.topup.refusals.${code}` : 'subscription.topup.refusals.failed'
}

/**
 * Which transfer sections the invoice page draws. A receipt the sales team recorded waits for finance, and then only the review notice shows:
 * the instructions, the customer's own "awaiting confirmation" line and the claim form would each contradict it.
 */
export function transferSections(input: { hasInstructions: boolean; hasBank: boolean; underReview: boolean; claimStage: 'instructions' | 'awaiting'; canManage: boolean }) {
  const open = input.hasInstructions && !input.underReview
  return {
    instructions: open && input.hasBank,
    review: input.underReview,
    awaiting: open && input.claimStage === 'awaiting',
    claimForm: open && input.canManage,
  }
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

/** The sentence for a workspace-deletion refusal the control plane answers; an unknown code gets the generic one. */
export function deletionErrorKey(code: unknown): string {
  return ['invalid_code', 'company_name_mismatch', 'rate_limited', 'deletion_pending', 'deletion_in_progress', 'tenant_retired', 'tenant_retiring', 'no_workspace', 'no_manager_address'].includes(String(code))
    ? `subscription.deletion.errors.${code}` : 'subscription.deletion.failed'
}

/**
 * The agreement gives a number of places for extra branches; the tenant fills, frees and refills them alone, with no price. Room is what is left.
 * Only going over the places is refused (the control plane enforces it); more places are the sales team's to sell.
 */
type BranchPlaces = Pick<BranchSummary, 'places' | 'places_used'>
export const branchRoom = (summary: BranchPlaces): number => Math.max(0, summary.places - summary.places_used)

/** The request panel opens over the subscription page; a tenant asks for a change here, it never changes or prices its own subscription. */
export const CHANGE_REQUEST_PATH = '/subscription/requests/new'
/** Where a successful request returns: the overview, with a confirmation the page shows once. */
export const CHANGE_REQUEST_SENT = { path: '/subscription', query: { request: 'sent' } } as const
const APP_ID = /^[a-z][a-z0-9_]*$/

/** The link that opens the request panel with a topic, or one application, chosen. */
export function changeRequestTo(preset: { topic?: ChangeRequestTopic; app?: string } = {}): string {
  const query = new URLSearchParams()
  if (preset.app && APP_ID.test(preset.app)) query.set('app', preset.app)
  else if (preset.topic) query.set('topic', preset.topic)
  const text = query.toString()
  return text ? `${CHANGE_REQUEST_PATH}?${text}` : CHANGE_REQUEST_PATH
}

export interface ChangeRequestForm {
  topics: ChangeRequestTopic[]
  appIds: string[]
  users: number | null
  storageGb: number | null
  extraBranches: number | null
  message: string
}
export const emptyChangeRequestForm = (): ChangeRequestForm => ({ topics: [], appIds: [], users: null, storageGb: null, extraBranches: null, message: '' })

/** What the link chose: `?app=<id>` is a request for that application, `?topic=<topic>` for that kind of change; anything else is ignored. */
export function changeRequestPreset(query: { app?: unknown; topic?: unknown }): Pick<ChangeRequestForm, 'topics' | 'appIds'> {
  const app = typeof query.app === 'string' && APP_ID.test(query.app) ? query.app : null
  if (app) return { topics: ['apps'], appIds: [app] }
  const topic = changeRequestBodySchema.shape.topics.element.safeParse(query.topic)
  return { topics: topic.success ? [topic.data] : [], appIds: [] }
}

/** The body without its key: only what a topic the customer ticked can carry, so a number typed and then unticked is not sent. */
export function changeRequestContent(form: ChangeRequestForm, lang: 'ar' | 'en'): Omit<ChangeRequestBody, 'idempotency_key'> {
  const has = (topic: ChangeRequestTopic) => form.topics.includes(topic)
  const requested = {
    ...(has('apps') && form.appIds.length ? { app_ids: [...form.appIds] } : {}),
    ...(has('users') && form.users !== null ? { users: form.users } : {}),
    ...(has('storage') && form.storageGb !== null ? { storage_gb: form.storageGb } : {}),
    ...(has('branches') && form.extraBranches !== null ? { extra_branches: form.extraBranches } : {}),
  }
  return { topics: [...form.topics], message: form.message.trim(), lang, ...(Object.keys(requested).length ? { requested } : {}) }
}

export type ChangeRequestField = 'topics' | 'message' | 'users' | 'storage_gb' | 'extra_branches'
/** The fields the contract refuses, in form order, so the panel names them before anything is sent. */
export function changeRequestIssues(content: Omit<ChangeRequestBody, 'idempotency_key'>): ChangeRequestField[] {
  const parsed = changeRequestBodySchema.safeParse({ ...content, idempotency_key: '00000000-0000-4000-8000-000000000000' })
  if (parsed.success) return []
  const named = new Set(parsed.error.issues.map(issue => (issue.path[0] === 'requested' ? issue.path[1] : issue.path[0])))
  return (['topics', 'users', 'storage_gb', 'extra_branches', 'message'] as const).filter(field => named.has(field))
}

/**
 * One key per distinct request, kept for the session: sending the same content again after a lost answer replays the
 * first request instead of creating a second, and changed content gets a new key (the same key with another body is refused).
 */
export function changeRequestAction(content: Omit<ChangeRequestBody, 'idempotency_key'>): string {
  return safeIdemAction('change-request', '', 0, JSON.stringify(content))
}

/** The sentence for a refused request: the quota, a company without an administrator login, a workspace being deleted, a missing right. */
export function changeRequestRefusalKey(cause: unknown): string {
  const status = Number((cause as { statusCode?: number; status?: number } | null)?.statusCode ?? (cause as { status?: number } | null)?.status)
  const code = refusalCode(cause)
  if (status === 429 || code === 'too_many_requests' || code === 'rate_limited') return 'subscription.request.errors.tooMany'
  if (code === 'admin_login_required') return 'subscription.request.errors.adminLoginRequired'
  if (code === 'tenant_retiring' || code === 'tenant_retired') return 'subscription.request.errors.retiring'
  if (code === 'root_company_required') return 'subscription.change.rootCompanyRequired'
  if (status === 403) return 'subscription.request.errors.forbidden'
  if (status === 422 || code === 'invalid' || code === 'validation_failed') return 'subscription.request.errors.invalid'
  return 'subscription.request.errors.failed'
}

/** An amount of the agreement, in the agreement's own currency. */
export const agreementMoney = (agreement: Pick<CustomerAgreement, 'currency' | 'exponent'>, minor: number): Money => ({ currency: agreement.currency, exponent: agreement.exponent, minor })

/** Storage is agreed in whole gigabytes and held in megabytes. */
export const agreementStorageGb = (agreement: Pick<CustomerAgreement, 'storage_mb'>): number => agreement.storage_mb / AGREEMENT_STORAGE_UNIT_MB

/** How long the agreement runs: a number of months, or until a day; the contract allows exactly one of the two. */
export function agreementTerm(agreement: Pick<CustomerAgreement, 'term_months' | 'end_date'>): { months: number } | { until: string } {
  return agreement.term_months !== null ? { months: agreement.term_months } : { until: agreement.end_date! }
}

/** The sentence a customer's agreement flow gets; null for a flow this build does not know, which then shows its title alone. */
export type CustomerFlowText = 'pay' | 'review' | 'preparing' | 'setup_delayed' | 'setup_overdue' | 'refunded' | 'scheduled' | 'above_usage' | 'deferred' | 'ending'
export function customerFlowText(flow: CustomerAgreementFlow): CustomerFlowText | null {
  if (flow.reason === 'ending' || flow.reason === 'above_usage' || flow.reason === 'deferred' || flow.reason === 'refunded' || flow.reason === 'setup_delayed' || flow.reason === 'setup_overdue') return flow.reason
  if (flow.reason === 'under_review') return 'review'
  if (flow.next === 'pay') return 'pay'
  if (flow.next === 'wait') return flow.on ? 'scheduled' : 'preparing'
  return null
}

/** A limit key of the entitlement, with the counts a customer reads: users, gigabytes of storage (held in megabytes) or extra branches; anything else by its usage label. */
export function limitFigures(limit: Pick<AgreementLimit, 'key' | 'used' | 'agreed'>): { kind: 'users' | 'storage' | 'branches' | 'other'; used: number; agreed: number } {
  const MB_PER_GB = AGREEMENT_STORAGE_UNIT_MB
  if (limit.key === 'users.limit') return { kind: 'users', used: limit.used, agreed: limit.agreed }
  if (limit.key === 'branches.extra_limit') return { kind: 'branches', used: limit.used, agreed: limit.agreed }
  if (limit.key === 'storage.limit_mb') return { kind: 'storage', used: Math.round(limit.used / MB_PER_GB * 10) / 10, agreed: Math.round(limit.agreed / MB_PER_GB * 10) / 10 }
  return { kind: 'other', used: limit.used, agreed: limit.agreed }
}

/** How many whole Riyadh days a turn has lasted: 0 is today. The words ("for 3 days") are the locale's, with the language's own plural forms. */
export function daysSince(since: string, now: Date = new Date()): number {
  return Math.max(0, daysBetween(riyadhDate(since), riyadhDate(now)))
}

/** The one way a day or an instant is shown anywhere in the subscription screens: on the Riyadh calendar, so every place names the same day for the same end. */
export function riyadhDayText(value: string | null | undefined): string {
  return value ? formatDate(value, 'Asia/Riyadh') : ''
}
