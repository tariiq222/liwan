import { dayBefore, riyadhDay, trialDaysRemaining } from './subscription'

/**
 * The one notice the shell may show: the subscription's, or a demo workspace's countdown. `selectNotice` is pure: the composable `useShellNotice` gathers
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
export type ShellNoticeKey = 'payment_suspended' | 'user_read_only' | 'payment_overdue' | 'trial_ending' | 'workspace_deletion' | 'cancellation_scheduled' | 'free_base_lock_pending' | 'demo_active'

/** Exactly the fields of the subscription view the rules read (declared here so this file imports no commercial contract). */
export interface NoticeSubscription {
  state: string
  trial_ends_at: string | null
  grace_ends_at: string | null
  cancellation?: { effective_on: string } | null
  pending_free_base_lock?: string | null
  /** The tenant's open workspace-deletion request: `confirmed` runs the withdrawal window, `due` is the final hold; `deleting` has stopped access. */
  deletion?: { state: string, due_at: string | null, hold_until: string | null } | null
  /** A receipt the sales team recorded for an open invoice waits for finance (read by the shell only while the subscription is overdue or suspended). */
  transfer_under_review?: boolean
}

export interface ShellNoticeInputs {
  now: Date
  /** `/me` `commercial.mode`; `non_saas` shows no subscription notice at all (R8). */
  commercialMode: 'saas' | 'non_saas' | null | undefined
  /** `/me` `platform.state`, taken as a string: `payment_suspended` is the tenant lock for an unpaid invoice. */
  platformState: string | null | undefined
  /** `/me` `read_only`: this user is read-only (for example above the seat limit). */
  userReadOnly: boolean
  /** The user derives `subscription.manage`; managers and vendor support alone see billing detail. */
  canManage: boolean
  /** The vendor support account: it is told the same facts as a manager, about the customer, and is offered nothing that changes them. */
  vendorSupport: boolean
  /** The subscription view, only ever loaded for a user who derives `subscription.read`. */
  subscription: NoticeSubscription | null
  /** Whether a dismissal of this notice is still in force. */
  isDismissed: (notice: ShellNotice) => boolean
  /** A demo workspace (`/me` `platform`): when it ends, and whether the open page belongs to an application it only shows. Null outside a demo. */
  demo: { expiresAt: string, readOnlyApplication: boolean } | null
}

export const NOTICE_DISMISS_HOURS = 24
/** The trial notice shows from this many days before the end. */
export const TRIAL_NOTICE_DAYS = 7
/** From this many days before the end (inclusive) the overdue notice can no longer be dismissed. */
export const OVERDUE_FINAL_DAYS = 3
/** From this many days before the end (inclusive) the trial notice can no longer be dismissed: the last day. */
export const TRIAL_FINAL_DAYS = 1
/** From this many minutes before the end (inclusive) the demo notice takes the warning tone. */
export const DEMO_WARNING_MINUTES = 120

/** The one text every tenant place shows while a recorded transfer waits for finance. */
const REVIEW_MESSAGE = 'subscription.bankTransfer.review.pending'
const PAY = { labelKey: 'subscription.notice.actions.pay', to: '/subscription' }
const CHOOSE_PLAN = { labelKey: 'subscription.notice.actions.choosePlan', to: '/subscription/change' }
const REVIEW_DELETION = { labelKey: 'subscription.notice.actions.reviewDeletion', to: '/subscription#delete-workspace' }
const RESUME = { labelKey: 'subscription.notice.actions.resume', to: '/subscription' }
const READ_SUBSCRIPTION = { labelKey: 'subscription.notice.actions.viewSubscription', to: '/subscription' }
const DAILY = { hours: NOTICE_DISMISS_HOURS }
const REQUEST_QUOTE = { labelKey: 'demo.notice.requestQuote', to: '/demo/quote' }

/** The dismissal id: the key, plus the band when the notice has one. */
export function noticeId(notice: Pick<ShellNotice, 'key' | 'level'>): string {
  return notice.level ? `${notice.key}:${notice.level}` : notice.key
}

/**
 * A confirmed deletion request shows until it is withdrawn: the dated warning during the window, the undismissable
 * final-hold warning once the window ended. `deleting` (access already stopped) and an unconfirmed request show nothing.
 */
function deletionNotice(deletion: NoticeSubscription['deletion']): ShellNotice | null {
  if (deletion?.state === 'confirmed' && deletion.due_at) {
    return {
      key: 'workspace_deletion', level: 'scheduled', severity: 'warning', action: REVIEW_DELETION, dismissible: DAILY,
      params: { date: riyadhDay(deletion.due_at) }, messageKey: 'subscription.notice.workspaceDeletion.scheduled',
    }
  }
  if (deletion?.state === 'due' && deletion.hold_until) {
    return {
      key: 'workspace_deletion', level: 'hold', severity: 'error', action: REVIEW_DELETION, dismissible: false,
      params: { date: riyadhDay(deletion.hold_until) }, messageKey: 'subscription.notice.workspaceDeletion.hold',
    }
  }
  return null
}

