import { describe, expect, it, vi } from 'vitest'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { csrfTokenFor, FREE_BASE_BADGE, hasAnnualSignupPricing, rememberTrialActivationCheck, trialActivationCheck, trialActivationReturnPath, trialReadyDestination, initialBundleSelection, isStaleTrialCheckout, orderOutcome, payKindKey, refusalCode, refusalKey, sameQuoteEconomics, signupOfferTotals, trialDaysRemaining, type SignupOffer } from '../subscription'

const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const t = (key: string) => `t:${key}`
describe('refusalCode', () => {
  it('reads the body the BFF createError produces, at either nesting level', () => {
    expect(refusalCode({ data: { data: { code: 'tenant_upgrade_required' } } })).toBe('tenant_upgrade_required')
    expect(refusalCode({ data: { code: 'tenant_binding_unavailable' } })).toBe('tenant_binding_unavailable')
    expect(refusalCode(new Error('x'))).toBeNull()
    expect(refusalKey(refusalCode({ data: { data: { code: 'tenant_upgrade_required' } } }))).toBe('subscription.trial.upgradeRequired')
  })
})

describe('refusalKey', () => {
  it('explains an unupgraded tenant and an unbound push, and ignores unrelated codes', () => {
    expect(refusalKey('tenant_upgrade_required')).toBe('subscription.trial.upgradeRequired')
    expect(refusalKey('tenant_binding_unavailable')).toBe('subscription.trial.notConfigured')
    expect(refusalKey('revision_conflict')).toBeNull()
  })
})

describe('sameQuoteEconomics', () => {
  const base: Record<string, unknown> = {
    id: 'q1', plan_revision_id: 'p', bundle_revision_ids: ['b'], terms_revision_id: null,
    cadence: { unit: 'month', count: 1 }, requested_users: 3, requested_storage_mb: 1024,
    requested_extra_branches: 0, due_now: money(100), next_renewal: money(200),
    lines: [{ kind: 'base', key: 'base', amount: money(100), quantity: 1 }],
  }
  it('ignores a new expiry and quote id', () => {
    expect(sameQuoteEconomics(base as never, { ...base, id: 'q2', expires_at: '2030-01-01' } as never)).toBe(true)
  })
  it('detects a real price or quantity change', () => {
    expect(sameQuoteEconomics(base as never, { ...base, due_now: money(101) } as never)).toBe(false)
    expect(sameQuoteEconomics(base as never, { ...base, requested_users: 4 } as never)).toBe(false)
  })
})

describe('order outcome on the payment return page', () => {
  it('maps every open order state to what the customer should see', () => {
    expect(orderOutcome({ payment_state: 'awaiting_payment', fulfillment_state: 'not_started' })).toBe('awaiting_payment')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'queued' })).toBe('processing')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'applying' })).toBe('processing')
    expect(orderOutcome({ payment_state: 'not_required', fulfillment_state: 'queued' })).toBe('processing')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'failed' })).toBe('recovering')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'needs_intervention' })).toBe('recovering')
    expect(orderOutcome({ payment_state: 'not_required', fulfillment_state: 'needs_intervention' })).toBe('activation_failed')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'failed', cancelled: true })).toBe('activation_failed')
    expect(orderOutcome({ payment_state: 'refund_pending', fulfillment_state: 'not_started' })).toBe('refund')
    expect(orderOutcome({ payment_state: 'refunded', fulfillment_state: 'not_started' })).toBe('refund')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'applied' })).toBe('applied')
    expect(orderOutcome({ payment_state: 'awaiting_payment', fulfillment_state: 'not_started', cancelled: true })).toBe('cancelled')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'applied', cancelled: false })).toBe('applied')
    // A refund after activation or after a failed activation keeps fulfillment_state; the refund is what counts.
    expect(orderOutcome({ payment_state: 'refunded', fulfillment_state: 'applied' })).toBe('refund')
    expect(orderOutcome({ payment_state: 'refund_pending', fulfillment_state: 'failed' })).toBe('refund')
  })
})
describe('subscription dates', () => {
  it('trial days left never go negative and count Riyadh calendar days', () => {
    const now = new Date('2026-10-27T10:00:00Z')
    expect(trialDaysRemaining('2026-10-30T10:00:00Z', now)).toBe(3)
    expect(trialDaysRemaining('2026-10-20T10:00:00Z', now)).toBe(0)
    expect(trialDaysRemaining(null, now)).toBeNull()
  })
  it('renewal day and trial end use the app date format, not raw ISO', () => {
    expect(formatDate('2026-11-05')).toContain('05/11/2026')
    expect(formatDate('2026-10-30T22:30:00Z', 'Asia/Riyadh')).toContain('31/10/2026')
  })
})

