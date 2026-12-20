import { describe, expect, it } from 'vitest'
import type { AttentionItem } from '@liwan/commercial-contracts'
import ar from '../../../i18n/locales/ar/vendor.json'
import en from '../../../i18n/locales/en/vendor.json'
import { attentionMessage, attentionPresentation, attentionTab, daysSince, daysUntil } from '../vendorAttention'

const now = new Date('2026-10-16T12:00:00Z')
const item = (o: Partial<AttentionItem>): AttentionItem => ({ kind: 'setup_required', customer_id: 'c1', tenant_id: null, operation_id: null, invoice_id: null, agreement_id: null, name: 'شركة س', since: '2026-10-04T12:00:00Z', detail: null, ...o })

describe('attentionTab', () => {
  it('names the customer tab an item is resolved on', () => {
    expect(attentionTab(item({ kind: 'billing_blocked' }))).toBe('subscription')
    expect(attentionTab(item({ kind: 'renewal_failed' }))).toBe('subscription')
    expect(attentionTab(item({ kind: 'stalled_activation' }))).toBe('workspace')
    expect(attentionTab(item({ kind: 'past_due', invoice_id: 'i1' }))).toBe('invoices')
    expect(attentionTab(item({ kind: 'past_due' }))).toBe('invoices')
    expect(attentionTab(item({ kind: 'operation_failed', operation_id: 'o1' }))).toBe('operations')
    expect(attentionTab(item({ kind: 'shared_operation_failed', operation_id: 'o1' }))).toBe('operations')
    expect(attentionTab(item({ kind: 'operation_failed', operation_id: null }))).toBeNull()
  })
})

