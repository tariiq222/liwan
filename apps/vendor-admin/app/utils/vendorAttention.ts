import type { AgreementLimit, AttentionItem, AttentionKind } from '@liwan/commercial-contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { agreementPath } from './vendorAgreements'
import { clientTab, CUSTOMER_TABS, type ClientTab } from './vendorClients'
import { formatBusinessDateTime } from './vendorTime'

/** One count of the overview status strip; `to` opens the list it counts. */
export type StatusStat = { id: string, label: string, value: number, to?: string }
export type AttentionLink = { path: string, query?: Record<string, string> }
export type AttentionPresentation = { to: AttentionLink | null, tone: StatusTone, icon: `i-lucide-${string}`, actionKey: string | null }

const DAY_MS = 86_400_000
/** The audit action the control plane writes for a paid payment the provider reported that nothing could settle. */
const PROVIDER_PAYMENT_REJECTED_ACTION = 'payment.form_payment_rejected'
const customerTab = (item: AttentionItem, tab: string): AttentionLink | null =>
  item.customer_id ? { path: `/customers/${item.customer_id}`, query: { tab } } : null
/** The agreement an item is about: the draft that waits, the one sent back, or the scheduled one the customer is above. */
const agreementPlace = (item: AttentionItem): AttentionLink | null =>
  item.customer_id && item.agreement_id ? { path: agreementPath(item.customer_id, item.agreement_id), query: { returnTo: '/overview' } } : customerTab(item, 'subscription')

/** Whole days between `since` and `now`; negative when `since` is ahead (a renewal still to come). */
export function daysBetween(since: string, now: Date): number {
  return Math.floor((now.getTime() - Date.parse(since)) / DAY_MS)
}

// The server dates renewals in the business zone (Asia/Riyadh, UTC+3 all year), so days are counted on that calendar.
const BUSINESS_UTC_OFFSET_MS = 3 * 3_600_000
const businessDay = (instant: number) => Math.floor((instant + BUSINESS_UTC_OFFSET_MS) / DAY_MS)

/** Calendar days until a renewal (0 on the day itself, or after it). */
export const daysUntil = (since: string, now: Date) => Math.max(0, businessDay(Date.parse(since)) - businessDay(now.getTime()))

/** Calendar days since a renewal date passed (0 on the day itself). */
export const daysSince = (since: string, now: Date) => Math.max(0, businessDay(now.getTime()) - businessDay(Date.parse(since)))

