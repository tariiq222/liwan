import { lastServiceDay, riyadhDay, trialDaysRemaining } from './subscription'
import { pageCoversBanner } from './subscriptionStanding'

/**
 * The one subscription notice the shell may show. `selectNotice` is pure: the composable `useShellNotice` gathers
 * the inputs, a layout renders the result. Dates in `params` are ISO calendar days; the renderer formats them.
 */
export type ShellNoticeSeverity = 'info' | 'warning' | 'error'
export interface ShellNotice {
  key: ShellNoticeKey
  /** An escalation band inside one key (the trial notice gets sharper as the end nears); a dismissal covers one band only. */
  level?: string
  severity: ShellNoticeSeverity
  messageKey: string
  params: Record<string, string | number>
  action?: { labelKey: string, to: string }
  /** `false` cannot be dismissed; `{ hours }` hides this notice (and band) that long. */
  dismissible: false | { hours: number }
}
export type ShellNoticeKey = 'payment_suspended' | 'user_read_only' | 'payment_overdue' | 'trial_ending' | 'workspace_deletion' | 'cancellation_scheduled' | 'subscription_ended'

/** Exactly the fields of the subscription view the rules read (declared here so this file imports no commercial contract). */
export interface NoticeSubscription {
  state: string
  trial_ends_at: string | null
  grace_ends_at: string | null
  cancellation?: { effective_on: string } | null
  /** The tenant's open workspace-deletion request: `confirmed` runs the withdrawal window, `due` is the final hold; `deleting` has stopped access. */
  deletion?: { state: string, due_at: string | null, hold_until: string | null } | null
  /** A receipt the sales team recorded for an open invoice waits for finance (read by the shell while the subscription is trialing, overdue or suspended, or an ended one has an agreement to pay). */
  transfer_under_review?: boolean
  /** Whether an unpaid subscription invoice is open, read by the shell with the review (billing readers only); undefined when it could not be read. */
  has_open_invoice?: boolean
  /** The open order: an ended subscription's unpaid one is the new agreement it can come back with. */
  pending_order?: { payment_state: string } | null
  /** The due day of the first invoice after a trial, when a rejected transfer moved it past the trial end. */
  first_invoice_due_at?: string | null
  used_period_unpaid?: boolean
  first_invoice_void_on?: string | null
}

export interface ShellNoticeInputs {
  now: Date
  /** `/me` `commercial.mode`; `non_saas` shows no subscription notice at all (R8). */
  commercialMode: 'saas' | 'non_saas' | null | undefined
  /** `/me` `platform.state`, taken as a string: `payment_suspended` is the tenant lock for an unpaid invoice. */
  platformState: string | null | undefined
  /** `/me` `read_only`: this user is read-only (for example above the seat limit). */
  userReadOnly: boolean
  /** The user derives `subscription.manage`; managers alone see billing detail. */
  canManage: boolean
  /** The subscription view, only ever loaded for a user who derives `subscription.read`. */
  subscription: NoticeSubscription | null
  /** Whether a dismissal of this notice is still in force. */
  isDismissed: (notice: ShellNotice) => boolean
  /** The page is under `/subscription`: it shows the same standing in its own notice, so the banner steps aside for exactly what that notice says (`pageCoversBanner`). */
  onSubscriptionPage?: boolean
  /** The reader holds `tenant.delete`: the page shows them the deletion panel, with its date and the withdraw button. */
  canDelete?: boolean
}

export const NOTICE_DISMISS_HOURS = 24
/** The trial notice shows from this many days before the end. */
export const TRIAL_NOTICE_DAYS = 7
/** From this many days before the end (inclusive) the overdue notice can no longer be dismissed. */
export const OVERDUE_FINAL_DAYS = 3
/** From this many days before the end (inclusive) the trial notice can no longer be dismissed: the last day. */
export const TRIAL_FINAL_DAYS = 1

/** The one text every tenant place shows while a recorded transfer waits for finance. */
const REVIEW_MESSAGE = 'subscription.bankTransfer.review.pending'
const PAY = { labelKey: 'subscription.notice.actions.pay', to: '/subscription' }
const REQUEST_ACCESS = { labelKey: 'subscription.notice.actions.requestAccess', to: '/subscription/requests/new' }
const OPEN_SUBSCRIPTION = { labelKey: 'subscription.notice.actions.openSubscription', to: '/subscription' }
const REVIEW_DELETION = { labelKey: 'subscription.notice.actions.reviewDeletion', to: '/subscription#delete-workspace' }
const RESUME = { labelKey: 'subscription.notice.actions.resume', to: '/subscription' }
const DAILY = { hours: NOTICE_DISMISS_HOURS }

