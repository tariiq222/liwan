import {
  encodePayReturn,
  PayDocumentKindSchema,
  PAY_RETURN_COOKIE,
  PAY_RETURN_COOKIE_PATH,
  PAY_RETURN_MAX_AGE_SECONDS,
  type PayableInvoice,
  type PayableOrder,
  type PayDocumentKind,
  type PayReturn,
  type PaymentOption,
  type PaymentRedirect,
  type PaymentStart,
  type StatementPayableInvoice,
} from '@liwan/contracts'
import { errorKeyFor } from './paymentErrors'

/** The gateway page the browser must open, as the start answer describes it. */
export type GatewayRedirect = PaymentRedirect['redirect']

/** What a payer reads: a customer invoice (from a statement, less the customer's credit) or an online order. */
export type PayableDocument = PayableInvoice | StatementPayableInvoice | PayableOrder
/** Where the document stands; only an invoice read from a statement is ever `covered`, only an order `under_review`. */
export type PayableDocumentStatus = PayableDocument['status']

/** The document (its kind and id) and access token a pay-page address names. */
export interface PayLink {
  kind: PayDocumentKind
  id: number
  token: string
}

/** A statement portal's address: the statement and its access token. */
export interface StatementAddress {
  id: number
  token: string
}

/** An invoice opened from a statement portal. */
export interface StatementInvoiceLink extends StatementAddress {
  kind: 'statement'
  invoiceId: number
}

/** What a payment is started on: a document of its own link, or an invoice of a statement. */
export type PayTarget = PayLink | StatementInvoiceLink

/** Localized display metadata for a payment method code, never exposing raw gateway provider names. */
export interface PaymentMethodPresentation {
  labelKey: string | null
  hintKey: string | null
  icon: string
}

const DOCUMENT_ID = /^[1-9]\d{0,11}$/
const ACCESS_TOKEN = /^[\w-]{1,128}$/

/** The kind a pay-page address names, or null for any other word. */
export function payKindOf(kind: unknown): PayDocumentKind | null {
  const parsed = PayDocumentKindSchema.safeParse(kind)
  return parsed.success ? parsed.data : null
}

/** The document and token of a pay-page address, or null when the kind is unknown or either of the others is missing or not of the shape the server issues. */
export function payLinkOf(kind: unknown, id: unknown, token: unknown): PayLink | null {
  const documentKind = payKindOf(kind)
  if (!documentKind) return null
  if (typeof id !== 'string' || !DOCUMENT_ID.test(id)) return null
  if (typeof token !== 'string' || !ACCESS_TOKEN.test(token)) return null
  return { kind: documentKind, id: Number(id), token }
}

/** The statement of a portal address, or null when the id or the token is missing or not of the shape the server issues. */
export function statementAddressOf(id: unknown, token: unknown): StatementAddress | null {
  if (typeof id !== 'string' || !DOCUMENT_ID.test(id)) return null
  if (typeof token !== 'string' || !ACCESS_TOKEN.test(token)) return null
  return { id: Number(id), token }
}

export function statementInvoiceLinkOf(id: unknown, invoiceId: unknown, token: unknown): StatementInvoiceLink | null {
  const address = statementAddressOf(id, token)
  if (!address || typeof invoiceId !== 'string' || !DOCUMENT_ID.test(invoiceId)) return null
  return { kind: 'statement', ...address, invoiceId: Number(invoiceId) }
}

/** The portal page of a statement, or one of its pages below it (`card`, `invoices/12`). */
export function statementPagePath(address: StatementAddress, page = ''): string {
  return `/pay/statement/${address.id}${page && `/${page}`}?access_token=${encodeURIComponent(address.token)}`
}

/** Whether a failed read says the link names no payable document: a wrong token, a wrong id and an expired link all answer 404. */
export function isInvalidLink(error: unknown): boolean {
  return typeof error === 'object' && error !== null && 'status' in error && error.status === 404
}

/** The identity of one way to pay, for a choice control: provider and payment method together. */
export function optionKey(option: PaymentOption): string {
  return `${option.provider_id}:${option.method_id}`
}

