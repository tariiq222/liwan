import {
  AGREEMENT_MAX_TRIAL_DAYS, AGREEMENT_STORAGE_UNIT_MB, agreementTermsSchema, changeDueMinor, changeStartRefusal, endsTooEarly, firstInvoiceTotalMinor, GUIDE_INCLUDED_DEFAULTS, guideAndFloorMinor, riyadhDate,
  type Agreement, type AgreementFlow, type AgreementStage, type AgreementTerms, type CatalogRelease, type GuideBook, type SubscriptionView,
} from '@liwan/commercial-contracts'
import type { StatusBadgeEntry } from '@liwan/ui/app/utils/statusBadge'
import { commercialErrorKey, commercialFailure, CURRENCY, dependencyHints, EXPONENT, minorToInput, parseCount, parseVendorMoneyInput } from './vendorCommercial'
import { formatAgreedStorage } from './storage'
import { trialEndAfter } from './vendorSubscriptions'

export const agreementPath = (customerId: string, agreementId: string): string => `/customers/${encodeURIComponent(customerId)}/agreements/${encodeURIComponent(agreementId)}`
export const newAgreementPath = (customerId: string): string => `/customers/${encodeURIComponent(customerId)}/agreements/new`

const STATE_TONE = {
  draft: 'neutral', awaiting_approval: 'warning', issued: 'info', scheduled: 'info', active: 'success', superseded: 'neutral', withdrawn: 'neutral', ended: 'neutral',
} as const satisfies Record<AgreementStage, StatusBadgeEntry['tone']>
export const agreementBadge = ({ flow }: Agreement): StatusBadgeEntry => ({ tone: STATE_TONE[flow.stage], labelKey: `vendor.agreements.state.${flow.stage}` })
/** The agreement a customer has in progress: a draft or an issued one nobody has paid. The control plane allows one at a time (`agreement_open`). */
export const openAgreement = (agreements: readonly Agreement[]): Agreement | undefined => agreements.find(a => a.status === 'draft' || a.status === 'issued')
export const activeAgreement = (agreements: readonly Agreement[]): Agreement | undefined => agreements.find(a => a.status === 'active')

// ---- Form ----
/** The deal as it is typed: every amount is text until `draftTerms` reads it. A blank AI allowance leaves the platform's default. */
export type DealDraft = {
  apps: string[]; users: string; storage_gb: string; extra_branches: string; ai_allowance_units: string
  recurring: string; setup_fee: string; cadence_unit: 'month' | 'year'; cadence_count: string
  ends_by: 'months' | 'date'; term_months: string; end_date: string | null
  trial_days: string; starts: AgreementTerms['starts']
}
export const emptyDealDraft = (): DealDraft => ({
  apps: [], users: String(GUIDE_INCLUDED_DEFAULTS.user), storage_gb: String(GUIDE_INCLUDED_DEFAULTS.storage_gb), extra_branches: String(GUIDE_INCLUDED_DEFAULTS.branch), ai_allowance_units: '',
  recurring: '', setup_fee: '0', cadence_unit: 'month', cadence_count: '1', ends_by: 'months', term_months: '12', end_date: null, trial_days: '0', starts: 'now',
})
/**
 * A form that starts from stored terms. A converted agreement keeps what was sold before agreements, which no new deal may be written with: its storage is
 * rounded up to whole gigabytes and its trial to the longest a deal takes. What sales must choose (no application, too many branches) is named at its field.
 */
export const draftFromTerms = (terms: AgreementTerms): DealDraft => ({
  apps: [...terms.apps], users: String(terms.users), storage_gb: String(Math.max(1, Math.ceil(terms.storage_mb / AGREEMENT_STORAGE_UNIT_MB))), extra_branches: String(terms.extra_branches),
  ai_allowance_units: terms.ai_allowance_units === null ? '' : String(terms.ai_allowance_units),
  recurring: minorToInput(terms.recurring_minor, terms.exponent), setup_fee: minorToInput(terms.setup_fee_minor, terms.exponent),
  cadence_unit: terms.cadence.unit, cadence_count: String(terms.cadence.count),
  ends_by: terms.end_date === null ? 'months' : 'date', term_months: terms.term_months === null ? '' : String(terms.term_months), end_date: terms.end_date,
  trial_days: String(Math.min(terms.trial_days, AGREEMENT_MAX_TRIAL_DAYS)), starts: terms.starts,
})