describe('attentionPresentation', () => {
  it('opens the exact place for every kind', () => {
    expect(attentionPresentation(item({ kind: 'past_due', invoice_id: 'i1' })).to).toEqual({ path: '/invoices/i1' })
    expect(attentionPresentation(item({ kind: 'past_due' })).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'refund_rejected', invoice_id: 'i9' })).to).toEqual({ path: '/invoices/i9' })
    expect(attentionPresentation(item({ kind: 'refund_rejected' })).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'refund_not_sent', invoice_id: 'i9' })).to).toEqual({ path: '/invoices/i9' })
    expect(attentionPresentation(item({ kind: 'suspension_undelivered' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'resume_undelivered' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'billing_blocked' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'stalled_activation' })).to).toEqual({ path: '/customers/c1', query: { tab: 'workspace' } })
    expect(attentionPresentation(item({ kind: 'invitation_failed' })).to).toEqual({ path: '/customers/c1', query: { tab: 'workspace' } })
    expect(attentionPresentation(item({ kind: 'bank_transfer_claimed', invoice_id: 'i7' })).to).toEqual({ path: '/invoices/i7' })
    expect(attentionPresentation(item({ kind: 'bank_transfer_claimed' })).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'transfer_review_pending', invoice_id: 'i7' })).to).toEqual({ path: '/invoices/i7' })
    expect(attentionPresentation(item({ kind: 'transfer_review_pending' })).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'notice_failed' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'setup_required' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'renewal_soon' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'tenant_deletion_due' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'tenant_deletion_stuck' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'renewal_missed' })).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'operation_failed', customer_id: null, operation_id: 'o1' })).to).toEqual({ path: '/operations/o1', query: { source: 'legacy', returnTo: '/overview' } })
  })
  it('words a due deletion request as its own kind and needs the owner (destructive tone)', () => {
    expect(attentionPresentation(item({ kind: 'tenant_deletion_due' }))).toMatchObject({ tone: 'destructive', actionKey: 'vendor.today.actions.tenant_deletion_due' })
    expect(attentionMessage(item({ kind: 'tenant_deletion_due' }), now)).toEqual({ key: 'tenant_deletion_due', days: null, operation: null })
  })
  it('words a stuck deletion with the machine code and needs the owner (destructive tone)', () => {
    expect(attentionPresentation(item({ kind: 'tenant_deletion_stuck' }))).toMatchObject({ tone: 'destructive', actionKey: 'vendor.today.actions.tenant_deletion_stuck' })
    expect(attentionMessage(item({ kind: 'tenant_deletion_stuck', detail: 'offsite_not_empty' }), now)).toEqual({ key: 'tenant_deletion_stuck', days: null, operation: 'offsite_not_empty' })
    expect(attentionPresentation(item({ kind: 'tenant_deletion_stuck', customer_id: null })).to).toBeNull()
  })
  it('opens the workspace of a quarantined onboarding, worded with the stored reason', () => {
    expect(attentionPresentation(item({ kind: 'onboarding_needs_intervention' }))).toMatchObject({ to: { path: '/customers/c1', query: { tab: 'workspace' } }, tone: 'destructive', actionKey: 'vendor.today.actions.onboarding_needs_intervention' })
    expect(attentionMessage(item({ kind: 'onboarding_needs_intervention', detail: 'readiness_recheck_failed' }), now)).toEqual({ key: 'onboarding_needs_intervention', days: null, operation: 'readiness_recheck_failed' })
  })
  it('sends a card payment that needs checking to the customer\'s invoices with the machine reason', () => {
    expect(attentionPresentation(item({ kind: 'form_payment_review' }))).toMatchObject({ to: { path: '/customers/c1', query: { tab: 'invoices' } }, tone: 'destructive', actionKey: 'vendor.today.actions.form_payment_review' })
    expect(attentionMessage(item({ kind: 'form_payment_review', detail: 'amount_mismatch' }), now)).toEqual({ key: 'form_payment_review', days: null, operation: 'amount_mismatch' })
  })
  it('sends a provider payment no customer made to the audit log of rejected payments, worded for it', () => {
    expect(attentionPresentation(item({ kind: 'form_payment_review', customer_id: null }))).toMatchObject({ to: { path: '/audit', query: { action: 'payment.form_payment_rejected' } }, actionKey: 'vendor.today.actions.form_payment_review_provider' })
  })
  it('opens nothing for a service that is down, and words each state', () => {
    const down = (detail: string) => item({ kind: 'service_down', customer_id: null, name: 'shared_worker', detail })
    expect(attentionPresentation(down('stale'))).toMatchObject({ to: null, tone: 'destructive', actionKey: null })
    expect(attentionTab(down('stale'))).toBeNull()
    expect(attentionMessage(down('stale'), now)).toEqual({ key: 'service_stale', days: null, operation: null })
    expect(attentionMessage(down('unavailable'), now)).toEqual({ key: 'service_unavailable', days: null, operation: null })
  })
  it('words a resume that did not reach the workspace as its own kind', () => {
    expect(attentionMessage(item({ kind: 'resume_undelivered', detail: '5' }), now)).toEqual({ key: 'resume_undelivered', days: null, operation: '5' })
  })
  it('words an owner alert that gave up with its kind and the channel error, and opens nothing', () => {
    const gave = item({ kind: 'alert_failed', detail: 'workspace_late: telegram: telegram_http_502' })
    expect(attentionPresentation(gave)).toMatchObject({ to: null, tone: 'destructive', actionKey: null })
    expect(attentionTab(gave)).toBeNull()
    expect(attentionMessage(gave, now)).toEqual({ key: 'alert_failed', days: null, operation: 'workspace_late: telegram: telegram_http_502' })
  })
  it('links nowhere rather than to a guessed page when the record is missing', () => {
    expect(attentionPresentation(item({ kind: 'setup_required', customer_id: null })).to).toBeNull()
    expect(attentionPresentation(item({ kind: 'operation_failed', operation_id: null })).to).toBeNull()
    expect(attentionPresentation(item({ kind: 'shared_operation_failed', customer_id: null, operation_id: 'o1' })).to).toEqual({ path: '/operations/o1', query: { source: 'shared', returnTo: '/overview' } })
  })
})

