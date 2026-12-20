import { describe, expect, it, vi } from 'vitest'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { changeRequestAction, changeRequestContent, changeRequestIssues, changeRequestPreset, changeRequestRefusalKey, changeRequestTo, emptyChangeRequestForm, csrfTokenFor, orderOutcome, payKindKey, refusalCode, refusalKey, trialDaysRemaining } from '../subscription'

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

describe('payKindKey', () => {
  it('names the first invoice after a trial as the first subscription payment', () => {
    expect(payKindKey('renewal', true)).toBe('subscription.pay.kinds.first_payment')
  })
  it('keeps every other label', () => {
    expect(payKindKey('renewal', false)).toBe('subscription.pay.kinds.renewal')
    expect(payKindKey('change', true)).toBe('subscription.pay.kinds.change')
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