/** The fields of the form, by the name of the term each one writes; a refusal of the control plane names the same terms. */
export const DEAL_FIELDS = ['apps', 'users', 'storage_mb', 'extra_branches', 'ai_allowance_units', 'recurring_minor', 'setup_fee_minor', 'cadence', 'term_months', 'end_date', 'trial_days', 'starts'] as const
export type DealField = (typeof DEAL_FIELDS)[number]
export type DealErrors = Partial<Record<DealField, string>>
const isDealField = (field: string): field is DealField => (DEAL_FIELDS as readonly string[]).includes(field)
/** What a subscription runs on when a change is written: the agreement in force, whether its trial still runs and ends when, and the renewal day (Riyadh days). */
export type ChangeBase = { terms: AgreementTerms; in_trial: boolean; trial_ends_on: string | null; renewal_at: string | null }
/** The form of a change, from the agreement in force. Every agreement bills its own setup fee once: one already billed is not billed again, one still in its trial is. */
export const changeDraft = (base: ChangeBase): DealDraft => ({ ...draftFromTerms(base.terms), starts: 'now', ...(base.in_trial ? {} : { setup_fee: '0' }) })
/** The first day these terms are billed for: the renewal day of a change that waits, the end of the trial, otherwise today. */
function billingStartsOn(terms: AgreementTerms, base: ChangeBase | null, now: Date): string {
  if (!base) return riyadhDate(trialEndAfter(null, terms.trial_days, now) ?? now)
  return (terms.starts === 'renewal' ? base.renewal_at : base.in_trial ? base.trial_ends_on : null) ?? riyadhDate(now)
}

/**
 * The terms a draft stands for, with the message key of every field that stops them. The contract's schema is the only judge of the values; what it
 * cannot see (an app that needs or excludes another, a reduction that asks to start now) is checked by the contract's own helpers and the release.
 */
export function draftTerms(draft: DealDraft, release: CatalogRelease | undefined, base: ChangeBase | null, now = new Date()): { terms: AgreementTerms | null; errors: DealErrors } {
  const storageGb = parseCount(draft.storage_gb)
  const parsed = agreementTermsSchema.safeParse({
    catalog_release_id: release?.id, apps: draft.apps, users: parseCount(draft.users), storage_mb: storageGb === null ? null : storageGb * AGREEMENT_STORAGE_UNIT_MB,
    extra_branches: parseCount(draft.extra_branches), ai_allowance_units: draft.ai_allowance_units.trim() ? parseCount(draft.ai_allowance_units) ?? Number.NaN : null,
    trial_days: parseCount(draft.trial_days), cadence: { unit: draft.cadence_unit, count: parseCount(draft.cadence_count) },
    term_months: draft.ends_by === 'months' ? parseCount(draft.term_months) ?? Number.NaN : null, end_date: draft.ends_by === 'date' ? draft.end_date ?? '' : null,
    recurring_minor: parseVendorMoneyInput(draft.recurring), setup_fee_minor: parseVendorMoneyInput(draft.setup_fee), currency: CURRENCY, exponent: EXPONENT, starts: draft.starts,
  })
  const errors: DealErrors = {}
  for (const issue of parsed.error?.issues ?? []) {
    const field = String(issue.path[0])
    if (isDealField(field)) errors[field] ??= `vendor.agreements.invalid.${field}`
  }
  const hints = dependencyHints(release, draft.apps)
  if (!errors.apps && hints.missing.length) errors.apps = 'vendor.commercialErrors.dependency_missing'
  if (!errors.apps && hints.conflicts.length) errors.apps = 'vendor.commercialErrors.app_conflict'
  if (parsed.success && base && changeStartRefusal({ from: base.terms, to: parsed.data, in_trial: base.in_trial })) errors.starts = 'vendor.commercialErrors.change_starts_at_renewal'
  if (parsed.success && endsTooEarly(parsed.data, billingStartsOn(parsed.data, base, now))) errors.end_date = 'vendor.commercialErrors.agreement_end_too_early'
  return { terms: parsed.success && !Object.keys(errors).length ? parsed.data : null, errors }
}

