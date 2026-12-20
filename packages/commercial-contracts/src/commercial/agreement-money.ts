import { addCadence, daysBetween, remainingDays } from './calendar.js'
import type { AgreementFlowReason } from './agreement-flow.js'
import type { AgreementTerms, GuidePrice } from './agreements.js'
import { AGREEMENT_STORAGE_UNIT_MB } from './agreements.js'
import { prorateMinor } from './pricing.js'
import { CommercialError } from './types.js'

/**
 * The money rules of an agreement that the server and the screens both apply, as pure functions on whole minor units. Nothing here reads a clock, a
 * database or a catalog, and no guide price ever reaches a renewal: a renewal bills `recurring_minor` as it was agreed.
 */

const toSafe = (value: bigint): number => {
  if (value > BigInt(Number.MAX_SAFE_INTEGER)) throw new CommercialError('invalid_quantity')
  return Number(value)
}

/** The first invoice: the agreed cycle amount plus the setup fee, with or without a trial (a trial only moves the due day). */
export function firstInvoiceTotalMinor(terms: Pick<AgreementTerms, 'recurring_minor' | 'setup_fee_minor'>): number {
  return toSafe(BigInt(terms.recurring_minor) + BigInt(terms.setup_fee_minor))
}

/**
 * What an increase costs now, once paid, rounded half up: the rise of the cycle amount times the days left of the paid period over its days.
 * Before the paid period starts the whole rise is due; inside a trial nothing is, because the open first invoice is reissued from the new terms.
 * A change that does not raise the cycle amount costs nothing.
 */
export function increaseDueMinor(input: {
  from: Pick<AgreementTerms, 'recurring_minor'>; to: Pick<AgreementTerms, 'recurring_minor'>
  effective_date: string; period: { start: string; end: string }; in_trial: boolean
}): number {
  const rise = input.to.recurring_minor - input.from.recurring_minor
  if (input.in_trial || rise <= 0) return 0
  const cycleDays = daysBetween(input.period.start, input.period.end)
  const left = input.effective_date < input.period.start ? cycleDays : remainingDays(input.effective_date, input.period.end)
  return prorateMinor({ cycleMinor: rise, remainingDays: left, cycleDays })
}

/**
 * What a change that starts now asks for: its rise (`increaseDueMinor`) and its own setup fee, which is billed once, with the first charge the agreement
 * causes. Inside a trial both wait for the first invoice, and a change that starts at renewal bills its fee with its first renewal (`firstInvoiceTotalMinor`).
 */
export function changeDueMinor(input: Omit<Parameters<typeof increaseDueMinor>[0], 'to'> & { to: Pick<AgreementTerms, 'recurring_minor' | 'setup_fee_minor'> }): number {
  return input.in_trial ? 0 : toSafe(BigInt(increaseDueMinor(input)) + BigInt(input.to.setup_fee_minor))
}

/** Whether a fixed end comes before one whole cycle was billed: 422 `agreement_end_too_early`. Billing starts at the end of the trial, on the renewal day for a change that starts then, and today for anything else. */
export function endsTooEarly({ end_date, cadence }: Pick<AgreementTerms, 'end_date' | 'cadence'>, billing_starts_on: string): boolean {
  return end_date !== null && end_date < addCadence(billing_starts_on, cadence, 1)
}

export type GuideBook = readonly Pick<GuidePrice, 'item' | 'unit' | 'guide_minor' | 'floor_minor' | 'currency' | 'exponent' | 'included'>[]

/**
 * What the guide prices and the floor make of one cycle of these terms: each sold application once, users, gigabytes of storage (a started one
 * counts whole, as a converted agreement may hold) and extra branches (only when there are any) at the price per cadence unit, times the cadence count. Each row's `included` quantity costs nothing: the price
 * is of max(0, quantity - included) units.
 * A missing price makes both null, and the terms then need approval. A row of another currency is a `currency_mismatch`.
 */