describe('csrfTokenFor', () => {
  it('reuses the token the page already holds', async () => {
    const issue = vi.fn(async () => 'other')
    expect(await csrfTokenFor('abc', issue)).toBe('abc')
    expect(issue).not.toHaveBeenCalled()
  })
  it('asks for a token when the first read ran in SSR and the cookie never arrived, and uses the one answered', async () => {
    const issue = vi.fn(async () => 'issued')
    expect(await csrfTokenFor(null, issue)).toBe('issued')
    expect(issue).toHaveBeenCalledTimes(1)
  })
  it('sends no token when none is answered, so the server refuses the request', async () => {
    expect(await csrfTokenFor(undefined, async () => undefined)).toBeNull()
  })
})

describe('free base presentation', () => {
  it('is a neutral badge that names the free base, never a paying state', () => {
    expect(FREE_BASE_BADGE).toEqual({ tone: 'neutral', labelKey: 'subscription.state.freeBase' })
  })
})

describe('payKindKey', () => {
  it('names the trial checkout as the first subscription payment', () => {
    expect(payKindKey('renewal', 'trialing')).toBe('subscription.pay.kinds.first_payment')
  })
  it('keeps every other label', () => {
    expect(payKindKey('renewal', 'active')).toBe('subscription.pay.kinds.renewal')
    expect(payKindKey('change', 'trialing')).toBe('subscription.pay.kinds.change')
    expect(payKindKey('renewal', null)).toBe('subscription.pay.kinds.renewal')
  })
})

describe('isStaleTrialCheckout', () => {
  it('is stale when the invoice period began on another Riyadh day', () => {
    const opened = '2026-11-14T08:00:00.000Z'
    expect(isStaleTrialCheckout('trialing', opened, new Date('2026-11-14T20:59:00Z'))).toBe(false)
    expect(isStaleTrialCheckout('trialing', opened, new Date('2026-11-14T21:00:00Z'))).toBe(true)
    expect(isStaleTrialCheckout('trialing', opened, new Date('2026-11-13T20:59:00Z'))).toBe(true)
  })
  it('never applies outside a trial or without a period', () => {
    expect(isStaleTrialCheckout('active', '2026-11-01T08:00:00.000Z', new Date('2026-11-14T10:00:00Z'))).toBe(false)
    expect(isStaleTrialCheckout('trialing', null, new Date('2026-11-14T10:00:00Z'))).toBe(false)
  })
})

describe('change-page refusals', () => {
  it('explains an unavailable usage reading and a downgrade below usage', () => {
    expect(refusalKey('usage_unavailable')).toBe('subscription.change.usageUnavailable')
    expect(refusalKey('downgrade_below_usage')).toBe('subscription.change.downgradeBelowUsage')
  })
  it('sends a branch session to the root company for every purchase refusal', () => {
    expect(refusalKey('root_company_required')).toBe('subscription.change.rootCompanyRequired')
  })
})