const METHOD_PRESENTATION: Readonly<Record<string, PaymentMethodPresentation>> = {
  mada: { labelKey: 'payments.pay.methodNames.mada', hintKey: 'payments.pay.methodHints.mada', icon: 'i-lucide-credit-card' },
  apple_pay: { labelKey: 'payments.pay.methodNames.apple_pay', hintKey: 'payments.pay.methodHints.apple_pay', icon: 'i-lucide-smartphone' },
  applepay: { labelKey: 'payments.pay.methodNames.apple_pay', hintKey: 'payments.pay.methodHints.apple_pay', icon: 'i-lucide-smartphone' },
  card: { labelKey: 'payments.pay.methodNames.card', hintKey: 'payments.pay.methodHints.card', icon: 'i-lucide-credit-card' },
  credit_card: { labelKey: 'payments.pay.methodNames.card', hintKey: 'payments.pay.methodHints.card', icon: 'i-lucide-credit-card' },
  debit_card: { labelKey: 'payments.pay.methodNames.card', hintKey: 'payments.pay.methodHints.card', icon: 'i-lucide-credit-card' },
  visa: { labelKey: 'payments.pay.methodNames.visa', hintKey: 'payments.pay.methodHints.card', icon: 'i-lucide-credit-card' },
  mastercard: { labelKey: 'payments.pay.methodNames.mastercard', hintKey: 'payments.pay.methodHints.card', icon: 'i-lucide-credit-card' },
  stc_pay: { labelKey: 'payments.pay.methodNames.stc_pay', hintKey: 'payments.pay.methodHints.wallet', icon: 'i-lucide-wallet' },
  stcpay: { labelKey: 'payments.pay.methodNames.stc_pay', hintKey: 'payments.pay.methodHints.wallet', icon: 'i-lucide-wallet' },
  tabby: { labelKey: 'payments.pay.methodNames.tabby', hintKey: 'payments.pay.methodHints.installments', icon: 'i-lucide-calendar-clock' },
  tamara: { labelKey: 'payments.pay.methodNames.tamara', hintKey: 'payments.pay.methodHints.installments', icon: 'i-lucide-calendar-clock' },
}

const UNKNOWN_METHOD: PaymentMethodPresentation = { labelKey: null, hintKey: null, icon: 'i-lucide-credit-card' }

/** Clean localized label, hint and icon for a known payment method code; unknown codes fall back to the server label. */
export function paymentMethodPresentation(method: string): PaymentMethodPresentation {
  const normalized = method.trim().toLowerCase().replace(/[\s-]+/g, '_')
  return Object.hasOwn(METHOD_PRESENTATION, normalized) ? METHOD_PRESENTATION[normalized]! : UNKNOWN_METHOD
}

/** The start request body: the amount, currency and payer always come from the document, so only the token and the choice travel. */
export function startBody(link: PayTarget, option: PaymentOption): PaymentStart {
  return { access_token: link.token, provider_id: option.provider_id, payment_method_id: option.method_id }
}

/** The locale keys of the refusals of a start: the ones that name the document read under its kind. */
const startErrorKeys = (kind: PayDocumentKind): Readonly<Record<string, string>> => ({
  not_payable: `payments.pay.${kind}.errors.notPayable`,
  payment_unavailable: 'payments.pay.errors.unavailable',
  payment_in_progress: `payments.pay.${kind}.errors.inProgress`,
  rate_limited: 'payments.pay.errors.busy',
})

/** The locale key of a refused start this page words itself, or null for any other failure (the page then says it generically). */
export function startErrorKey(kind: PayDocumentKind, error: unknown): string | null {
  return errorKeyFor(error, startErrorKeys(kind))
}

const SETTLE_ERROR_KEYS: Readonly<Record<string, string>> = {
  credit_unavailable: 'payments.statement.settle.unavailable',
  payment_in_progress: 'payments.pay.invoice.errors.inProgress',
  rate_limited: 'payments.pay.errors.busy',
}

/** The locale key of a refused settlement of an invoice with the customer's credit. */
export function settleErrorKey(error: unknown): string {
  return errorKeyFor(error, SETTLE_ERROR_KEYS) ?? 'payments.statement.settle.failed'
}

/** The cookie string the pay page writes before it leaves: it carries the payer back to the status page from the gateway's return. */
export function payReturnCookie(link: PayTarget, secure: boolean): string {
  const back: PayReturn = link.kind === 'statement'
    ? { kind: link.kind, id: link.id, accessToken: link.token, invoiceId: link.invoiceId }
    : { kind: link.kind, id: link.id, accessToken: link.token }
  return `${PAY_RETURN_COOKIE}=${encodePayReturn(back)}; Path=${PAY_RETURN_COOKIE_PATH}; Max-Age=${PAY_RETURN_MAX_AGE_SECONDS}; SameSite=Lax${secure ? '; Secure' : ''}`
}

/** The gateway's address; the browser is only ever sent to a web page, whatever the server's text says. */
export function gatewayUrl(redirect: GatewayRedirect): URL {
  const url = new URL(redirect.url)
  if (url.protocol !== 'https:') throw new Error('The gateway redirect must be a secure web address')
  return url
}