export function guideAndFloorMinor(terms: Pick<AgreementTerms, 'apps' | 'users' | 'storage_mb' | 'extra_branches' | 'cadence' | 'currency' | 'exponent'>, book: GuideBook): { guide_minor: number | null; floor_minor: number | null } {
  const wanted: [string, number][] = [...terms.apps.map(id => [`app:${id}`, 1] as [string, number]), ['user', terms.users], ['storage_gb', Math.ceil(terms.storage_mb / AGREEMENT_STORAGE_UNIT_MB)]]
  if (terms.extra_branches > 0) wanted.push(['branch', terms.extra_branches])
  let guide = 0n, floor = 0n
  for (const [item, quantity] of wanted) {
    const row = book.find(p => p.item === item && p.unit === terms.cadence.unit)
    if (!row) return { guide_minor: null, floor_minor: null }
    if (row.currency !== terms.currency || row.exponent !== terms.exponent) throw new CommercialError('currency_mismatch')
    const paid = BigInt(Math.max(0, quantity - row.included))
    guide += BigInt(row.guide_minor) * paid
    floor += BigInt(row.floor_minor) * paid
  }
  const count = BigInt(terms.cadence.count)
  return { guide_minor: toSafe(guide * count), floor_minor: toSafe(floor * count) }
}

/**
 * Why terms need the owner's approval, or null when they do not. They do when a priced item is missing, the agreed amount is below the floor, or the AI allowance is above the vendor's default
 * (`ai_default_units`, answered with the guide prices). At the floor, at the default and with no allowance of their own they do not.
 */
export function approvalReason(terms: Parameters<typeof guideAndFloorMinor>[0] & Pick<AgreementTerms, 'recurring_minor' | 'ai_allowance_units'>, book: GuideBook, ai_default_units: number): Extract<AgreementFlowReason, 'no_guide_price' | 'below_floor' | 'ai_above_default'> | null {
  const { floor_minor } = guideAndFloorMinor(terms, book)
  if (floor_minor === null) return 'no_guide_price'
  if (terms.recurring_minor < floor_minor) return 'below_floor'
  return (terms.ai_allowance_units ?? 0) > ai_default_units ? 'ai_above_default' : null
}
export const needsApproval = (...input: Parameters<typeof approvalReason>): boolean => approvalReason(...input) !== null

type Capacity = Pick<AgreementTerms, 'apps' | 'users' | 'storage_mb' | 'extra_branches' | 'ai_allowance_units' | 'cadence' | 'recurring_minor'>
/** A limit that is set and then lowered, or set and then left to the vendor's default (which may be lower), has fallen. A limit newly set has not. */
const limitFell = (from: number | null, to: number | null) => from !== null && (to === null || to < from)

/**
 * Whether the new terms take something away from the customer, so they may not apply before renewal: the cycle amount falls, an application leaves,
 * users, storage, extra branches or the AI allowance fall, or the cadence changes. Anything else is an increase or a side step and applies after payment.
 */
export function decreaseMustWaitForRenewal(from: Capacity, to: Capacity): boolean {
  const kept = new Set(to.apps)
  return to.recurring_minor < from.recurring_minor
    || from.apps.some(app => !kept.has(app))
    || to.users < from.users || to.storage_mb < from.storage_mb || to.extra_branches < from.extra_branches
    || limitFell(from.ai_allowance_units, to.ai_allowance_units)
    || to.cadence.unit !== from.cadence.unit || to.cadence.count !== from.cadence.count
}

/** Outside a trial a change that starts now may not be a decrease: 422 `change_starts_at_renewal`. A trial may change anything, since nothing is paid yet. */
export function changeStartRefusal(input: { from: Capacity; to: Capacity & Pick<AgreementTerms, 'starts'>; in_trial: boolean }): 'change_starts_at_renewal' | null {
  return !input.in_trial && input.to.starts === 'now' && decreaseMustWaitForRenewal(input.from, input.to) ? 'change_starts_at_renewal' : null
}