// ---- Figures ----
/** What the customer pays and when, shown before anything is confirmed. `starts_on` and `due_on` are Riyadh days; null when the day depends on the payment. `due_now_minor` is null when it cannot be worked out from what is known here. */
export type DealFigures = { kind: 'first' | 'trial' | 'trial_change' | 'increase' | 'renewal'; first_invoice_minor: number | null; due_now_minor: number | null; due_on: string | null; starts_on: string | null }
type SubscriptionFacts = Pick<SubscriptionView, 'state' | 'applied' | 'current_period' | 'renewal_at' | 'trial_ends_at'>
/** An amount of the contract's own functions, or null when they refuse what they were given (a period that is over): the figures say so, and the page stands. */
function amountOf(work: () => number): number | null {
  try { return work() } catch { return null }
}

/** The figures of these terms for a customer with this subscription (none for a first deal), on the day `now` falls on in Riyadh. Every amount is the contract's own function. */
export function dealFigures(terms: AgreementTerms, from: AgreementTerms | null, subscription: SubscriptionFacts | null, now: Date): DealFigures {
  const applied = subscription?.applied
  const firstInvoice = amountOf(() => firstInvoiceTotalMinor(terms))
  if (!from || !applied) {
    const trialEnd = trialEndAfter(null, terms.trial_days, now)
    return trialEnd
      ? { kind: 'trial', first_invoice_minor: firstInvoice, due_now_minor: 0, due_on: riyadhDate(trialEnd), starts_on: riyadhDate(now) }
      : { kind: 'first', first_invoice_minor: firstInvoice, due_now_minor: firstInvoice, due_on: null, starts_on: null }
  }
  if (terms.starts === 'renewal') return { kind: 'renewal', first_invoice_minor: firstInvoice, due_now_minor: 0, due_on: subscription.renewal_at, starts_on: subscription.renewal_at }
  if (subscription.state === 'trialing') {
    const end = subscription.trial_ends_at ? riyadhDate(subscription.trial_ends_at) : null
    return { kind: 'trial_change', first_invoice_minor: firstInvoice, due_now_minor: 0, due_on: end, starts_on: riyadhDate(now) }
  }
  const period = subscription.current_period
  const due = period ? amountOf(() => changeDueMinor({ from, to: terms, effective_date: riyadhDate(now), period, in_trial: false })) : null
  return { kind: 'increase', first_invoice_minor: null, due_now_minor: due, due_on: null, starts_on: due === 0 ? riyadhDate(now) : null }
}

/**
 * The figures of an issued agreement. What it asks now is the stored amount of its order or invoice, and its day the one of that invoice: working either out again
 * would drift from what the customer holds. Until an order asks for something nothing is due, and the invoice still to come is the agreed one.
 */
export function issuedFigures(planned: DealFigures, { next, on, amount }: Pick<AgreementFlow, 'next' | 'on' | 'amount'>): DealFigures {
  if (!amount?.minor) return { ...planned, due_now_minor: 0 }
  return {
    kind: planned.kind, first_invoice_minor: planned.kind === 'increase' ? null : amount.minor, due_now_minor: amount.minor,
    due_on: next === 'pay' ? on : null, starts_on: planned.kind === 'renewal' ? planned.starts_on : null,
  }
}

/** The guide price and the floor of these terms, null where a price is missing. The table is in one currency; one in another than the deal's prices nothing here. */
export function guideOf(terms: AgreementTerms, book: GuideBook): ReturnType<typeof guideAndFloorMinor> {
  return book.some(row => row.currency !== terms.currency || row.exponent !== terms.exponent) ? { guide_minor: null, floor_minor: null } : guideAndFloorMinor(terms, book)
}