describe('signupOfferTotals', () => {
  const baseOffer: SignupOffer = {
    offer_revision: '00000000-0000-4000-8000-000000000001',
    plan_name: 'Starter',
    trial_days: 14,
    currency: 'SAR',
    currency_exponent: 2,
    base_monthly_minor: 0,
    tax: { kind: 'none' },
    included_users: 3,
    included_storage_mb: 20480,
    included_extra_branches: 1,
    included_apps: [],
    apps: [
      { id: 'crm', name_ar: 'إدارة العملاء', name_en: 'CRM', monthly_minor: 9900, limits: {} },
      { id: 'inbox', name_ar: 'رسائل العملاء', name_en: 'Inbox', monthly_minor: 25000, limits: {} },
      { id: 'projects', name_ar: 'المشاريع', name_en: 'Projects', monthly_minor: 14900, limits: { 'projects.max_projects': 25 } },
    ],
  }

  it('sums base price and selected apps with no tax and requires selection when base and included apps are empty', () => {
    expect(signupOfferTotals(baseOffer, ['crm', 'projects'])).toEqual({
      subtotalMinor: 24800,
      taxMinor: 0,
      totalMinor: 24800,
      requiresAppSelection: true,
    })
    // Ignores duplicate and unknown app ids.
    expect(signupOfferTotals(baseOffer, ['crm', 'crm', 'unknown'])).toEqual({
      subtotalMinor: 9900,
      taxMinor: 0,
      totalMinor: 9900,
      requiresAppSelection: true,
    })
  })

  it('adds base price and computes 15% vat_exclusive tax using half-up rounding', () => {
    const taxed: SignupOffer = {
      ...baseOffer,
      base_monthly_minor: 10000,
      tax: { kind: 'vat_exclusive', rate_bps: 1500 },
    }
    // 10000 + 9900 = 19900; 15% = 2985; total = 22885.
    expect(signupOfferTotals(taxed, ['crm'])).toEqual({
      subtotalMinor: 19900,
      taxMinor: 2985,
      totalMinor: 22885,
      requiresAppSelection: false,
    })
    // Odd minor to verify half-up VAT rounding: 10003 * 1500 / 10000 = 1500.45 -> 1500; 10004 * 1500 / 10000 = 1500.6 -> 1501.
    expect(signupOfferTotals({ ...taxed, base_monthly_minor: 10003 }, [])).toMatchObject({ subtotalMinor: 10003, taxMinor: 1500, totalMinor: 11503 })
    expect(signupOfferTotals({ ...taxed, base_monthly_minor: 10004 }, [])).toMatchObject({ subtotalMinor: 10004, taxMinor: 1501, totalMinor: 11505 })
  })

  it('does not require optional app selection when apps are included or there are no optional apps', () => {
    const withIncluded: SignupOffer = {
      ...baseOffer,
      included_apps: [{ id: 'projects', name_ar: 'المشاريع', name_en: 'Projects', limits: { 'projects.max_projects': null } }],
    }
    expect(signupOfferTotals(withIncluded, []).requiresAppSelection).toBe(false)
    expect(signupOfferTotals({ ...baseOffer, apps: [] }, []).requiresAppSelection).toBe(false)
  })

  it('detects complete annual pricing and computes annual totals with VAT, falling back to monthly when incomplete', () => {
    expect(hasAnnualSignupPricing(baseOffer)).toBe(false)
    const annualOffer: SignupOffer = {
      ...baseOffer,
      base_monthly_minor: 10000,
      base_annual_minor: 100000,
      tax: { kind: 'vat_exclusive', rate_bps: 1500 },
      apps: [
        { id: 'crm', name_ar: 'إدارة العملاء', name_en: 'CRM', monthly_minor: 9900, annual_minor: 99000, limits: {} },
        { id: 'inbox', name_ar: 'رسائل العملاء', name_en: 'Inbox', monthly_minor: 25000, annual_minor: 250000, limits: {} },
      ],
    }
    expect(hasAnnualSignupPricing(annualOffer)).toBe(true)
    // Annual: 100000 + 99000 = 199000; 15% VAT = 29850; total = 228850.
    expect(signupOfferTotals(annualOffer, ['crm'], 'year')).toEqual({
      subtotalMinor: 199000,
      taxMinor: 29850,
      totalMinor: 228850,
      requiresAppSelection: false,
    })
    // Incomplete annual pricing (missing one app's annual_minor) reports false and falls back to monthly.
    const partialAnnual: SignupOffer = {
      ...annualOffer,
      apps: [
        annualOffer.apps[0]!,
        { id: 'inbox', name_ar: 'رسائل العملاء', name_en: 'Inbox', monthly_minor: 25000, limits: {} },
      ],
    }
    expect(hasAnnualSignupPricing(partialAnnual)).toBe(false)
    expect(signupOfferTotals(partialAnnual, ['crm'], 'year')).toEqual(signupOfferTotals(partialAnnual, ['crm'], 'month'))
  })
})

