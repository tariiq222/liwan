import type { Subscription } from '@liwan/contracts'

/** The seller's moves on a subscription: each is a server route with its own capability and its own legal states. */
export const SUBSCRIPTION_ACTIONS = ['foundingEnd', 'stopRenewal', 'resumeRenewal', 'cycle', 'lines', 'activate', 'cover', 'end'] as const
export type SubscriptionAction = typeof SUBSCRIPTION_ACTIONS[number]
/** The moves that need only a reason; the others carry a date, a cycle with prices, or the lines. */
export type SubscriptionReasonAction = Exclude<SubscriptionAction, 'foundingEnd' | 'cycle' | 'lines'>
export type SubscriptionActionAvailability = Record<SubscriptionAction, boolean>

/** The company's day, which is the day the server judges every date by (Riyadh unless the company says otherwise). */
const COMPANY_TIME_ZONE = 'Asia/Riyadh'
const DAY_FORMAT = new Intl.DateTimeFormat('en-CA', { timeZone: COMPANY_TIME_ZONE, year: 'numeric', month: '2-digit', day: '2-digit' })

/** `YYYY-MM-DD` of the company's day at `now`. */
export function companyDay(now: Date = new Date()): string {
  return DAY_FORMAT.format(now)
}

/**
 * Which moves the server would accept now, from the legal-actions table of the addon: the status and the facts the page
 * already holds (an invoiced first charge, a stopped renewal, an overdue payment) and the caller's capabilities. A move
 * that survives this can still be refused for a fact only the server sees; its reason is then shown as it is.
 */
export function subscriptionActions(subscription: Subscription, can: (capability: string) => boolean, today: string = companyDay()): SubscriptionActionAvailability {
  const { status, overdue, renewal_stopped: stopped, charges } = subscription
  const founding = status === 'founding'
  const billing = founding || status === 'active'
  const manage = can('subscriptions.manage')
  const settle = can('subscriptions.activate')
  return {
    foundingEnd: manage && founding && charges.length === 0,
    stopRenewal: manage && billing && !stopped && !overdue,
    resumeRenewal: manage && billing && stopped,
    cycle: manage && founding,
    lines: manage && ((founding && charges.length === 0) || status === 'active'),
    activate: settle && ((founding && subscription.founding_ends_on !== null && today >= subscription.founding_ends_on) || status === 'suspended'),
    cover: settle && status === 'active' && overdue,
    end: can('subscriptions.end') && status !== 'ended',
  }
}
