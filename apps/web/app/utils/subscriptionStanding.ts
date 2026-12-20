import { customerFlowText, isFirstInvoice, openSubscriptionInvoice, riyadhDay, trialDaysRemaining } from './subscription'

/** The fields of the commercial views this file reads, declared here so it imports no commercial contract (the subscription helpers own that import). */
type Money = { currency: string; exponent: number; minor: number }
/** The flow of the agreement waiting to start, as far as an ended subscription's way back needs it. */
type Offer = Parameters<typeof customerFlowText>[0]

/** The first invoice is issued this many days before the trial ends (apps/control-plane `FIRST_INVOICE_DAYS`); it is only said in text. */
export const FIRST_INVOICE_DAYS = 7
export type StandingKind = 'trial' | 'trial_invoice' | 'review' | 'used_period' | 'past_due' | 'stopped_first' | 'stopped' | 'stopped_none' | 'stopped_unread' | 'ended'
export type StandingAction = 'pay' | 'invoice' | 'export' | 'contact' | 'retry'
export type StandingTone = 'info' | 'warning' | 'error' | 'neutral'
export interface Standing {
  kind: StandingKind
  tone: StandingTone
  /** `subscription.standing.<group>`: its `title` and `body` are the two texts. */
  group: string
  /** The title and body text keys inside the group when they are not `title` and `body`. */
  titleKey: string
  bodyKey: string
  /** An instant or a day; the renderer formats each on the Riyadh calendar. */
  end: string | null
  due: string | null
  voidOn: string | null
  amount: Money | null
  /** The invoice the notice is about, for its pay and view links. */
  invoice: { id: string; order_id: string | null } | null
  actions: StandingAction[]
}

type StandingSubscription = { state: string; trial_ends_at: string | null; grace_ends_at?: string | null; used_period_unpaid?: boolean; first_invoice_void_on?: string | null }
type StandingInvoice = { id: string; order_id: string | null; kind: string; status: string; total: Money; period_start: string; due_at: string | null; lines?: ReadonlyArray<{ kind: string }> }

const base = (over: Partial<Standing> & Pick<Standing, 'kind' | 'tone' | 'group'>): Standing => ({
  titleKey: 'title', bodyKey: 'body', end: null, due: null, voidOn: null, amount: null, invoice: null, actions: [], ...over,
})

/**
 * What a company owner must understand at a glance about the subscription now, with its one clear action: the trial running, the first invoice
 * open, an overdue payment, the stop for non-payment, a debt for a period already used, the end, and a transfer under review.
 * `offer` is the flow of the agreement waiting to start: after the end it is the customer's way back.
 * `invoices` is null when they could not be read, and `unreadReason` says whether the reader may not read billing or the read failed.
 * A vendor suspension is not here: it locks everyone out of the workspace.
 */
export function subscriptionStanding(input: { sub: StandingSubscription; invoices: readonly StandingInvoice[] | null; underReview: boolean; unreadReason?: 'forbidden' | 'failed'; offer?: Offer | null; now?: Date }): Standing | null {
  const { sub, invoices, underReview } = input
  const now = input.now ?? new Date()
  const today = riyadhDay(now.toISOString())
  const open = openSubscriptionInvoice(invoices)
  const invoice = open ? { id: open.id, order_id: open.order_id } : null
  const review = open && underReview ? base({ kind: 'review', tone: 'info', group: 'review', invoice, actions: ['invoice'], end: sub.trial_ends_at }) : null
  const daysLeft = (instant: string | null | undefined) => trialDaysRemaining(instant, now)
  // The customer owes for a period it already used (a transfer finance rejected after it opened the account): a state of its own, whatever the subscription's.
  if (sub.used_period_unpaid && open && sub.state !== 'cancelled') {
    if (review) return review
    const fellDue = open.due_at !== null && riyadhDay(open.due_at) <= today
    return base({ kind: 'used_period', tone: sub.state === 'suspended' ? 'error' : 'warning', group: 'usedPeriod', bodyKey: fellDue ? 'body' : 'bodyDue', invoice, amount: open.total, due: open.due_at, actions: ['pay', 'invoice', ...(sub.state === 'suspended' ? ['export' as const] : [])] })
  }
  if (sub.state === 'trialing' && sub.trial_ends_at) {
    if (review) return review
    const endPassed = riyadhDay(sub.trial_ends_at) < today
    if (open && isFirstInvoice(sub, open)) {
      // A rejected transfer runs the trial past its end up to the invoice's due day: that is the day to name, never a past end.
      const left = daysLeft(endPassed && open.due_at ? open.due_at : sub.trial_ends_at)
      return base({ kind: 'trial_invoice', tone: left !== null && left <= 3 ? 'warning' : 'info', group: 'invoice', bodyKey: endPassed ? 'bodyAfterEnd' : 'body', end: sub.trial_ends_at, due: open.due_at, amount: open.total, invoice, actions: ['pay', 'invoice'] })
    }
    const left = daysLeft(sub.trial_ends_at)
    if (endPassed) return base({ kind: 'trial', tone: 'warning', group: 'trial', titleKey: 'titlePastEnd', bodyKey: 'pastEnd', end: sub.trial_ends_at, actions: invoices !== null ? ['contact'] : [] })
    // Within the last days of a trial whose invoices were read, no invoice means none is due now: promise nothing.
    const noInvoice = invoices !== null && left !== null && left <= FIRST_INVOICE_DAYS
    return base({ kind: 'trial', tone: left !== null && left <= 3 ? 'warning' : 'info', group: 'trial', bodyKey: noInvoice ? 'noInvoice' : 'invoiceSoon', end: sub.trial_ends_at, actions: noInvoice ? ['contact'] : [] })
  }
  if (sub.state === 'past_due') {
    if (review) return review
    const grace = sub.grace_ends_at ?? null
    const left = daysLeft(grace)
    const bodyKey = open && grace ? 'body' : grace ? 'bodyNoAmount' : open ? 'bodyNoGrace' : 'bodyPlain'
    return base({ kind: 'past_due', tone: left !== null && left <= 3 ? 'error' : 'warning', group: 'pastDue', bodyKey, end: grace, invoice, amount: open?.total ?? null, due: open?.due_at ?? null, actions: open ? ['pay', 'invoice'] : [] })
  }
  if (sub.state === 'suspended') {
    if (review) return review
    // Invoices nobody could read are not "no invoices": the stop is for non-payment, and who can pay is said.
    if (invoices === null) {
      const failed = input.unreadReason === 'failed'
      return base({ kind: 'stopped_unread', tone: 'error', group: 'stoppedUnread', bodyKey: failed ? 'failed' : 'forbidden', actions: failed ? ['export', 'retry'] : ['export'] })
    }
    if (!open) return base({ kind: 'stopped_none', tone: 'error', group: 'stoppedNoInvoice', actions: ['export', 'contact'] })
    const first = isFirstInvoice(sub, open)
    // The control plane says on which day it voids the first invoice; when it says none, nothing is said about voiding.
    const voidOn = first ? sub.first_invoice_void_on ?? null : null
    return base({
      kind: first ? 'stopped_first' : 'stopped', tone: 'error', group: first ? 'stoppedFirst' : 'stopped', bodyKey: first && !voidOn ? 'bodyNoVoid' : 'body',
      invoice, amount: open.total, due: open.due_at, voidOn, actions: ['pay', 'invoice', 'export'],
    })
  }
  if (sub.state === 'cancelled') return endedStanding(input.offer ?? null)
  return null
}