/** The dismissal id: the key, plus the band when the notice has one. */
export function noticeId(notice: Pick<ShellNotice, 'key' | 'level'>): string {
  return notice.level ? `${notice.key}:${notice.level}` : notice.key
}

/**
 * A confirmed deletion request shows until it is withdrawn: the dated warning during the window, the undismissable
 * final-hold warning once the window ended. `deleting` (access already stopped) and an unconfirmed request show nothing.
 */
/** A deletion is named by the last day the workspace works, as its agreement card names it. */
function deletionNotice(deletion: NoticeSubscription['deletion']): ShellNotice | null {
  if (deletion?.state === 'confirmed' && deletion.due_at) {
    return {
      key: 'workspace_deletion', level: 'scheduled', severity: 'warning', action: REVIEW_DELETION, dismissible: DAILY,
      params: { date: lastServiceDay(deletion.due_at) }, messageKey: 'subscription.notice.workspaceDeletion.scheduled',
    }
  }
  if (deletion?.state === 'due' && deletion.hold_until) {
    return {
      key: 'workspace_deletion', level: 'hold', severity: 'error', action: REVIEW_DELETION, dismissible: false,
      params: { date: lastServiceDay(deletion.hold_until) }, messageKey: 'subscription.notice.workspaceDeletion.hold',
    }
  }
  return null
}

/**
 * Candidates in priority order (highest first). Implemented from today's inputs: every rule. Not produced yet:
 * the trial end for a plain member (waits for `/me` to carry the date) and the overdue grace date for a member
 * (same). A candidate whose input is missing is simply absent.
 */
