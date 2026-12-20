import { describe, expect, it, vi } from 'vitest'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { changeRequestAction, changeRequestContent, changeRequestIssues, changeRequestPreset, changeRequestRefusalKey, changeRequestTo, emptyChangeRequestForm, csrfTokenFor, FREE_BASE_BADGE, rememberTrialActivationCheck, trialActivationCheck, trialActivationReturnPath, trialReadyDestination, isStaleTrialCheckout, orderOutcome, payKindKey, refusalCode, refusalKey, trialDaysRemaining } from '../subscription'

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

describe('order outcome on the payment return page', () => {
  it('maps every open order state to what the customer should see', () => {
    expect(orderOutcome({ payment_state: 'awaiting_payment', fulfillment_state: 'not_started' })).toBe('awaiting_payment')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'queued' })).toBe('processing')
    expect(orderOutcome({ payment_state: 'paid', fulfillment_state: 'applying' })).toBe('processing')
    expect(orderOutcome({ payment_state: 'not_required', fulfillment_state: 'queued' })).toBe('processing')
    // A transfer finance rejected: the order stays activated, but the customer is told to pay the replacement invoice, never that it is refunded.
    expect(orderOutcome({ payment_state: 'reversed', fulfillment_state: 'applied' })).toBe('reversed')
    expect(orderOutcome({ payment_state: 'reversed', fulfillment_state: 'queued' })).toBe('reversed')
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
  const reads = {
    routeExists: (path: string) => pages.includes(path.split(/[?#]/, 1)[0] ?? ''),
  }
  it('follows a deep link the founder chose', async () => {
    expect(await trialReadyDestination(founder, '/crm?view=board', reads)).toBe('/crm?view=board')
  })
  it('lands directly on home `/` for home entry', async () => {
    expect(await trialReadyDestination(founder, '/', reads)).toBe('/')
    expect(await trialReadyDestination(founder, undefined, reads)).toBe('/')
  })
  it('falls back to home `/` for a stale bookmark or forbidden deep link when home is reachable', async () => {
    expect(await trialReadyDestination(founder, '/old-module/7', reads)).toBe('/')
    expect(await trialReadyDestination(founder, '/finance', reads)).toBe('/')
  })
  it('keeps home entry queries and falls back safely for untrusted next targets', async () => {
    expect(await trialReadyDestination(founder, '/?welcome=1', reads)).toBe('/?welcome=1')
    for (const next of [undefined, null, '', '//evil.example', '/subscription/activate']) expect(await trialReadyDestination(founder, next, reads), String(next)).toBe('/')
    expect(await trialReadyDestination({ capabilities: [] }, '/crm', reads)).toBe('/')
  })
})

describe('the change request helpers', () => {
  const form = (over: Partial<ReturnType<typeof emptyChangeRequestForm>> = {}) => ({ ...emptyChangeRequestForm(), topics: ['other' as const], message: 'hello', ...over })

  it('builds the link that opens the panel with an application or a topic chosen, ignoring anything malformed', () => {
    expect(changeRequestTo()).toBe('/subscription/requests/new')
    expect(changeRequestTo({ app: 'crm' })).toBe('/subscription/requests/new?app=crm')
    expect(changeRequestTo({ topic: 'storage' })).toBe('/subscription/requests/new?topic=storage')
    expect(changeRequestTo({ app: 'CRM; drop' })).toBe('/subscription/requests/new')
    expect(changeRequestPreset({ app: 'crm' })).toEqual({ topics: ['apps'], appIds: ['crm'] })
    expect(changeRequestPreset({ topic: 'branches' })).toEqual({ topics: ['branches'], appIds: [] })
    expect(changeRequestPreset({ topic: 'prices', app: ['crm'] })).toEqual({ topics: [], appIds: [] })
  })

  it('sends a number only for a topic that is ticked, and trims the message', () => {
    const body = changeRequestContent(form({ topics: ['users', 'branches'], users: 8, storageGb: 50, extraBranches: 0, appIds: ['crm'], message: '  hi  ' }), 'ar')
    expect(body).toEqual({ topics: ['users', 'branches'], message: 'hi', lang: 'ar', requested: { users: 8, extra_branches: 0 } })
    expect(changeRequestContent(form(), 'en')).toEqual({ topics: ['other'], message: 'hello', lang: 'en' })
  })

  it('names the fields the contract refuses, in form order', () => {
    expect(changeRequestIssues(changeRequestContent(form({ topics: [], message: ' ' }), 'ar'))).toEqual(['topics', 'message'])
    expect(changeRequestIssues(changeRequestContent(form({ topics: ['users', 'storage', 'branches'], users: 0, storageGb: 100001, extraBranches: 1001 }), 'ar'))).toEqual(['users', 'storage_gb', 'extra_branches'])
    expect(changeRequestIssues(changeRequestContent(form({ message: 'x'.repeat(1001) }), 'ar'))).toEqual(['message'])
    expect(changeRequestIssues(changeRequestContent(form(), 'ar'))).toEqual([])
  })

  it('gives the same action to the same content and another to changed content', () => {
    const a = changeRequestContent(form(), 'ar')
    expect(changeRequestAction(a)).toBe(changeRequestAction(changeRequestContent(form(), 'ar')))
    expect(changeRequestAction(a)).not.toBe(changeRequestAction(changeRequestContent(form({ message: 'other' }), 'ar')))
    expect(changeRequestAction(a)).not.toBe(changeRequestAction(changeRequestContent(form(), 'en')))
  })

  it('words each refusal the control plane can answer', () => {
    const err = (statusCode: number, code?: string) => ({ statusCode, data: code ? { code } : undefined })
    expect(changeRequestRefusalKey(err(429, 'too_many_requests'))).toBe('subscription.request.errors.tooMany')
    expect(changeRequestRefusalKey(err(429))).toBe('subscription.request.errors.tooMany')
    expect(changeRequestRefusalKey(err(409, 'admin_login_required'))).toBe('subscription.request.errors.adminLoginRequired')
    expect(changeRequestRefusalKey(err(409, 'tenant_retiring'))).toBe('subscription.request.errors.retiring')
    expect(changeRequestRefusalKey(err(403, 'root_company_required'))).toBe('subscription.change.rootCompanyRequired')
    expect(changeRequestRefusalKey(err(403, 'user_read_only'))).toBe('subscription.request.errors.forbidden')
    expect(changeRequestRefusalKey(err(422, 'invalid'))).toBe('subscription.request.errors.invalid')
    expect(changeRequestRefusalKey(new Error('offline'))).toBe('subscription.request.errors.failed')
  })
})