describe('agreements that need attention', () => {
  it('opens the very draft that waits for the owner', () => {
    const waiting = item({ kind: 'agreement_approval', agreement_id: 'a1' })
    expect(attentionPresentation(waiting)).toMatchObject({ to: { path: '/customers/c1/agreements/a1', query: { returnTo: '/overview' } }, actionKey: 'vendor.today.actions.agreement_approval' })
    expect(attentionTab(waiting)).toBe('subscription')
    expect(attentionMessage(waiting, now)).toEqual({ key: 'agreement_approval', days: null, operation: null })
  })
  it('says which limit a deferred agreement no longer fits, and opens that agreement', () => {
    const deferred = item({ kind: 'agreement_deferred', agreement_id: 'a2', detail: 'users.limit 12/5' })
    expect(attentionPresentation(deferred).to).toEqual({ path: '/customers/c1/agreements/a2', query: { returnTo: '/overview' } })
    expect(attentionTab(deferred)).toBe('subscription')
    expect(attentionMessage(deferred, now)).toMatchObject({ key: 'agreement_deferred', limit: { key: 'users.limit', used: 12, agreed: 5 } })
    expect(attentionMessage(item({ kind: 'agreement_deferred', detail: 'calls.limit 3/1' }), now).limit).toEqual({ key: 'calls.limit', used: 3, agreed: 1 })
    for (const detail of [null, 'downgrade_below_usage']) expect(attentionMessage(item({ kind: 'agreement_deferred', detail }), now)).toEqual({ key: 'agreement_deferred_unknown', days: null, operation: null })
    expect(attentionMessage(item({ kind: 'agreement_deferred', detail: 'usage_unavailable' }), now)).toEqual({ key: 'agreement_deferred_unreadable', days: null, operation: null })
    expect(attentionMessage(item({ kind: 'agreement_deferred', detail: 'tenant_binding_mismatch' }), now)).toEqual({ key: 'agreement_deferred_refused', days: null, operation: 'tenant_binding_mismatch' })
  })
  it('tells sales what was sent back and since when, and what a scheduled agreement is exceeded by before its day', () => {
    const returned = item({ kind: 'agreement_returned', agreement_id: 'a4', since: '2026-10-12T21:00:00Z' })
    expect(attentionPresentation(returned)).toMatchObject({ to: { path: '/customers/c1/agreements/a4' }, actionKey: 'vendor.today.actions.agreement_returned' })
    expect(attentionMessage(returned, now)).toEqual({ key: 'agreement_returned', days: 3, operation: null })
    const above = item({ kind: 'agreement_above_usage', agreement_id: 'a5', detail: 'storage.limit_mb 20480/10240' })
    expect(attentionPresentation(above).to).toMatchObject({ path: '/customers/c1/agreements/a5' })
    expect(attentionMessage(above, now)).toMatchObject({ key: 'agreement_above_usage', limit: { used: 20480, agreed: 10240 } })
    expect(attentionMessage({ ...above, detail: null }, now)).toEqual({ key: 'agreement_above_usage_unknown', days: null, operation: null })
    for (const messages of [ar, en]) expect(messages.vendor.today.kinds.agreement_above_usage_unknown).toBeTruthy()
  })
  it('opens the invoice of a payment that was given back in part', () => {
    const partial = item({ kind: 'refund_partial', invoice_id: 'i1' })
    expect(attentionMessage(partial, now)).toEqual({ key: 'refund_partial', days: null, operation: null })
    expect(attentionPresentation(partial)).toMatchObject({ to: { path: '/invoices/i1' }, actionKey: 'vendor.today.actions.refund_partial' })
    for (const messages of [ar, en]) { expect(messages.vendor.today.kinds.refund_partial).toBeTruthy(); expect(messages.vendor.today.actions.refund_partial).toBeTruthy() }
  })
  it('counts the days to the end of an agreement, then the days since, and opens the subscription', () => {
    const ending = (since: string) => item({ kind: 'agreement_ending', agreement_id: 'a3', since })
    expect(attentionMessage(ending('2026-11-04T21:00:00Z'), now)).toEqual({ key: 'agreement_ending', days: 20, operation: null })
    expect(attentionMessage(ending('2026-10-12T21:00:00Z'), now)).toEqual({ key: 'agreement_ended', days: 3, operation: null })
    expect(attentionPresentation(ending('2026-11-04T21:00:00Z'))).toMatchObject({ to: { path: '/customers/c1', query: { tab: 'subscription' } }, actionKey: 'vendor.today.actions.agreement_ending' })
    for (const messages of [ar, en]) for (const key of ['agreement_ending', 'agreement_ended', 'agreement_deferred_refused', 'agreement_deferred_unreadable'] as const) expect(messages.vendor.today.kinds[key], key).toBeTruthy()
  })
  it('has words for every kind in both locales', () => {
    for (const messages of [ar, en]) for (const kind of ['agreement_approval', 'agreement_returned', 'agreement_above_usage', 'agreement_deferred', 'agreement_ending'] as const) {
      expect(messages.vendor.today.kinds[kind], kind).toBeTruthy(); expect(messages.vendor.today.actions[kind], kind).toBeTruthy()
    }
  })
})