/** The precise page each kind of item is resolved on. */
export function attentionPresentation(item: AttentionItem): AttentionPresentation {
  const action = (kind: AttentionKind) => `vendor.today.actions.${kind}`
  switch (item.kind) {
    case 'past_due':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'destructive', icon: 'i-lucide-alarm-clock', actionKey: action(item.kind) }
    case 'refund_rejected':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'destructive', icon: 'i-lucide-undo-2', actionKey: action(item.kind) }
    case 'refund_not_sent':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'destructive', icon: 'i-lucide-undo-2', actionKey: action(item.kind) }
    case 'refund_unrecorded':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'destructive', icon: 'i-lucide-undo-2', actionKey: action(item.kind) }
    case 'refund_partial':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'warning', icon: 'i-lucide-undo-2', actionKey: action(item.kind) }
    case 'bank_transfer_claimed':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'warning', icon: 'i-lucide-landmark', actionKey: action(item.kind) }
    case 'transfer_review_pending':
      return { to: item.invoice_id ? { path: `/invoices/${item.invoice_id}` } : customerTab(item, 'invoices'), tone: 'warning', icon: 'i-lucide-file-check', actionKey: action(item.kind) }
    case 'billing_blocked':
      return { to: customerTab(item, 'subscription'), tone: 'destructive', icon: 'i-lucide-credit-card', actionKey: action(item.kind) }
    case 'agreement_approval':
      return { to: agreementPlace(item), tone: 'warning', icon: 'i-lucide-handshake', actionKey: action(item.kind) }
    case 'agreement_returned':
      return { to: agreementPlace(item), tone: 'warning', icon: 'i-lucide-undo-2', actionKey: action(item.kind) }
    case 'agreement_above_usage':
      return { to: agreementPlace(item), tone: 'warning', icon: 'i-lucide-gauge', actionKey: action(item.kind) }
    case 'agreement_deferred':
      return { to: agreementPlace(item), tone: 'warning', icon: 'i-lucide-calendar-x', actionKey: action(item.kind) }
    case 'agreement_ending':
      // The next agreement starts from the subscription, so it opens there rather than on the one that ends.
      return { to: customerTab(item, 'subscription'), tone: 'warning', icon: 'i-lucide-calendar-clock', actionKey: action(item.kind) }
    case 'trial_end_overdue':
      return { to: customerTab(item, 'subscription'), tone: 'destructive', icon: 'i-lucide-timer-off', actionKey: action(item.kind) }
    case 'renewal_failed':
      return { to: customerTab(item, 'subscription'), tone: 'destructive', icon: 'i-lucide-refresh-cw-off', actionKey: action(item.kind) }
    case 'suspension_undelivered':
      return { to: customerTab(item, 'subscription'), tone: 'info', icon: 'i-lucide-gauge', actionKey: action(item.kind) }
    case 'resume_undelivered':
      return { to: customerTab(item, 'subscription'), tone: 'warning', icon: 'i-lucide-gauge', actionKey: action(item.kind) }
    case 'stalled_activation':
      return { to: customerTab(item, 'workspace'), tone: 'destructive', icon: 'i-lucide-hourglass', actionKey: action(item.kind) }
    case 'setup_delayed':
      return { to: customerTab(item, 'subscription'), tone: 'destructive', icon: 'i-lucide-hourglass', actionKey: action(item.kind) }
    case 'onboarding_needs_intervention':
      return { to: customerTab(item, 'workspace'), tone: 'destructive', icon: 'i-lucide-shield-alert', actionKey: action(item.kind) }
    case 'invitation_failed':
      return { to: customerTab(item, 'workspace'), tone: 'destructive', icon: 'i-lucide-mail-x', actionKey: action(item.kind) }
    case 'notice_failed':
      return { to: customerTab(item, 'subscription'), tone: 'warning', icon: 'i-lucide-mail-warning', actionKey: action(item.kind) }
    case 'alert_failed':
      // Read only: the alert itself named the page and could not be delivered, so there is nothing the list opens.
      return { to: null, tone: 'destructive', icon: 'i-lucide-mail-x', actionKey: null }
    case 'operation_failed':
      return { to: item.operation_id ? { path: `/operations/${item.operation_id}`, query: { source: 'legacy', returnTo: '/overview' } } : null, tone: 'destructive', icon: 'i-lucide-circle-alert', actionKey: action(item.kind) }
    case 'shared_operation_failed':
      return { to: item.operation_id ? { path: `/operations/${item.operation_id}`, query: { source: 'shared', returnTo: '/overview' } } : null, tone: 'destructive', icon: 'i-lucide-circle-alert', actionKey: action(item.kind) }
    case 'setup_required':
      return { to: customerTab(item, 'subscription'), tone: 'warning', icon: 'i-lucide-wrench', actionKey: action(item.kind) }
    case 'tenant_deletion_due':
      return { to: customerTab(item, 'subscription'), tone: 'destructive', icon: 'i-lucide-trash-2', actionKey: action(item.kind) }
    case 'tenant_deletion_stuck':
      return { to: customerTab(item, 'subscription'), tone: 'destructive', icon: 'i-lucide-octagon-alert', actionKey: action(item.kind) }
    case 'form_payment_review':
      // A payment no customer is shown to have made has no invoice to open; the audit log is where the provider's rejected payments are recorded.
      return item.customer_id
        ? { to: customerTab(item, 'invoices'), tone: 'destructive', icon: 'i-lucide-credit-card', actionKey: action(item.kind) }
        : { to: { path: '/audit', query: { action: PROVIDER_PAYMENT_REJECTED_ACTION } }, tone: 'destructive', icon: 'i-lucide-credit-card', actionKey: `${action(item.kind)}_provider` }
    case 'service_down':
      // Read only: a service that is down has no page of its own to open.
      return { to: null, tone: 'destructive', icon: 'i-lucide-server-off', actionKey: null }
    case 'renewal_missed':
      return { to: customerTab(item, 'subscription'), tone: 'warning', icon: 'i-lucide-calendar-x', actionKey: action(item.kind) }
    case 'renewal_soon':
      return { to: customerTab(item, 'subscription'), tone: 'info', icon: 'i-lucide-calendar-clock', actionKey: action(item.kind) }
  }
}

/** The tab of the customer page an item is resolved on (null when it opens nothing): the customer page shows the item at the top of that tab. */
export function attentionTab(item: AttentionItem): ClientTab | null {
  const to = attentionPresentation(item).to
  if (!to) return null
  if (to.path.startsWith('/invoices/')) return 'invoices'
  if (to.path.startsWith('/operations/')) return 'operations'
  if (to.path.includes('/agreements/')) return 'subscription'
  return clientTab(to.query?.tab, CUSTOMER_TABS)
}

/** The usage could not be read on the renewal day nor the day after it. */
const USAGE_UNREADABLE = 'usage_unavailable'
/** The refusal of a workspace that is above a limit it does not name. */
const ABOVE_LIMIT = 'downgrade_below_usage'
/** The limit a customer exceeds of a scheduled agreement, read from its `<limit key> <used>/<agreed>`; null when it reads otherwise. */
export type ExceededLimit = Pick<AgreementLimit, 'key' | 'used' | 'agreed'>
function exceededLimit(detail: string | null): ExceededLimit | null {
  const match = /^(\S+) (\d+)\/(\d+)$/.exec(detail ?? '')
  return match ? { key: match[1]!, used: Number(match[2]), agreed: Number(match[3]) } : null
}