function candidates(input: ShellNoticeInputs): ShellNotice[] {
  const { subscription: sub, canManage, now } = input
  const list: ShellNotice[] = []
  if (input.platformState === 'payment_suspended' && sub?.state === 'cancelled') {
    // An ended subscription owes nothing: the way back is the new agreement it was offered, else the sales team. Odoo holds one read-only state for it and for non-payment.
    // A workspace scheduled for deletion takes no payment, so nothing is offered until the request is withdrawn.
    const offered = sub.pending_order?.payment_state === 'awaiting_payment' && !deletionNotice(sub.deletion)
    const review = offered && sub.transfer_under_review === true
    list.push({
      key: 'subscription_ended', severity: 'error', params: {}, dismissible: false,
      messageKey: review ? REVIEW_MESSAGE : `subscription.notice.ended.${offered ? 'offer.' : ''}${canManage ? 'manager' : 'member'}`,
      ...(canManage && !review ? { action: offered ? PAY : REQUEST_ACCESS } : {}),
    })
  } else if (input.platformState === 'payment_suspended') {
    // While a recorded transfer waits for finance there is nothing to pay: the notice says so and offers no action.
    const review = input.subscription?.transfer_under_review === true
    // With no invoice open there is nothing to pay: the notice never says "unpaid invoice, pay now" then, and sends the manager to sales.
    const noInvoice = !review && input.subscription?.has_open_invoice === false
    list.push({
      key: 'payment_suspended', severity: 'error', params: {}, dismissible: false,
      messageKey: review ? REVIEW_MESSAGE : noInvoice ? `subscription.notice.paymentSuspended.noInvoice.${canManage ? 'manager' : 'member'}` : canManage ? 'subscription.notice.paymentSuspended.manager' : 'subscription.notice.paymentSuspended.member',
      ...(canManage && !review ? { action: noInvoice ? REQUEST_ACCESS : PAY } : {}),
    })
  }
  if (input.userReadOnly) {
    list.push({ key: 'user_read_only', severity: 'warning', params: {}, dismissible: false, messageKey: 'subscription.notice.userReadOnly' })
  }
  if (canManage && sub) {
    const grace = sub.state === 'past_due' ? trialDaysRemaining(sub.grace_ends_at, now) : null
    if (grace !== null) {
      const final = grace <= OVERDUE_FINAL_DAYS
      const review = sub.transfer_under_review === true
      list.push({
        key: 'payment_overdue', level: final ? 'final' : 'early', severity: final ? 'error' : 'warning', ...(review ? {} : { action: PAY }),
        params: { date: sub.grace_ends_at!.slice(0, 10), days: grace }, messageKey: review ? REVIEW_MESSAGE : 'subscription.notice.paymentOverdue',
        dismissible: final ? false : DAILY,
      })
    }
    const deletion = deletionNotice(sub.deletion)
    if (deletion) {
      // Losing all data on a date is the heavier fact: on a stopped or ended account the banner leads with it, and the page it leads to withdraws it.
      if (sub.state === 'suspended' || sub.state === 'cancelled') list.unshift(deletion)
      else list.push(deletion)
    }
    // While finance reviews a transfer of the first invoice there is nothing to warn about: the account does not become read-only on it.
    // A rejected transfer runs the trial past its end up to the invoice's due day: that day is the one to count to, and a past end is never "today".
    const dueLater = sub.first_invoice_due_at && sub.trial_ends_at && riyadhDay(sub.first_invoice_due_at) > riyadhDay(sub.trial_ends_at) ? sub.first_invoice_due_at : null
    const effectiveEnd = dueLater ?? sub.trial_ends_at
    const trial = sub.state === 'trialing' && sub.transfer_under_review !== true && effectiveEnd && riyadhDay(effectiveEnd) >= riyadhDay(now.toISOString()) ? trialDaysRemaining(effectiveEnd, now) : null
    if (trial !== null && trial <= TRIAL_NOTICE_DAYS) {
      const final = trial <= TRIAL_FINAL_DAYS
      list.push({
        key: 'trial_ending', level: final ? 'final' : trial <= OVERDUE_FINAL_DAYS ? 'soon' : 'early', severity: final ? 'warning' : 'info', action: OPEN_SUBSCRIPTION,
        params: { days: trial }, messageKey: dueLater ? 'subscription.notice.trialPayBy' : 'subscription.notice.trialEnding', dismissible: final ? false : DAILY,
      })
    }
    if (sub.cancellation) {
      list.push({
        key: 'cancellation_scheduled', severity: 'info', action: RESUME, dismissible: DAILY,
        // The effective day is the renewal day: the last paid day is the one before it, as the subscription page says.
        params: { date: lastServiceDay(sub.cancellation.effective_on) }, messageKey: 'subscription.notice.cancellationScheduled',
      })
    }
  }
  return list
}

/** The single notice to show, or null. A dismissed notice steps aside for the next one in priority order. */
export function selectNotice(input: ShellNoticeInputs): ShellNotice | null {
  if (input.commercialMode === 'non_saas') return null
  const { subscription, onSubscriptionPage, canDelete = false } = input
  const mutedByPage = (notice: ShellNotice) => Boolean(onSubscriptionPage && subscription && pageCoversBanner(notice.key, { sub: subscription, canDelete }))
  return candidates(input).find(notice => !mutedByPage(notice) && !input.isDismissed(notice)) ?? null
}

const STORAGE_PREFIX = 'liwan:shell-notice:'

/** The browser's local storage, or null on the server or when the browser blocks it. */
export function noticeStorage(): Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage
  } catch {
    return null
  }
}

/** Whether a stored dismissal of `notice` is still in force at `now`. Never throws; no storage means not dismissed. */
export function isNoticeDismissed(storage: ReturnType<typeof noticeStorage>, notice: ShellNotice, now: Date): boolean {
  if (!notice.dismissible) return false
  try {
    const until = Number(storage?.getItem(STORAGE_PREFIX + noticeId(notice)))
    return Number.isFinite(until) && until > now.getTime()
  } catch {
    return false
  }
}

/** Records the dismissal of `notice` for its own hours. A blocked or full storage drops it silently. */
export function dismissNotice(storage: ReturnType<typeof noticeStorage>, notice: ShellNotice, now: Date): void {
  if (!notice.dismissible) return
  try {
    storage?.setItem(STORAGE_PREFIX + noticeId(notice), String(now.getTime() + notice.dismissible.hours * 3_600_000))
  } catch {
    // The notice simply shows again on the next visit.
  }
}