describe('attentionMessage', () => {
  it('counts overdue and waiting days from `since`', () => {
    expect(attentionMessage(item({ kind: 'past_due' }), now)).toEqual({ key: 'past_due', days: 12, operation: null })
    expect(attentionMessage(item({ kind: 'refund_rejected', detail: 'refund_exceeds_payment' }), now)).toEqual({ key: 'refund_rejected', days: null, operation: 'refund_exceeds_payment' })
    expect(attentionMessage(item({ kind: 'refund_not_sent', detail: 'provider_refund_unavailable' }), now)).toEqual({ key: 'refund_not_sent', days: null, operation: 'provider_refund_unavailable' })
    expect(attentionMessage(item({ kind: 'invitation_failed' }), now)).toEqual({ key: 'invitation_failed', days: null, operation: null })
    expect(attentionMessage(item({ kind: 'bank_transfer_claimed', detail: '2026-10-15' }), now)).toEqual({ key: 'bank_transfer_claimed', days: null, operation: '2026-10-15' })
    expect(attentionMessage(item({ kind: 'transfer_review_pending', detail: '2026-12-19' }), now)).toEqual({ key: 'transfer_review_pending', days: null, operation: '2026-12-19' })
    expect(attentionMessage(item({ kind: 'notice_failed', detail: 'no_recipient' }), now)).toEqual({ key: 'notice_failed', days: null, operation: 'no_recipient' })
    expect(attentionMessage(item({ kind: 'billing_blocked' }), now)).toEqual({ key: 'billing_blocked', days: 12, operation: null })
    expect(attentionMessage(item({ kind: 'stalled_activation', detail: 'applying', since: '2026-10-14T12:00:00Z' }), now)).toMatchObject({ key: 'stalled_waiting', days: 2 })
  })
  it('says when the money of a paid workspace that is not set up goes back, or that it no longer goes back by itself', () => {
    expect(attentionMessage(item({ kind: 'setup_delayed', detail: '2026-10-20T09:30:00Z' }), now)).toEqual({ key: 'setup_delayed', days: null, operation: expect.stringContaining('20/10/2026') })
    expect(attentionMessage(item({ kind: 'setup_delayed', detail: null }), now)).toEqual({ key: 'setup_delayed_held', days: null, operation: null })
    expect(attentionTab(item({ kind: 'setup_delayed' }))).toBe('subscription')
  })
  it('says a failed activation failed instead of counting days', () => {
    for (const detail of ['failed', 'needs_intervention']) expect(attentionMessage(item({ kind: 'stalled_activation', detail }), now)).toMatchObject({ key: 'stalled_failed', days: null })
  })
  it('carries the failed operation type and counts days to a renewal', () => {
    expect(attentionMessage(item({ kind: 'operation_failed', detail: 'upgrade' }), now)).toMatchObject({ operation: 'upgrade' })
    expect(attentionMessage(item({ kind: 'shared_operation_failed', detail: 'reconfigure' }), now)).toMatchObject({ key: 'shared_operation_failed', operation: 'reconfigure' })
    expect(attentionMessage(item({ kind: 'renewal_soon', since: '2026-10-19T00:00:00Z' }), now)).toMatchObject({ key: 'renewal_soon', days: 3 })
    expect(daysUntil('2026-10-10T00:00:00Z', now)).toBe(0)
  })
  it('counts renewal days on the Riyadh calendar, as the server dates them', () => {
    // 2026-10-19 in Riyadh starts at 21:00 UTC the day before; at 22:00 UTC on the 18th Riyadh is already the 19th.
    expect(daysUntil('2026-10-18T21:00:00Z', new Date('2026-10-18T20:59:00Z'))).toBe(1)
    expect(daysUntil('2026-10-18T21:00:00Z', new Date('2026-10-18T22:00:00Z'))).toBe(0)
    expect(daysUntil('2026-10-18T21:00:00Z', new Date('2026-10-16T12:00:00Z'))).toBe(3)
  })
  it('counts the days a missed renewal has waited', () => {
    expect(daysSince('2026-10-12T21:00:00Z', now)).toBe(3)
    expect(attentionMessage(item({ kind: 'renewal_missed', since: '2026-10-12T21:00:00Z' }), now)).toEqual({ key: 'renewal_missed', days: 3, operation: null })
  })
})