// ---- Refusals ----
const CODE_FIELD: Record<string, DealField | 'slug' | 'admin_login'> = {
  unknown_app: 'apps', app_not_sellable: 'apps', dependency_missing: 'apps', app_conflict: 'apps', change_starts_at_renewal: 'starts', currency_mismatch: 'recurring_minor', agreement_end_too_early: 'end_date',
  workspace_slug_invalid: 'slug', workspace_slug_reserved: 'slug', workspace_slug_unavailable: 'slug', admin_login_required: 'admin_login',
}
/** The entitlement limit a usage check names (a `downgrade_below_usage` refusal, a deferred agreement), as the field that asks for less than is used. */
export const LIMIT_FIELD: Record<string, DealField> = { 'users.limit': 'users', 'storage.limit_mb': 'storage_mb', 'branches.extra_limit': 'extra_branches' }
const CUSTOMER_FIELDS = ['name', 'admin_name', 'admin_login', 'slug'] as const
export type DealFormField = DealField | (typeof CUSTOMER_FIELDS)[number]
/** The label each field of a deal is drawn with, so a message away from its field can name it. */
export const FIELD_LABEL: Record<DealFormField, string> = {
  apps: 'vendor.agreements.fields.apps', users: 'vendor.agreements.fields.users', storage_mb: 'vendor.agreements.fields.storage', extra_branches: 'vendor.agreements.fields.branches',
  ai_allowance_units: 'vendor.agreements.fields.ai', recurring_minor: 'vendor.agreements.fields.recurring', setup_fee_minor: 'vendor.agreements.fields.setupFee', cadence: 'vendor.agreements.fields.cadence',
  term_months: 'vendor.agreements.fields.termMonths', end_date: 'vendor.agreements.fields.endDate', trial_days: 'vendor.agreements.fields.trialDays', starts: 'vendor.agreements.fields.starts',
  name: 'vendor.customers.newPage.company', admin_name: 'vendor.customers.newPage.adminName', admin_login: 'vendor.customers.newPage.adminLogin', slug: 'vendor.customers.newPage.slug',
}

/** Refusals that say the agreement moved on since it was read: the way on is to load it as it stands. */
const MOVED_ON = new Set(['revision_conflict', 'approval_not_required', 'agreement_not_draft', 'agreement_not_issued', 'agreement_paid'])
/** A refused request as the form shows it: the words, and the field they belong to when there is one. */
export type DealRefusal = { key: string; params: Record<string, string>; field?: DealFormField; movedOn: boolean }
/** Storage in use as a deal can hold it: a started gigabyte counts whole, so agreeing on the number shown is enough. */
const wholeGigabytes = (mb: number): string => formatAgreedStorage(Math.ceil(mb / AGREEMENT_STORAGE_UNIT_MB) * AGREEMENT_STORAGE_UNIT_MB)
export function dealRefusal(cause: unknown): DealRefusal {
  const failure = commercialFailure(cause)
  const named = failure.field?.replace(/^terms\./, '').split(/[.[]/, 1)[0] ?? ''
  const field = LIMIT_FIELD[failure.field ?? ''] ?? CODE_FIELD[failure.code] ?? (isDealField(named) || (CUSTOMER_FIELDS as readonly string[]).includes(named) ? named as DealFormField : undefined)
  const used = failure.code === 'downgrade_below_usage' ? failure.detail.used : undefined
  const invalidTerm = failure.code === 'invalid' && field && isDealField(field)
  return {
    key: used !== undefined ? 'vendor.agreements.belowUsage' : invalidTerm ? `vendor.agreements.invalid.${field}` : commercialErrorKey(cause),
    params: used !== undefined ? { used: field === 'storage_mb' ? wholeGigabytes(Number(used)) : used } : {}, ...(field ? { field } : {}), movedOn: MOVED_ON.has(failure.code),
  }
}
