import { describe, expect, it } from 'vitest'
import type { AttentionItem } from '@liwan/commercial-contracts'
import { attentionMessage, attentionPresentation, attentionTab, daysSinceRenewal, daysUntil } from '../vendorAttention'

const now = new Date('2026-10-16T12:00:00Z')
const item = (o: Partial<AttentionItem>): AttentionItem => ({ kind: 'setup_required', customer_id: 'c1', tenant_id: null, operation_id: null, invoice_id: null, name: 'شركة س', since: '2026-10-04T12:00:00Z', detail: null, ...o })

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
    expect(attentionTab(item({ kind: 'form_payment_review', customer_id: null }))).toBeNull()
  })
})

describe('attentionPresentation', () => {
  it('opens the exact place for every kind', () => {
    expect(attentionPresentation(item({ kind: 'past_due', invoice_id: 'i1' }), true).to).toEqual({ path: '/invoices/i1' })
    expect(attentionPresentation(item({ kind: 'past_due' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'refund_rejected', invoice_id: 'i9' }), true).to).toEqual({ path: '/invoices/i9' })
    expect(attentionPresentation(item({ kind: 'refund_rejected' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'refund_not_sent', invoice_id: 'i9' }), true).to).toEqual({ path: '/invoices/i9' })
    expect(attentionPresentation(item({ kind: 'suspension_undelivered' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'resume_undelivered' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'billing_blocked' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'stalled_activation' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'workspace' } })
    expect(attentionPresentation(item({ kind: 'invitation_failed' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'workspace' } })
    expect(attentionPresentation(item({ kind: 'bank_transfer_claimed', invoice_id: 'i7' }), true).to).toEqual({ path: '/invoices/i7' })
    expect(attentionPresentation(item({ kind: 'bank_transfer_claimed' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'transfer_review_pending', invoice_id: 'i7' }), true).to).toEqual({ path: '/invoices/i7' })
    expect(attentionPresentation(item({ kind: 'transfer_review_pending' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
    expect(attentionPresentation(item({ kind: 'notice_failed' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'setup_required' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'renewal_soon' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'tenant_deletion_due' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'tenant_deletion_stuck' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'renewal_missed' }), true).to).toEqual({ path: '/customers/c1', query: { tab: 'subscription' } })
    expect(attentionPresentation(item({ kind: 'operation_failed', customer_id: null, operation_id: 'o1' }), true).to).toEqual({ path: '/operations/o1', query: { source: 'legacy', returnTo: '/overview' } })
  })
  it('words a due deletion request as its own kind and needs the owner (destructive tone)', () => {
    expect(attentionPresentation(item({ kind: 'tenant_deletion_due' }), true)).toMatchObject({ tone: 'destructive', actionKey: 'vendor.today.actions.tenant_deletion_due' })
    expect(attentionMessage(item({ kind: 'tenant_deletion_due' }), now)).toEqual({ key: 'tenant_deletion_due', days: null, operation: null })
  })
  it('words a stuck deletion with the machine code and needs the owner (destructive tone)', () => {
    expect(attentionPresentation(item({ kind: 'tenant_deletion_stuck' }), true)).toMatchObject({ tone: 'destructive', actionKey: 'vendor.today.actions.tenant_deletion_stuck' })
    expect(attentionMessage(item({ kind: 'tenant_deletion_stuck', detail: 'offsite_not_empty' }), now)).toEqual({ key: 'tenant_deletion_stuck', days: null, operation: 'offsite_not_empty' })
    expect(attentionPresentation(item({ kind: 'tenant_deletion_stuck', customer_id: null }), true).to).toBeNull()
  })
  it('opens the workspace of a quarantined onboarding, worded with the stored reason', () => {
    expect(attentionPresentation(item({ kind: 'onboarding_needs_intervention' }), true)).toMatchObject({ to: { path: '/customers/c1', query: { tab: 'workspace' } }, tone: 'destructive', actionKey: 'vendor.today.actions.onboarding_needs_intervention' })
    expect(attentionMessage(item({ kind: 'onboarding_needs_intervention', detail: 'readiness_recheck_failed' }), now)).toEqual({ key: 'onboarding_needs_intervention', days: null, operation: 'readiness_recheck_failed' })
  })
  it('sends a card payment that needs checking to the customer\'s invoices with the machine reason', () => {
    expect(attentionPresentation(item({ kind: 'form_payment_review' }), true)).toMatchObject({ to: { path: '/customers/c1', query: { tab: 'invoices' } }, tone: 'destructive', actionKey: 'vendor.today.actions.form_payment_review' })
    expect(attentionMessage(item({ kind: 'form_payment_review', detail: 'amount_mismatch' }), now)).toEqual({ key: 'form_payment_review', days: null, operation: 'amount_mismatch' })
  })
  it('sends a provider payment no customer made to the audit log of rejected payments, worded for it', () => {
    expect(attentionPresentation(item({ kind: 'form_payment_review', customer_id: null }), true)).toMatchObject({ to: { path: '/audit', query: { action: 'payment.form_payment_rejected' } }, actionKey: 'vendor.today.actions.form_payment_review_provider' })
  })
  it('opens nothing for a service that is down, and words each state', () => {
    const down = (detail: string) => item({ kind: 'service_down', customer_id: null, name: 'shared_worker', detail })
    expect(attentionPresentation(down('stale'), true)).toMatchObject({ to: null, tone: 'destructive', actionKey: null })
    expect(attentionTab(down('stale'))).toBeNull()
    expect(attentionMessage(down('stale'), now)).toEqual({ key: 'service_stale', days: null, operation: null })
    expect(attentionMessage(down('unavailable'), now)).toEqual({ key: 'service_unavailable', days: null, operation: null })
  })
  it('words a resume that did not reach the workspace as its own kind', () => {
    expect(attentionMessage(item({ kind: 'resume_undelivered', detail: '5' }), now)).toEqual({ key: 'resume_undelivered', days: null, operation: '5' })
  })
  it('words an owner alert that gave up with its kind and the channel error, and opens nothing', () => {
    const gave = item({ kind: 'alert_failed', detail: 'workspace_late: telegram: telegram_http_502' })
    expect(attentionPresentation(gave, true)).toMatchObject({ to: null, tone: 'destructive', actionKey: null })
    expect(attentionTab(gave)).toBeNull()
    expect(attentionMessage(gave, now)).toEqual({ key: 'alert_failed', days: null, operation: 'workspace_late: telegram: telegram_http_502' })
  })
  it('links nowhere rather than to a guessed page when the record is missing', () => {
    expect(attentionPresentation(item({ kind: 'setup_required', customer_id: null }), true).to).toBeNull()
    expect(attentionPresentation(item({ kind: 'operation_failed', operation_id: null }), true).to).toBeNull()
    expect(attentionPresentation(item({ kind: 'shared_operation_failed', customer_id: null, operation_id: 'o1' }), true).to).toEqual({ path: '/operations/o1', query: { source: 'shared', returnTo: '/overview' } })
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
    expect(daysSinceRenewal('2026-10-12T21:00:00Z', now)).toBe(3)
    expect(attentionMessage(item({ kind: 'renewal_missed', since: '2026-10-12T21:00:00Z' }), now)).toEqual({ key: 'renewal_missed', days: 3, operation: null })
  })
})

it('keeps provider payment reviews readable without linking finance staff to the audit log', () => {
  expect(attentionPresentation(item({ kind: 'form_payment_review', customer_id: null }), false)).toMatchObject({ to: null, actionKey: null })
  expect(attentionPresentation(item({ kind: 'form_payment_review', customer_id: 'c1' }), false).to).toEqual({ path: '/customers/c1', query: { tab: 'invoices' } })
})