/** The end, and the way back from it: the new agreement to pay, the one on its way, or the sales team. */
function endedStanding(offer: Offer | null): Standing {
  const step = offer && customerFlowText(offer)
  const invoice = offer?.invoice_id ? { id: offer.invoice_id, order_id: offer.order_id } : null
  if (step === 'pay' && invoice) return base({ kind: 'ended', tone: 'info', group: 'ended', titleKey: 'titleOffer', bodyKey: 'bodyOffer', amount: offer!.amount, due: offer!.on, invoice, actions: ['pay', 'invoice', 'export'] })
  if (step === 'review') return base({ kind: 'ended', tone: 'info', group: 'ended', bodyKey: 'bodyReview', invoice, actions: [...(invoice ? ['invoice' as const] : []), 'export'] })
  if (step === 'preparing' || step === 'setup_delayed' || step === 'setup_overdue') return base({ kind: 'ended', tone: 'info', group: 'ended', bodyKey: 'bodyPreparing', actions: ['export'] })
  return base({ kind: 'ended', tone: 'neutral', group: 'ended', actions: ['contact', 'export'] })
}

/**
 * The unpaid invoice that stands in the way of cancelling the renewal: the control plane refuses a cancellation (409 `used_period_unpaid`) while the
 * customer owes for a period it already used, and says so on the subscription view.
 */
export function cancelBlockedBy(input: { sub: { used_period_unpaid?: boolean; cancellation?: unknown }; invoices: readonly StandingInvoice[] | null }): { id: string } | null {
  if (!input.sub.used_period_unpaid || input.sub.cancellation) return null
  const open = openSubscriptionInvoice(input.invoices)
  return open ? { id: open.id } : null
}

/**
 * The page header's «request a change» button next to the notice. A stopped or ended subscription has one primary action, the notice's: for non-payment
 * that is paying, so the request becomes secondary; where the notice itself sends the customer to sales (an ended subscription, a stop with nothing to pay)
 * the header button would say the same, so it goes.
 */
export function headerRequestButton(standing: Pick<Standing, 'kind'> | null): 'primary' | 'secondary' | 'hidden' {
  if (!standing) return 'primary'
  if (standing.kind === 'ended' || standing.kind === 'stopped_none') return 'hidden'
  return ['stopped_first', 'stopped', 'stopped_unread', 'used_period', 'past_due'].includes(standing.kind) ? 'secondary' : 'primary'
}
/** Whether the notice's contact-sales button is the page's primary action. */
export const contactIsPrimary = (standing: Pick<Standing, 'kind'>): boolean => standing.kind === 'ended' || standing.kind === 'stopped_none'

/** The subscription facts the banner's coverage by the page depends on (`NoticeSubscription` carries them). */
type CoveredSubscription = StandingSubscription & { transfer_under_review?: boolean; cancellation?: unknown; deletion?: unknown }
/**
 * Whether the subscription page's own notice shows what the shell banner `key` says. The page mutes a banner only then; a banner its page does not
 * show stays. The standing is judged with the invoices unread, as the shell does, so a state the page can only name by its invoices is still named.
 */
export function pageCoversBanner(key: string, input: { sub: CoveredSubscription; canDelete: boolean }): boolean {
  const { sub } = input
  if (key === 'cancellation_scheduled') return Boolean(sub.cancellation)
  if (key === 'workspace_deletion') return input.canDelete && Boolean(sub.deletion)
  const kind = subscriptionStanding({ sub, invoices: null, underReview: sub.transfer_under_review === true })?.kind
  if (!kind) return false
  if (key === 'payment_suspended') return ['stopped_unread', 'stopped_none', 'stopped', 'stopped_first', 'used_period', 'review'].includes(kind)
  if (key === 'subscription_ended') return kind === 'ended'
  if (key === 'payment_overdue') return kind === 'past_due' || kind === 'review'
  if (key === 'trial_ending') return kind === 'trial' || kind === 'trial_invoice' || kind === 'review'
  return false
}