/** Where a `get` redirect navigates: the gateway's address with the fields as its query. */
export function redirectUrl(redirect: GatewayRedirect): string {
  const url = gatewayUrl(redirect)
  for (const [name, value] of Object.entries(redirect.fields)) url.searchParams.set(name, value)
  return url.toString()
}

/** How long the status page keeps re-reading a document that is not settled yet, and how often. */
export const PAY_POLL_INTERVAL_MS = 3000
export const PAY_POLL_WINDOW_MS = 60_000

/**
 * The wait before the next re-read, or false to stop: only a document still waiting for its payment (payable right after
 * the return, or processing) is re-read, and only while the window is open. When the server already recorded a cancelled
 * or failed latest attempt on a still-payable document, polling stops at once so the payer can retry immediately.
 */
export function pollDelay(status: PayableDocumentStatus | undefined, windowOpen: boolean, lastAttemptFailed = false): number | false {
  if (status === 'payable' && lastAttemptFailed) return false
  return windowOpen && (status === 'payable' || status === 'processing') ? PAY_POLL_INTERVAL_MS : false
}

/** What the status page tells the payer. `confirming`: the gateway's answer has not reached us yet. `notPaid`: it never came in the window or the last attempt failed. `covered`: the customer's credit pays what is left. `underReview`: the payment is received and the order is not confirmed yet. */
export type PayStatusView = 'paid' | 'covered' | 'processing' | 'underReview' | 'confirming' | 'notPaid' | 'notPayable'

export function payStatusView(status: PayableDocumentStatus, windowOpen: boolean, lastAttemptFailed = false): PayStatusView {
  if (status === 'paid' || status === 'covered') return status
  if (status === 'processing') return 'processing'
  if (status === 'under_review') return 'underReview'
  if (status === 'not_payable') return 'notPayable'
  if (lastAttemptFailed) return 'notPaid'
  return windowOpen ? 'confirming' : 'notPaid'
}

/** An amount with Latin digits and the currency's own number of decimals; the currency code is drawn beside it by the caller. */
export function formatPayAmount(amount: number, currency: string): string {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency, currencyDisplay: 'code' })
    .formatToParts(amount)
    .filter(part => part.type !== 'currency' && part.type !== 'literal')
    .map(part => part.value)
    .join('')
}

const DAY = /^(\d{4})-(\d{2})-(\d{2})/

/** A due date as a long date with Latin digits, or the server's text unchanged when it is not a date. */
export function formatPayDate(value: string, locale: string): string {
  const match = DAY.exec(value)
  if (!match) return value
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])]
  const date = new Date(Date.UTC(year, month - 1, day))
  // Date.UTC rolls a month 13 or a day 45 over into the next year or month: a real calendar day reads back as it was written.
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return value
  return new Intl.DateTimeFormat(locale, { dateStyle: 'long', calendar: 'gregory', numberingSystem: 'latn', timeZone: 'UTC' }).format(date)
}

/** The viewer's active IANA time zone when available, falling back to Saudi Arabia time for SSR consistency. */
export function payViewerTimeZone(fallback = 'Asia/Riyadh'): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || fallback
  } catch {
    return fallback
  }
}

/** A moment as a long date with the time of day, in the given or viewer's own time zone and with Latin digits, or the server's text unchanged when it is not a moment. */
export function formatPayDateTime(value: string, locale: string, timeZone?: string): string {
  const moment = new Date(value)
  if (Number.isNaN(moment.getTime())) return value
  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'long',
    timeStyle: 'short',
    calendar: 'gregory',
    numberingSystem: 'latn',
    ...(timeZone ? { timeZone } : {}),
  }).format(moment)
}

/** Minutes left until an unpaid order expires when within an hour (`0` when under a minute), or null otherwise. */
export function paymentOrderRemainingMinutes(expiresAt: string | null | undefined, nowMs = Date.now()): number | null {
  if (!expiresAt) return null
  const expiryMs = new Date(expiresAt).getTime()
  if (Number.isNaN(expiryMs)) return null
  const remainingMs = expiryMs - nowMs
  if (remainingMs <= 0 || remainingMs > 60 * 60_000) return null
  return remainingMs < 60_000 ? 0 : Math.ceil(remainingMs / 60_000)
}

/** The date a pay page shows beside the number: when an invoice falls due (a day) or when an unpaid order expires (a moment). Null when the document has none. */
export function payDeadline(document: PayableDocument, locale: string, timeZone?: string): string | null {
  if ('expires_at' in document) return document.expires_at ? formatPayDateTime(document.expires_at, locale, timeZone) : null
  return document.due_date ? formatPayDate(document.due_date, locale) : null
}