describe('initialBundleSelection', () => {
  const allowed = new Set(['b-inc', 'b-crm', 'b-hr', 'b-pmo'])
  const included = new Set(['b-inc'])

  it('preserves selectable applied bundles and pre-selects a valid ?add target', () => {
    expect(initialBundleSelection({
      appliedBundleIds: ['b-crm', 'b-inc', 'b-removed'],
      allowedBundleIds: allowed,
      includedBundleIds: included,
      requestedAddId: 'b-hr',
    })).toEqual(['b-crm', 'b-hr'])
  })

  it('pre-selects a valid ?add target for a first-time buyer with no applied bundles', () => {
    expect(initialBundleSelection({
      appliedBundleIds: [],
      allowedBundleIds: allowed,
      includedBundleIds: included,
      requestedAddId: ' b-pmo ',
    })).toEqual(['b-pmo'])
  })

  it('ignores unknown, included, blank, or already-selected ?add targets without duplicating', () => {
    expect(initialBundleSelection({
      appliedBundleIds: ['b-crm'],
      allowedBundleIds: allowed,
      includedBundleIds: included,
      requestedAddId: 'b-crm',
    })).toEqual(['b-crm'])
    expect(initialBundleSelection({
      appliedBundleIds: ['b-crm'],
      allowedBundleIds: allowed,
      includedBundleIds: included,
      requestedAddId: 'b-inc',
    })).toEqual(['b-crm'])
    expect(initialBundleSelection({
      appliedBundleIds: ['b-crm'],
      allowedBundleIds: allowed,
      includedBundleIds: included,
      requestedAddId: 'b-unknown',
    })).toEqual(['b-crm'])
    expect(initialBundleSelection({
      appliedBundleIds: ['b-crm'],
      allowedBundleIds: allowed,
      includedBundleIds: included,
      requestedAddId: null,
    })).toEqual(['b-crm'])
  })
})

describe('trialActivationCheck', () => {
  const cookie = () => ({ value: null as string | null })
  it('survives a reload: what one visit remembers is what the next one reads', () => {
    const session = cookie()
    expect(trialActivationCheck(session)).toBeNull()
    rememberTrialActivationCheck(session, 42)
    expect(session.value).toBe('42')
    expect(trialActivationCheck(session)).toBe(42)
    rememberTrialActivationCheck(session, null)
    expect(session.value).toBeNull()
    expect(trialActivationCheck(session)).toBeNull()
  })
  it('reads no identity from a missing, empty or unusable value', () => {
    expect(trialActivationCheck(null)).toBeNull()
    for (const raw of ['', '0', '-1', 'not-a-number']) {
      expect(trialActivationCheck({ value: raw })).toBeNull()
    }
  })
})