/** The time left as `HH:MM`, in whole minutes rounded up, so `00:00` appears only once the time is over. */
function demoNotice(demo: NonNullable<ShellNoticeInputs['demo']>, now: Date): ShellNotice {
  const minutes = Math.max(0, Math.ceil((Date.parse(demo.expiresAt) - now.getTime()) / 60_000))
  const time = [Math.floor(minutes / 60), minutes % 60].map(part => String(part).padStart(2, '0')).join(':')
  return {
    key: 'demo_active', severity: minutes <= DEMO_WARNING_MINUTES ? 'warning' : 'info', dismissible: false, action: REQUEST_QUOTE,
    params: { time }, messageKey: demo.readOnlyApplication ? 'demo.notice.activeReadOnly' : 'demo.notice.active',
  }
}

/**
 * Candidates in priority order (highest first). Implemented from today's inputs: every rule. Not produced yet:
 * the trial end for a plain member (waits for `/me` to carry the date) and the overdue grace date for a member
 * (same). A candidate whose input is missing is simply absent.
 */
function candidates(input: ShellNoticeInputs): ShellNotice[] {
  const { subscription: sub, canManage, vendorSupport, now } = input
  // A demo's countdown outranks everything, and it is not a subscription notice: `non_saas` shows it too.
  const list: ShellNotice[] = input.demo ? [demoNotice(input.demo, now)] : []
  if (input.commercialMode === 'non_saas') return list
  if (input.platformState === 'payment_suspended') {
    // While a recorded transfer waits for finance there is nothing to pay: the notice says so and offers no action.
    const review = input.subscription?.transfer_under_review === true
    list.push({
      key: 'payment_suspended', severity: 'error', params: {}, dismissible: false,
      messageKey: review ? REVIEW_MESSAGE : canManage ? 'subscription.notice.paymentSuspended.manager' : 'subscription.notice.paymentSuspended.member',
      ...(canManage && !review ? { action: PAY } : {}),
    })
  }
  if (input.userReadOnly) {
    list.push({ key: 'user_read_only', severity: 'warning', params: {}, dismissible: false, messageKey: 'subscription.notice.userReadOnly' })
  }
  if ((canManage || vendorSupport) && sub) {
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
    if (deletion) list.push(deletion)
    const trial = sub.state === 'trialing' ? trialDaysRemaining(sub.trial_ends_at, now) : null
    if (trial !== null && trial <= TRIAL_NOTICE_DAYS) {
      const final = trial <= TRIAL_FINAL_DAYS
      list.push({
        key: 'trial_ending', level: final ? 'final' : trial <= OVERDUE_FINAL_DAYS ? 'soon' : 'early', severity: final ? 'warning' : 'info', action: CHOOSE_PLAN,
        params: { days: trial }, messageKey: 'subscription.notice.trialEnding', dismissible: final ? false : DAILY,
      })
    }
    if (sub.cancellation) {
      list.push({
        key: 'cancellation_scheduled', severity: 'info', action: RESUME, dismissible: DAILY,
        // The effective day is the renewal day: the last paid day is the one before it, as the subscription page says.
        params: { date: dayBefore(sub.cancellation.effective_on) }, messageKey: 'subscription.notice.cancellationScheduled',
      })
    }
    if (sub.pending_free_base_lock) {
      list.push({
        key: 'free_base_lock_pending', severity: 'info', dismissible: DAILY, params: {}, action: CHOOSE_PLAN,
        messageKey: 'subscription.notice.freeBaseLockPending',
      })
    }
  }
  return list
}

const SUPPORT_MESSAGES: Record<Exclude<ShellNoticeKey, 'demo_active'>, string> = {
  payment_suspended: 'subscription.notice.support.paymentSuspended',
  user_read_only: 'subscription.notice.support.userReadOnly',
  payment_overdue: 'subscription.notice.support.paymentOverdue',
  trial_ending: 'subscription.notice.support.trialEnding',
  workspace_deletion: 'subscription.notice.support.workspaceDeletion',
  cancellation_scheduled: 'subscription.notice.support.cancellationScheduled',
  free_base_lock_pending: 'subscription.notice.support.freeBaseLockPending',
}

/**
 * The same fact as the vendor support account reads it: about the customer, with a link that only opens the subscription.
 * A demo's countdown keeps its words and loses its quote request: a demo has no subscription to open.
 */
function forSupport({ action: _action, ...fact }: ShellNotice): ShellNotice {
  if (fact.key === 'demo_active' || fact.messageKey === REVIEW_MESSAGE) return fact
  const message = SUPPORT_MESSAGES[fact.key]
  return {
    ...fact, messageKey: fact.key === 'workspace_deletion' ? `${message}.${fact.level}` : message,
    ...(fact.key === 'user_read_only' ? {} : { action: READ_SUBSCRIPTION }),
  }
}

/** The single notice to show, or null. A dismissed notice steps aside for the next one in priority order. */
export function selectNotice(input: ShellNoticeInputs): ShellNotice | null {
  const notice = candidates(input).find(candidate => !input.isDismissed(candidate)) ?? null
  return notice && input.vendorSupport ? forSupport(notice) : notice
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
