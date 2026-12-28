import type { Customer, Subscription } from '@liwan/contracts'
import type { PlatformSubscriptionState } from '@liwan/commercial-contracts/platform/read'
import type { JourneySnapshot } from './journeyData'
import type { JourneyEvent, JourneyPerson } from './customerTimeline'

export interface OwnerTransition { at: string; oldOwner: JourneyPerson | null; newOwner: JourneyPerson | null }
const DAY_MS = 86_400_000
const dayOnly = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value)

export function elapsedDays(start: string | null, end: string | null): number | null {
  if (!start || !end) return null
  const calendarDays = dayOnly(start) || dayOnly(end)
  const difference = Date.parse(calendarDays ? end.slice(0, 10) : end) - Date.parse(calendarDays ? start.slice(0, 10) : start)
  return Number.isFinite(difference) && difference >= 0 ? difference / DAY_MS : null
}

/** Walk backwards from the current owner. A truncated history cannot identify who held an earlier stage. */
export function ownerAt(at: string, owner: JourneyPerson | null, transitions: readonly OwnerTransition[], complete: boolean): JourneyPerson | null {
  const target = Date.parse(at)
  // A day-only payment has no time: a transfer on that day cannot be credited to one employee.
  if (/^\d{4}-\d{2}-\d{2}$/.test(at) && transitions.some(change => change.at.slice(0, 10) === at)) return null
  if (!Number.isFinite(target)) return null
  const ordered = transitions.filter(change => Number.isFinite(Date.parse(change.at))).sort((a, b) => Date.parse(b.at) - Date.parse(a.at))
  if (!complete && (!ordered.length || target < Date.parse(ordered.at(-1)!.at))) return null
  let responsible = owner
  for (const change of ordered) {
    if (Date.parse(change.at) <= target) break
    responsible = change.oldOwner
  }
  return responsible
}

export function ownershipSegments(start: string | null, end: string | null, owner: JourneyPerson | null, transitions: readonly OwnerTransition[], complete: boolean): { owner: JourneyPerson | null; days: number }[] {
  // A day-only boundary cannot establish which hours belonged to either employee.
  if (elapsedDays(start, end) === null || dayOnly(start!) || dayOnly(end!)) return []
  const changes = transitions.filter(change => Date.parse(change.at) > Date.parse(start!) && Date.parse(change.at) < Date.parse(end!)).sort((a, b) => Date.parse(a.at) - Date.parse(b.at))
  const boundaries = [start!, ...changes.map(change => change.at), end!]
  return boundaries.slice(0, -1).map((at, index) => ({ owner: ownerAt(at, owner, transitions, complete), days: elapsedDays(at, boundaries[index + 1]!)! }))
}

export function journeyMilestones(evidence: { crm: string[]; crmComplete: boolean; deliveries: (string | null)[]; payments: string[]; subscriptionsComplete: boolean }) {
  const earliest = (values: (string | null)[]) => values.filter((value): value is string => !!value && Number.isFinite(Date.parse(value))).sort((a, b) => Date.parse(a) - Date.parse(b))[0] ?? null
  return [
    { kind: 'crm_entry', at: evidence.crmComplete ? earliest(evidence.crm) : null },
    // A reference's reported_at is the latest report, never the first demo delivery.
    { kind: 'demo', at: null },
    { kind: 'first_delivery', at: evidence.subscriptionsComplete ? earliest(evidence.deliveries) : null },
    { kind: 'payment', at: evidence.subscriptionsComplete ? earliest(evidence.payments) : null },
  ]
}

const record = (value: unknown): Record<string, unknown> => value && typeof value === 'object' ? value as Record<string, unknown> : {}
const text = (value: unknown): string | null => typeof value === 'string' ? value : null

export function customerJourneyOwner(customer: Customer): JourneyPerson | null {
  const value = record(record(customer).owner)
  return typeof value.user_id === 'number' && typeof value.name === 'string' ? { id: value.user_id, name: value.name } : null
}

export function customerJourneyCreatedAt(customer: Customer): string | null { return text(record(customer).created_at) }

/** Derived view data stays scoped even if a stale parent sends another customer's subscriptions or workspace state. */
export function journeyPresentation(customer: Customer, subscriptions: Subscription[], states: PlatformSubscriptionState[], snapshot: JourneySnapshot | undefined, partial: boolean, readWorkspace: boolean, readSubscriptions: boolean) {
  const scoped = readSubscriptions ? subscriptions.filter(row => row.customer.id === customer.id) : []
  const ids = new Set(scoped.map(row => row.id))
  const delivered = readWorkspace ? states.filter(state => ids.has(state.subscription_id)) : []
  const current = snapshot?.customerId === customer.id ? snapshot : undefined
  const sources = current?.sources ?? []
  const logged = sources.flatMap(source => source.events)
  const paidDays = scoped.flatMap(subscription => subscription.charges.filter(charge => charge.settlement === 'paid' && charge.settled_on).map(charge => charge.settled_on!))
  const dated: JourneyEvent[] = []
  const created = customerJourneyCreatedAt(customer)
  if (created) dated.push({ id: `customer:${customer.id}:created`, at: created, kind: 'customer_created', source: 'customer', actor: null })
  for (const subscription of scoped) {
    if (subscription.created_at && !logged.some(event => event.subscriptionId === subscription.id && event.kind === 'created')) dated.push({ id: `subscription:${subscription.id}:created_at`, at: subscription.created_at, kind: 'subscription_created', source: 'subscription', actor: null, reference: subscription.reference })
    for (const charge of subscription.charges) {
      if (charge.settlement === 'paid' && charge.settled_on && !logged.some(event => event.subscriptionId === subscription.id && event.chargeId === charge.id && event.kind === 'payment')) dated.push({ id: `subscription:${subscription.id}:charge:${charge.id}`, at: charge.settled_on, kind: 'paid_charge', source: 'subscription', actor: null, reference: subscription.reference })
    }
  }
  for (const state of delivered) {
    if (state.first_applied_at) dated.push({ id: `workspace:${state.subscription_id}:first_delivery`, at: state.first_applied_at, kind: 'first_delivery', source: 'workspace', actor: null, reference: String(state.subscription_id) })
  }
  const allEvents = [...sources.flatMap(source => source.events), ...dated]
  const transitions = allEvents.filter(event => event.source === 'customer' && event.ownerChange).map(event => ({ at: event.at, ...event.ownerChange! }))
  const subscriptionComplete = !partial && readSubscriptions
  const milestones = journeyMilestones({
    crm: allEvents.filter(event => event.kind === 'crm_entry').map(event => event.at), crmComplete: current?.crmComplete ?? false,
    deliveries: delivered.map(state => state.first_applied_at),
    payments: paidDays, subscriptionsComplete: subscriptionComplete,
  }).map(milestone => milestone.kind === 'first_delivery' && (!readWorkspace || delivered.length !== scoped.length) ? { ...milestone, at: null } : milestone)
  return { sources: [...sources, { events: dated, complete: true }], milestones, transitions, owner: customerJourneyOwner(customer), ownershipComplete: current?.ownershipComplete ?? false }
}