describe('trialActivationReturnPath', () => {
  it('keeps a page of this workspace with its query and hash', () => {
    for (const next of ['/crm', '/crm?view=board', '/projects/7/tasks/9#comments', '/customers/%D8%B9', '/subscription/activate-later', '/crm/./x'])
      expect(trialActivationReturnPath(next)).toBe(next)
  })
  it('refuses another origin however its separator is written', () => {
    for (const next of ['//h', '/\\h', '/%2F%2Fh', '/%2f/h', '/%5Ch', '/%5ch', '/crm/%5C%5Ch', 'https://h', 'javascript:alert(1)', 'crm', '', '/%E0%A4%A', '/crm\nx'])
      expect(trialActivationReturnPath(next), next).toBe('/')
  })
  it('never returns to the activation page itself', () => {
    for (const next of ['/subscription/activate', '/subscription/activate/', '/Subscription/Activate?next=/crm', '/subscription/%61ctivate',
      '/subscription/./activate', '/subscription/x/../activate', '/./subscription/activate', '/subscription/%2E/activate', '/crm/../subscription/activate?next=/crm'])
      expect(trialActivationReturnPath(next), next).toBe('/')
  })
  it('reads no path from a missing or non-text value', () => {
    for (const next of [undefined, null, 7, {}]) expect(trialActivationReturnPath(next)).toBe('/')
    // A repeated query parameter: the first entry is the one judged.
    expect(trialActivationReturnPath(['/crm', '//h'])).toBe('/crm')
  })
})

describe('trialReadyDestination', () => {
  /** A founder: the root company, may open home, setup, and the CRM, not finance or the inbox. */
  const founder = { id: 42, is_root_company: true, capabilities: ['settings.company.manage', 'settings.company.read', 'crm.leads.read'], platform: { readable_features: ['crm.enabled'], writable_features: ['crm.enabled'], state: 'active', read_only: false } }
  const pages = ['/', '/setup', '/crm', '/finance', '/inbox']
  const progress = (closed_at: string | null) => ({ steps: [], closed_at, complete: false })
  const reads = (setup: () => Promise<ReturnType<typeof progress> | undefined>) => ({
    setupProgress: setup,
    routeExists: (path: string) => pages.includes(path.split(/[?#]/, 1)[0] ?? ''),
  })
  const closed = reads(async () => progress('2026-11-30T09:00:00.000Z'))
  it('follows a deep link the founder chose even while the setup wizard is open', async () => {
    expect(await trialReadyDestination(founder, '/crm?view=board', reads(async () => progress(null)))).toBe('/crm?view=board')
  })
  it('lands directly on home `/` for home entry even while the setup wizard is open', async () => {
    expect(await trialReadyDestination(founder, '/', reads(async () => progress(null)))).toBe('/')
    expect(await trialReadyDestination(founder, undefined, reads(async () => progress(null)))).toBe('/')
  })
  it('follows a deep link the founder may open once the wizard is closed', async () => {
    expect(await trialReadyDestination(founder, '/crm?view=board', closed)).toBe('/crm?view=board')
  })
  it('does not hold the founder when the setup progress cannot be read', async () => {
    expect(await trialReadyDestination(founder, '/crm', reads(async () => { throw new Error('offline') }))).toBe('/crm')
    expect(await trialReadyDestination(founder, '/', reads(async () => { throw new Error('offline') }))).toBe('/')
  })
  it('falls back to home `/` for a stale bookmark or forbidden deep link when home is reachable', async () => {
    expect(await trialReadyDestination(founder, '/old-module/7', closed)).toBe('/')
    expect(await trialReadyDestination(founder, '/finance', closed)).toBe('/')
  })
  it('keeps home entry queries and falls back safely for untrusted next targets', async () => {
    expect(await trialReadyDestination(founder, '/', closed)).toBe('/')
    expect(await trialReadyDestination(founder, '/?welcome=1', closed)).toBe('/?welcome=1')
    for (const next of [undefined, null, '', '//evil.example', '/subscription/activate']) expect(await trialReadyDestination(founder, next, closed), String(next)).toBe('/')
    expect(await trialReadyDestination({ capabilities: [] }, '/crm', closed)).toBe('/')
  })
})
