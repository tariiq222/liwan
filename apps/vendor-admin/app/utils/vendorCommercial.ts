import { AGREEMENT_REFUSAL_CODES, MAX_ENTITLEMENT_LIMIT, type CatalogApplication, type CatalogRelease, type Money } from '@liwan/commercial-contracts'
import { failureKey } from '../composables/useStepUp'
import { latinDigits } from './digits'
import { formatStorageMb, STORAGE_LIMIT_KEY } from './storage'
import type { StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'

export const CURRENCY = 'SAR'
export const EXPONENT = 2
export type { CatalogReleaseView } from '@liwan/commercial-contracts'
export type VendorListEnvelope<T> = { items: T[]; total: number }
/** The state of an applications release. */
export type LifecycleStatus = 'draft' | 'validated' | 'published' | 'withdrawn'

export function lifecycleStatus(view: { status: string; available: boolean }): LifecycleStatus {
  if (view.status === 'published') return view.available ? 'published' : 'withdrawn'
  return view.status === 'validated' ? 'validated' : 'draft'
}

const LIFECYCLE_TONE = { draft: 'neutral', validated: 'info', published: 'success', withdrawn: 'warning' } as const satisfies Record<LifecycleStatus, StatusBadgeEntry['tone']>

export function lifecycleBadge(view: { status: string; available?: boolean }): StatusBadgeEntry {
  const state = lifecycleStatus({ status: view.status, available: view.available ?? true })
  return { tone: LIFECYCLE_TONE[state], labelKey: `vendor.catalog.status.${state}` }
}

// ---- Money ----
const GROUPED_INTEGER = /^[1-9]\d{0,2}(?:[,٬\s]\d{3})+$/
/**
 * Latin digits with `.` as the decimal mark. A comma, an Arabic thousands mark or a space is a thousands separator only
 * between groups of exactly three digits after a first group of one to three digits that does not start with 0 (1,250 and ١٬٢٥٠٫٥٠, as the console prints amounts); any other use (12,50) is
 * ambiguous between a decimal comma and a thousands comma, so it is left in the text and the caller's digit pattern refuses it.
 */
export function normalizeDigits(value: string): string {
  const text = latinDigits(value.trim()).replace(/٫/g, '.')
  const whole = text.split('.', 1)[0]!
  return GROUPED_INTEGER.test(whole) ? whole.replace(/[,٬\s]/g, '') + text.slice(whole.length) : text
}
/** "12.5" → 1250. Returns null for blank/negative/too many decimals/non-numeric; never coerces blank to 0. */
export function parseVendorMoneyInput(value: string, exponent = EXPONENT): number | null {
  const text = normalizeDigits(value.trim())
  const match = /^(\d+)(?:\.(\d*))?$/.exec(text)
  if (!match) return null
  const fraction = match[2] ?? ''
  if (fraction.length > exponent) return null
  const minor = Number(match[1]) * 10 ** exponent + Number(fraction.padEnd(exponent, '0') || 0)
  return Number.isSafeInteger(minor) ? minor : null
}
export function minorToInput(minor: number, exponent = EXPONENT): string { return (minor / 10 ** exponent).toFixed(exponent) }
export const sar = (minor: number): Money => ({ currency: CURRENCY, exponent: EXPONENT, minor })

// ---- Limits ----
/** A limit as the console prints it: a storage limit (by its key) in MB or GB, any other as a plain number. */
export function limitLabel(value: number | null | undefined, t: (key: string) => string, key?: string): string {
  if (value === undefined) return t('vendor.entitlement.limit.unset')
  if (value === null) return t('vendor.entitlement.limit.unlimited')
  if (value === 0) return t('vendor.entitlement.limit.none')
  return key === STORAGE_LIMIT_KEY ? formatStorageMb(value) : String(value)
}
/** A whole number (>=0) as typed, up to `max`; blank or anything else is null, never 0. */
export function parseCount(value: string, max: number = MAX_ENTITLEMENT_LIMIT): number | null {
  const text = normalizeDigits(value.trim())
  return /^\d+$/.test(text) && Number.isSafeInteger(Number(text)) && Number(text) <= max ? Number(text) : null
}

// ---- Catalog helpers ----
export const appName = (app: CatalogApplication, locale: string) => (locale.startsWith('ar') ? app.name_ar : app.name_en)
export type DependencyHints = { missing: { app: string; requires: string }[]; conflicts: { app: string; with: string }[] }
export function dependencyHints(release: CatalogRelease | undefined, selectedAppIds: string[]): DependencyHints {
  const hints: DependencyHints = { missing: [], conflicts: [] }
  if (!release) return hints
  const core = release.applications.filter(a => !a.selectable).map(a => a.id)
  const available = new Set([...selectedAppIds, ...core])
  for (const app of release.applications.filter(a => selectedAppIds.includes(a.id))) {
    for (const dep of app.requires_apps) if (!available.has(dep)) hints.missing.push({ app: app.id, requires: dep })
    for (const other of app.conflicts_with_apps) if (selectedAppIds.includes(other) && !hints.conflicts.some(c => c.app === other && c.with === app.id)) hints.conflicts.push({ app: app.id, with: other })
  }
  return hints
}

// ---- Errors ----
/** `detail` carries the facts a refusal gives to act on, such as the count in use behind `downgrade_below_usage`. */
export type CommercialFailure = { status: number | null; code: string; message: string; field?: string; detail: Record<string, string>; conflict: boolean; forbidden: boolean }
export function commercialFailure(cause: unknown): CommercialFailure {
  type Body = { code?: string; message?: string; field?: string; detail?: Record<string, string> }
  const e = cause as { status?: number; statusCode?: number; code?: string; message?: string; field?: string; data?: Body & { data?: Body }; response?: { status?: number; _data?: Body } } | null
  const body = e?.data?.data ?? e?.data ?? e?.response?._data
  const status = e?.status ?? e?.statusCode ?? e?.response?.status ?? null
  const code = body?.code ?? e?.code ?? 'unknown'
  return { status, code, message: body?.message ?? e?.message ?? '', field: body?.field ?? e?.field, detail: body?.detail ?? {}, conflict: status === 409 || code === 'revision_conflict', forbidden: status === 403 || code === 'forbidden' }
}
/** Every code the control-plane commercial routes and the vendor proxy can emit (the agreement refusals are the contract's list); each needs vendor.commercialErrors.<code> in ar and en. */
export const COMMERCIAL_ERROR_CODES = [...AGREEMENT_REFUSAL_CODES, 'published_catalog_missing', 'users_limit_admin_required', 'invalid_quantity', 'invalid_order_transition', 'invalid_json', 'payload_too_large', 'unauthorized', 'vendor_unavailable', 'method_not_allowed', 'tenant_upgrade_required', 'tenant_binding_unavailable', 'subscription_not_suspendable', 'subscription_not_suspended', 'trial_not_active', 'refund_request_date_invalid', 'cancel_already_effective', 'subscription_required', 'renewal_in_progress', 'transfer_claim_missing', 'transfer_claimed', 'used_period_unpaid', 'transfer_amount_mismatch', 'transfer_reference_in_use', 'invoice_not_payable', 'order_not_payable', 'bank_account_unavailable', 'refund_window_closed', 'refund_not_first_payment', 'refund_not_full', 'invoice_already_refunded', 'refund_already_requested', 'invoice_not_paid', 'invalid_value_date', 'value_date_in_future', 'value_date_before_invoice', 'invalid_transfer_reference', 'invalid_transfer_amount', 'invalid_transfer_reason', 'catalog_source_not_publishable', 'tenant_required', 'invitation_accepted', 'catalog_app_in_use', 'catalog_feature_removed', 'catalog_limit_removed', 'catalog_limit_below_usage', 'receipt_in_use', 'receipt_content_mismatch', 'receipt_type_unsupported', 'unsupported_media_type', 'too_large', 'receipt_not_found', 'receipt_content_deleted', 'transfer_already_recorded', 'transfer_review_pending', 'transfer_not_pending_review', 'transfer_self_review', 'order_not_reversible', 'fulfillment_pending', 'payment_in_progress', 'length_required', 'unavailable'] as const
const KNOWN_ERRORS = new Set<string>(COMMERCIAL_ERROR_CODES)
export function commercialErrorKey(cause: unknown): string {
  const f = commercialFailure(cause)
  return failureKey(cause, KNOWN_ERRORS.has(f.code) ? `vendor.commercialErrors.${f.code}` : 'vendor.commercialErrors.generic')
}
/** An entitlement key's label, else the key itself. */
export function keyLabel(key: string, t: (key: string) => string, te: (key: string) => boolean): string {
  const path = `vendor.entitlement.keys.${key.replace(/\./g, '_')}`
  return te(path) ? t(path) : key
}
