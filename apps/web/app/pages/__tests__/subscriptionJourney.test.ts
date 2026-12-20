import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { riyadhDate, subscriptionDisplayState } from '@liwan/commercial-contracts'
import { CUSTOMER_AGREEMENT_FLOWS as FLOWS } from '@liwan/commercial-contracts/testing'
import { customerFlowText, daysSince, forgetIdempotencyKey, idempotencyKey, limitFigures, riyadhDayText, safeIdemAction, sanitizeBody, usageFigure, usageMetricLabel } from '../../utils/subscription'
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
    expect(read('app/components/subscription/Agreement.vue')).toContain('riyadhDayText(on)'); expect(s).not.toContain('trialEndsAt?.slice'); expect(s).not.toContain('.catch(() => null)')
    expect(s).toContain("failed.has('invoices')"); expect(s).toContain("failed.has('agreement')")
  })
  it('invoice page labels non-official invoices and has no physical RTL classes', () => {
    expect(readFileSync(resolve(root, '../../packages/commercial-ui/app/utils/invoiceDocument.ts'), 'utf8')).toContain('commercial.invoice.notOfficial')
    for (const source of [overview(), read('app/components/subscription/Agreement.vue'), ...['ai-balance.vue', 'requests/new.vue', 'status.vue', 'branches.vue', 'branches/new.vue', 'invoices/index.vue', 'invoices/[id].vue'].map(page)]) expect(source).not.toMatch(/\b(ml|mr|pl|pr)-\d/)
  })
})
describe('the agreement waiting to start (utils)', () => {
  it('words every flow the customer answer carries, and none it does not know', () => {
    expect(Object.fromEntries(Object.entries(FLOWS).map(([name, flow]) => [name, customerFlowText(flow)]))).toEqual({
      active: null, pay: 'pay', under_review: 'review', preparing: 'preparing', refunded: 'refunded', setup_delayed: 'setup_delayed', setup_refund_day: 'setup_delayed', setup_overdue: 'setup_overdue', ending: 'ending', scheduled: 'scheduled', above_usage: 'above_usage', deferred: 'deferred',
    })
  })
  it('reads a limit as the counts a customer knows: users, gigabytes, branches', () => {
    expect(limitFigures({ key: 'users.limit', used: 12, agreed: 5 })).toEqual({ kind: 'users', used: 12, agreed: 5 })
    expect(limitFigures({ key: 'storage.limit_mb', used: 15360, agreed: 10240 })).toEqual({ kind: 'storage', used: 15, agreed: 10 })
    expect(limitFigures({ key: 'storage.limit_mb', used: 1536, agreed: 1024 })).toEqual({ kind: 'storage', used: 1.5, agreed: 1 })
    expect(limitFigures({ key: 'branches.extra_limit', used: 3, agreed: 1 })).toEqual({ kind: 'branches', used: 3, agreed: 1 })
    expect(limitFigures({ key: 'projects.max_projects', used: 9, agreed: 5 }).kind).toBe('other')
  })
  it('counts the days a turn has lasted in Riyadh days, today being 0', () => {
    const now = new Date('2031-01-10T12:00:00.000Z')
    expect(daysSince('2031-01-10T08:00:00.000Z', now)).toBe(0); expect(daysSince('2031-01-09T08:00:00.000Z', now)).toBe(1); expect(daysSince('2031-01-07T08:00:00.000Z', now)).toBe(3)
    // A day that began in Riyadh is that day, whatever the UTC date says; a turn in the future is today.
    expect(daysSince('2031-01-09T22:00:00.000Z', now)).toBe(0); expect(daysSince('2031-02-01T08:00:00.000Z', now)).toBe(0)
  })
  it('shows an end on one Riyadh day wherever it is shown: a midnight end and a noon end, as an instant or as the day the server names', () => {
    // The server names the day of a trial's end as `riyadhDate(trial_ends_at)`; the notice shows the instant itself. Both must read the same.
    for (const [instant, text] of [['2099-01-15T21:00:00.000Z', '16/01/2099'], ['2099-01-16T09:00:00.000Z', '16/01/2099'], ['2099-01-16T20:59:00.000Z', '16/01/2099']] as const) {
      expect(riyadhDayText(instant).replace(/[\u2066-\u2069]/g, ''), instant).toBe(text)
      expect(riyadhDayText(riyadhDate(instant)), `${instant} as its day`).toBe(riyadhDayText(instant))
    }
    expect(riyadhDayText(null)).toBe(''); expect(riyadhDayText('')).toBe('')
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
