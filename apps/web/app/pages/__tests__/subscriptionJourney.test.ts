import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { subscriptionDisplayState } from '@liwan/commercial-contracts'
import { changeDueNow, forgetIdempotencyKey, idempotencyKey, pendingAgreementPayment, safeIdemAction, sanitizeBody, usageFigure, usageMetricLabel } from '../../utils/subscription'
import { deriveCustomerCapabilities } from '../../utils/customerCapabilities'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const page = (p: string) => read(`app/pages/subscription/${p}`)
// The overview body lives in a component, so the request panel opens over the same page on a direct link.
const overview = () => read('app/components/subscription/Overview.vue')
const mem = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) } }
const order = (payment_state: string, fulfillment_state: string) => ({ payment_state, fulfillment_state }) as never

describe('display state mapping', () => {
  it('shows the agreed applications from the agreement, not the release module list', () => {
    expect(overview()).not.toContain('entitlement.modules')
    expect(overview()).toContain('api.agreement()'); expect(overview()).not.toContain('entitledFeaturePrefixes')
  })
  it('maps honest states', () => {
    expect(subscriptionDisplayState({ state: 'pending', applied: null, pending_order: order('awaiting_payment', 'not_started') })).toBe('awaiting_payment')
    expect(subscriptionDisplayState({ state: 'active', applied: {} as never, pending_order: order('paid', 'queued') })).toBe('activating')
    expect(subscriptionDisplayState({ state: 'active', applied: {} as never, pending_order: order('paid', 'failed') })).toBe('failed')
    expect(subscriptionDisplayState({ state: 'active', applied: {} as never, pending_order: null })).toBe('active')
  })
})
describe('usage never shows unknown as 0', () => {
  const m = { key: 'users', used: null, limit: 10, unit: 'users', reason: 'timeout' } as never
  it('unavailable freshness and null used are unknown', () => {
    expect(usageFigure(m, 'unavailable')).toMatchObject({ value: null, known: false })
    expect(usageFigure({ ...(m as object), used: 0, reason: null } as never, 'unavailable')).toMatchObject({ value: null, known: false })
    expect(usageFigure({ ...(m as object), used: 0, reason: null } as never, 'fresh')).toMatchObject({ value: 0, known: true })
    expect(usageFigure({ ...(m as object), used: 3, reason: null } as never, 'stale')).toMatchObject({ value: 3, stale: true })
  })
  it('panel tones its meter at 80% (warning) and 95% (danger), the thresholds of the storage bell notice', () => {
    const c = read('app/components/subscription/UsagePanel.vue')
    expect(c).toContain('WARN_AT = 80'); expect(c).toContain('DANGER_AT = 95')
  })
  it('panel renders the unavailable label instead of a number', () => {
    const c = read('app/components/subscription/UsagePanel.vue')
    expect(c).toContain('f.known ?'); expect(c).toContain('subscription.usage.unavailable')
  })
})
describe('permission gating', () => {
  it('pages gate on customer capabilities and use hydration', () => {
    expect(page('requests/new.vue')).toContain('canRequest'); expect(page('requests/new.vue')).toContain('useHydrated')
    expect(page('branches.vue')).toContain('canRequest'); for (const file of ['branches.vue', 'branches/new.vue']) expect(page(file)).toContain('canManageBranches'); expect(page('invoices/index.vue')).toContain("can('billing.read')")
    expect(read('app/components/subscription/AutoRenewControl.vue')).toContain('consent')
    expect(deriveCustomerCapabilities(['access.users.read'])).not.toContain('subscription.manage')
  })
  it('uses shared structure: page state, create panel, unsaved changes, the shared price breakdown', () => {
    expect(overview()).toContain('SharedPageState'); expect(overview()).toContain('isMissing'); expect(page('requests/new.vue')).toContain('<SubscriptionOverview />'); expect(page('branches/new.vue')).toContain('SharedCreatePanel')
    expect(page('requests/new.vue')).toContain('SharedCreatePanel'); expect(page('requests/new.vue')).toContain('SharedUnsavedChanges')
    // A tenant asks; it never prices: no quote, plan or catalog on the request panel.
    expect(page('requests/new.vue')).not.toMatch(/PriceBreakdown|api\.(quote|preview|catalog)|plan_revision/)
  })
  it('status page never creates orders or payments on load', () => {
    const s = page('status.vue')
    expect(s).toContain('api.subscription()'); expect(s).not.toMatch(/api\.accept|api\.quote/)
    // Paying is a link to the pay page: the status page itself never opens a card form session.
    expect(s).toContain('payPath(order.id)'); expect(s).not.toMatch(/startCardPayment|redirect_url/)
  })
  it('status page treats a closed order as settled, not missing, and reports payment errors', () => {
    const s = page('status.vue')
    expect(s).toContain('api.order(readId)'); expect(s).toContain('orderId.value || sub.pending_order?.id'); expect(s).toContain('order-settled'); expect(s).toContain('order-empty'); expect(s).toContain('orderOutcome')
    expect(s).not.toContain('status.missing')
    expect(s).toContain('cameBackUnpaid')
  })
  it('subscription page formats dates and reports failed sections', () => {
    const s = overview()
    expect(read('app/components/subscription/Agreement.vue')).toContain('formatDate(renewalAt)'); expect(s).not.toContain('trialEndsAt?.slice'); expect(s).not.toContain('.catch(() => null)')
    expect(s).toContain("failed.has('invoices')"); expect(s).toContain("failed.has('agreement')")
  })
  it('invoice page labels non-official invoices and has no physical RTL classes', () => {
    expect(readFileSync(resolve(root, '../../packages/commercial-ui/app/utils/invoiceDocument.ts'), 'utf8')).toContain('commercial.invoice.notOfficial')
    for (const source of [overview(), read('app/components/subscription/Agreement.vue'), ...['ai-balance.vue', 'requests/new.vue', 'status.vue', 'branches.vue', 'branches/new.vue', 'invoices/index.vue', 'invoices/[id].vue'].map(page)]) expect(source).not.toMatch(/\b(ml|mr|pl|pr)-\d/)
  })
})
describe('the agreement waiting for payment (utils)', () => {
  const sub = (over: Record<string, unknown> = {}) => ({ state: 'pending', trial_ends_at: null, pending_order: null, ...over })
  const awaiting = { id: 'o1', payment_state: 'awaiting_payment', fulfillment_state: 'not_started' } as never
  const invoice = { id: 'i1', order_id: 'o2' }
  it('follows the open order, then the open invoice, then review, then the trial', () => {
    const now = { starts: 'now' as const }
    expect(pendingAgreementPayment({ agreement: now, sub: sub({ pending_order: awaiting }), invoice, underReview: false })).toEqual({ state: 'awaiting_payment', orderId: 'o1' })
    expect(pendingAgreementPayment({ agreement: now, sub: sub(), invoice, underReview: false })).toEqual({ state: 'awaiting_payment', orderId: 'o2' })
    expect(pendingAgreementPayment({ agreement: now, sub: sub({ pending_order: awaiting }), invoice, underReview: true })).toEqual({ state: 'under_review', invoiceId: 'i1' })
    expect(pendingAgreementPayment({ agreement: now, sub: sub({ state: 'trialing', trial_ends_at: '2099-01-01T00:00:00.000Z' }), invoice: null, underReview: false })).toEqual({ state: 'trial_running' })
    expect(pendingAgreementPayment({ agreement: now, sub: sub(), invoice: null, underReview: false })).toEqual({ state: 'none' })
  })
  it('has nothing to pay for a change that starts on the renewal day', () => {
    expect(pendingAgreementPayment({ agreement: { starts: 'renewal' }, sub: sub({ pending_order: awaiting }), invoice, underReview: false })).toEqual({ state: 'none' })
  })
  it('an order that is not awaiting payment is no payment to make', () => {
    const paid = { id: 'o1', payment_state: 'paid', fulfillment_state: 'queued' } as never
    expect(pendingAgreementPayment({ agreement: { starts: 'now' }, sub: sub({ pending_order: paid }), invoice: null, underReview: false })).toEqual({ state: 'none' })
  })
  it('asks only what the open order says is due now', () => {
    const due = { currency: 'SAR', exponent: 2, minor: 4000 }
    expect(changeDueNow({ payment_state: 'awaiting_payment', fulfillment_state: 'not_started', due_now: due })).toEqual(due)
    expect(changeDueNow({ payment_state: 'awaiting_payment', fulfillment_state: 'not_started', due_now: { ...due, minor: 0 } })).toBeNull()
    expect(changeDueNow({ payment_state: 'paid', fulfillment_state: 'applied', due_now: due })).toBeNull()
    expect(changeDueNow(null)).toBeNull()
  })
})
describe('idempotency and quote handling', () => {
  it('reuses the key across retry/refresh until forgotten', () => {
    const s = mem(); let n = 0; const make = () => `key-${++n}`
    const a = idempotencyKey(s, 'change:x', make); expect(idempotencyKey(s, 'change:x', make)).toBe(a)
    forgetIdempotencyKey(s, 'change:x'); expect(idempotencyKey(s, 'change:x', make)).not.toBe(a)
  })
  it('action name is stable for equal inputs and changes with revision/content', () => {
    expect(safeIdemAction('change', 's', 1, 'a')).toBe(safeIdemAction('change', 's', 1, 'a'))
    expect(safeIdemAction('change', 's', 2, 'a')).not.toBe(safeIdemAction('change', 's', 1, 'a'))
  })
  it('bodies are stripped of identity', () => {
    expect(sanitizeBody({ a: 1, tenant_id: 't', customer_id: 'c', capabilities: [] })).toEqual({ a: 1 })
  })
  it('labels usage by limit key, then unit, then a readable id', () => {
    const t = (k: string) => `T:${k}`
    const te = (k: string) => ['subscription.usage.keys.users_limit', 'subscription.usage.count'].includes(k)
    expect(usageMetricLabel({ key: 'users.limit', unit: 'users' } as never, t, te)).toBe('T:subscription.usage.keys.users_limit')
    expect(usageMetricLabel({ key: 'probe.items', unit: 'count' } as never, t, te)).toBe('T:subscription.usage.count')
    expect(usageMetricLabel({ key: 'probe.items', unit: 'projects' } as never, t, () => false)).toBe('Probe items')
  })
  it('locales carry the same keys', () => {
    const flat = (o: unknown, p = ''): string[] => (o && typeof o === 'object' ? Object.entries(o).flatMap(([k, v]) => flat(v, `${p}${k}.`)) : [p])
    expect(flat(JSON.parse(read('i18n/locales/ar/subscription.json'))).sort()).toEqual(flat(JSON.parse(read('i18n/locales/en/subscription.json'))).sort())
  })
})
