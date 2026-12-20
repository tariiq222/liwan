import { randomUUID } from 'node:crypto'
import { increaseDueMinor, type Agreement, type Charge } from '@liwan/commercial-contracts'
import { CommercialHttpError } from './http-error.js'
import { digestOf } from './digest.js'

type Period = { start: string; end: string }
/** The subscription a charge is for; null for a first deal, whose order creates it. */
type Subscription = { id: string; revision: number } | null
type Sold = Pick<Agreement, 'id' | 'customer_id' | 'terms'>

/** One charge of an agreement. Amounts that are zero have no line, and no tax is charged (the vendor is not VAT-registered). */
function chargeOf(agreement: Sold, subscription: Subscription, at: { effective: string; period: Period }, amounts: { recurring: number; setup: number }): Charge {
  const { terms } = agreement, { effective, period } = at
  const line = (key: string, kind: Charge['lines'][number]['kind'], description: string, amount_minor: number) =>
    ({ key, kind, description, quantity: 1, amount_minor, period_start: period.start, period_end: period.end, source_id: agreement.id })
  const lines = [line('base', 'base', 'Subscription', amounts.recurring), line('setup', 'onboarding', 'Setup fee', amounts.setup)].filter(l => l.amount_minor > 0)
  const total = amounts.recurring + amounts.setup
  const body = {
    id: randomUUID(), customer_id: agreement.customer_id, subscription_id: subscription?.id ?? null, expected_subscription_revision: subscription?.revision ?? 0,
    currency: terms.currency, exponent: terms.exponent, lines, subtotal_minor: total, tax_minor: 0, total_minor: total,
    effective_date: effective, period, recurring_total_minor: terms.recurring_minor,
  }
  return { ...body, digest: digestOf(body) }
}

/** What one period of an agreement costs: the agreed amount, never repriced, and its setup fee when nothing billed it yet. */
export const chargeOfAgreement = (agreement: Sold, subscription: Subscription, { period, setup }: { period: Period; setup: boolean }): Charge =>
  chargeOf(agreement, subscription, { effective: period.start, period }, { recurring: agreement.terms.recurring_minor, setup: setup ? agreement.terms.setup_fee_minor : 0 })

/** What a trial asks on the day it starts: nothing. Its first invoice asks for the first period and the setup fee. */
export const chargeOfTrial = (agreement: Sold, subscription: Subscription, period: Period): Charge =>
  chargeOf(agreement, subscription, { effective: period.start, period }, { recurring: 0, setup: 0 })

/** What an agreement that waited for the renewal day asks to start on it: nothing. The renewal that follows asks its amount and its setup fee. */
export const chargeOfScheduled = (agreement: Sold, subscription: Subscription, on: string): Charge =>
  chargeOf(agreement, subscription, { effective: on, period: { start: on, end: on } }, { recurring: 0, setup: 0 })

/** What a change costs now (`changeDueMinor`): the rise of the agreed amount for the days left of the paid period, and its own setup fee. Refused once that period is over: it renews first. */
export function chargeOfChange(agreement: Sold, subscription: NonNullable<Subscription>, { from, today, period, in_trial }: { from: { recurring_minor: number }; today: string; period: Period; in_trial: boolean }): Charge {
  if (today > period.end) throw new CommercialHttpError('invalid_billing_period', 422)
  const start = period.start > today ? period.start : today
  return chargeOf(agreement, subscription, { effective: start, period: { start, end: period.end } },
    { recurring: increaseDueMinor({ from, to: agreement.terms, effective_date: today, period, in_trial }), setup: in_trial ? 0 : agreement.terms.setup_fee_minor })
}