const FAILED_FULFILLMENT = ['failed', 'needs_intervention']

/** The sentence key and its day count for one item; the page translates it. */
export function attentionMessage(item: AttentionItem, now: Date): { key: string, days: number | null, operation: string | null, limit?: ExceededLimit } {
  switch (item.kind) {
    case 'past_due': return { key: 'past_due', days: Math.max(0, daysBetween(item.since, now)), operation: null }
    case 'refund_rejected': return { key: 'refund_rejected', days: null, operation: item.detail }
    case 'refund_not_sent': return { key: 'refund_not_sent', days: null, operation: item.detail }
    case 'refund_unrecorded': return { key: 'refund_unrecorded', days: null, operation: null }
    case 'refund_partial': return { key: 'refund_partial', days: null, operation: null }
    case 'bank_transfer_claimed': return { key: 'bank_transfer_claimed', days: null, operation: item.detail }
    case 'transfer_review_pending': return { key: 'transfer_review_pending', days: null, operation: item.detail }
    case 'billing_blocked': return { key: 'billing_blocked', days: Math.max(0, daysBetween(item.since, now)), operation: null }
    case 'agreement_approval': return { key: 'agreement_approval', days: null, operation: null }
    case 'agreement_returned': return { key: 'agreement_returned', days: daysSince(item.since, now), operation: null }
    case 'agreement_above_usage': {
      const limit = exceededLimit(item.detail)
      return { key: limit ? 'agreement_above_usage' : 'agreement_above_usage_unknown', days: null, operation: null, ...(limit ? { limit } : {}) }
    }
    case 'agreement_deferred': {
      const limit = exceededLimit(item.detail)
      if (limit) return { key: 'agreement_deferred', days: null, operation: null, limit }
      if (item.detail === USAGE_UNREADABLE) return { key: 'agreement_deferred_unreadable', days: null, operation: null }
      return item.detail === null || item.detail === ABOVE_LIMIT ? { key: 'agreement_deferred_unknown', days: null, operation: null } : { key: 'agreement_deferred_refused', days: null, operation: item.detail }
    }
    case 'agreement_ending': {
      const left = businessDay(Date.parse(item.since)) - businessDay(now.getTime())
      return left > 0 ? { key: 'agreement_ending', days: left, operation: null } : { key: 'agreement_ended', days: -left, operation: null }
    }
    case 'trial_end_overdue': return { key: 'trial_end_overdue', days: Math.max(0, daysBetween(item.since, now)), operation: null }
    case 'renewal_failed': return { key: 'renewal_failed', days: null, operation: item.detail }
    case 'suspension_undelivered': return { key: 'suspension_undelivered', days: null, operation: item.detail }
    case 'resume_undelivered': return { key: 'resume_undelivered', days: null, operation: item.detail }
    case 'stalled_activation':
      return FAILED_FULFILLMENT.includes(item.detail ?? '')
        ? { key: 'stalled_failed', days: null, operation: null }
        : { key: 'stalled_waiting', days: Math.max(0, daysBetween(item.since, now)), operation: null }
    // The day and hour the money goes back by itself, or none once that passed with a setup that may have written.
    case 'setup_delayed': return item.detail ? { key: 'setup_delayed', days: null, operation: formatBusinessDateTime(item.detail) } : { key: 'setup_delayed_held', days: null, operation: null }
    case 'onboarding_needs_intervention': return { key: 'onboarding_needs_intervention', days: null, operation: item.detail }
    case 'invitation_failed': return { key: 'invitation_failed', days: null, operation: null }
    case 'notice_failed': return { key: 'notice_failed', days: null, operation: item.detail }
    case 'alert_failed': return { key: 'alert_failed', days: null, operation: item.detail }
    case 'operation_failed': return { key: 'operation_failed', days: null, operation: item.detail }
    case 'shared_operation_failed': return { key: 'shared_operation_failed', days: null, operation: item.detail }
    case 'setup_required': return { key: 'setup_required', days: null, operation: null }
    case 'tenant_deletion_due': return { key: 'tenant_deletion_due', days: null, operation: null }
    case 'tenant_deletion_stuck': return { key: 'tenant_deletion_stuck', days: null, operation: item.detail }
    case 'form_payment_review': return { key: 'form_payment_review', days: null, operation: item.detail }
    case 'service_down': return { key: item.detail === 'unavailable' ? 'service_unavailable' : 'service_stale', days: null, operation: null }
    case 'renewal_missed': return { key: 'renewal_missed', days: daysSince(item.since, now), operation: null }
    case 'renewal_soon': return { key: 'renewal_soon', days: daysUntil(item.since, now), operation: null }
  }
}
