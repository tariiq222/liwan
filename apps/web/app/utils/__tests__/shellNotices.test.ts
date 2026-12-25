import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import demoAr from '../../../i18n/locales/ar/demo.json'
import demoEn from '../../../i18n/locales/en/demo.json'
import { dismissNotice, isNoticeDismissed, noticeId, selectNotice, type NoticeSubscription, type ShellNoticeInputs } from '../shellNotices'

const NOW = new Date('2026-11-13T09:00:00Z')
const day = (n: number) => new Date(NOW.getTime() + n * 86_400_000).toISOString()
const sub = (over: Partial<NoticeSubscription> = {}): NoticeSubscription => ({ state: 'active', trial_ends_at: null, grace_ends_at: null, cancellation: null, pending_free_base_lock: null, ...over })
const inputs = (over: Partial<ShellNoticeInputs> = {}): ShellNoticeInputs => ({
  now: NOW, commercialMode: 'saas', platformState: 'active', userReadOnly: false, canManage: true, vendorSupport: false, subscription: sub(), isDismissed: () => false, demo: null, ...over,
})
const key = (over: Partial<ShellNoticeInputs>) => selectNotice(inputs(over))?.key ?? null
const memoryStorage = () => {
  const data = new Map<string, string>()
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => { data.set(k, v) }, removeItem: (k: string) => { data.delete(k) } }
}

describe('a recorded transfer that waits for finance', () => {
  const REVIEW = 'subscription.bankTransfer.review.pending'
  it('turns the overdue notice into the review text with no pay action', () => {
    const notice = selectNotice(inputs({ subscription: sub({ state: 'past_due', grace_ends_at: day(5), transfer_under_review: true }) }))!
    expect(notice).toMatchObject({ key: 'payment_overdue', messageKey: REVIEW })
    expect(notice.action).toBeUndefined()
  })
  it('does the same for the payment suspension, for a manager and for a member', () => {
    const manager = selectNotice(inputs({ platformState: 'payment_suspended', subscription: sub({ state: 'suspended', transfer_under_review: true }) }))!
    expect(manager).toMatchObject({ key: 'payment_suspended', messageKey: REVIEW, dismissible: false })
    expect(manager.action).toBeUndefined()
  })
  it('keeps the usual notice and its pay action when nothing waits for review', () => {
    expect(selectNotice(inputs({ subscription: sub({ state: 'past_due', grace_ends_at: day(5) }) }))).toMatchObject({ messageKey: 'subscription.notice.paymentOverdue', action: { to: '/subscription' } })
  })
})

describe('selectNotice rules', () => {
  it('shows nothing for a healthy subscription', () => expect(selectNotice(inputs())).toBeNull())

  it('1: tenant payment suspension reaches everyone, with pay for managers only, never dismissible', () => {
    const manager = selectNotice(inputs({ platformState: 'payment_suspended' }))!
    expect(manager).toMatchObject({ key: 'payment_suspended', dismissible: false, action: { to: '/subscription' } })
    const member = selectNotice(inputs({ platformState: 'payment_suspended', canManage: false, subscription: null }))!
    expect(member.key).toBe('payment_suspended')
    expect(member.action).toBeUndefined()
    expect(member.messageKey).toContain('member')
  })

  it('2: a read-only user sees it without billing detail or action', () => {
    const notice = selectNotice(inputs({ userReadOnly: true, canManage: false, subscription: null }))!
    expect(notice).toMatchObject({ key: 'user_read_only', dismissible: false })
    expect(notice.action).toBeUndefined()
  })

  it('3: overdue payment is for managers, dismissible until the last 3 days', () => {
    const early = selectNotice(inputs({ subscription: sub({ state: 'past_due', grace_ends_at: day(5) }) }))!
    expect(early).toMatchObject({ key: 'payment_overdue', level: 'early', dismissible: { hours: 24 }, action: { to: '/subscription' } })
    expect(early.params.days).toBe(5)
    expect(selectNotice(inputs({ subscription: sub({ state: 'past_due', grace_ends_at: day(4) }) }))!.dismissible).toEqual({ hours: 24 })
    expect(selectNotice(inputs({ subscription: sub({ state: 'past_due', grace_ends_at: day(3) }) }))).toMatchObject({ level: 'final', dismissible: false })
    expect(key({ canManage: false, subscription: sub({ state: 'past_due', grace_ends_at: day(5) }) })).toBeNull()
    expect(key({ subscription: sub({ state: 'past_due', grace_ends_at: null }) })).toBeNull()
  })

  it('4: the trial notice starts 7 days out, is dismissible until the last day, managers only', () => {
    expect(key({ subscription: sub({ state: 'trialing', trial_ends_at: day(8) }) })).toBeNull()
    const week = selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(7) }) }))!
    expect(week).toMatchObject({ key: 'trial_ending', level: 'early', dismissible: { hours: 24 }, action: { to: '/subscription/change' } })
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(3) }) }))!.level).toBe('soon')
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(1) }) }))).toMatchObject({ level: 'final', dismissible: false })
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(0) }) }))!.dismissible).toBe(false)
    expect(key({ canManage: false, subscription: sub({ state: 'trialing', trial_ends_at: day(2) }) })).toBeNull()
  })

  it('5: a scheduled cancellation names the last paid day, the day before the effective day', () => {
    const notice = selectNotice(inputs({ subscription: sub({ cancellation: { effective_on: '2026-12-12' } }) }))!
    expect(notice).toMatchObject({ key: 'cancellation_scheduled', params: { date: '2026-12-11' }, action: { to: '/subscription' }, dismissible: { hours: 24 } })
  })

  it('6: a pending free-base lock is for managers and dismissible', () => {
    expect(selectNotice(inputs({ subscription: sub({ pending_free_base_lock: 'trial_end' }) }))).toMatchObject({ key: 'free_base_lock_pending', dismissible: { hours: 24 } })
    expect(key({ canManage: false, subscription: sub({ pending_free_base_lock: 'trial_end' }) })).toBeNull()
  })
})

describe('workspace deletion notice', () => {
  const confirmed = sub({ deletion: { state: 'confirmed', due_at: '2027-02-11T21:30:00Z', hold_until: null } })
  const hold = sub({ deletion: { state: 'due', due_at: '2027-02-11T21:30:00Z', hold_until: '2027-02-14T08:00:00Z' } })
  it('shows the dated, dismissible warning for a confirmed request, on the Riyadh day', () => {
    expect(selectNotice(inputs({ subscription: confirmed }))).toMatchObject({
      key: 'workspace_deletion', level: 'scheduled', severity: 'warning', dismissible: { hours: 24 }, params: { date: '2027-02-12' },
      action: { to: '/subscription#delete-workspace' },
    })
  })
  it('shows an undismissable error for the final hold', () => {
    expect(selectNotice(inputs({ subscription: hold }))).toMatchObject({ key: 'workspace_deletion', level: 'hold', severity: 'error', dismissible: false, params: { date: '2027-02-14' } })
  })
  it('shows nothing for an unconfirmed request, for deleting, for a plain member or when withdrawn', () => {
    for (const state of ['requested', 'deleting']) expect(key({ subscription: sub({ deletion: { state, due_at: '2027-02-12T00:00:00Z', hold_until: null } }) })).toBeNull()
    expect(key({ canManage: false, subscription: confirmed })).toBeNull()
    expect(key({ subscription: sub({ deletion: null }) })).toBeNull()
  })
  it('outranks the trial and cancellation notices but not payment suspension, read-only or an overdue payment', () => {
    const trialing = { state: 'trialing', trial_ends_at: day(2), cancellation: { effective_on: '2026-12-12' } }
    expect(key({ subscription: sub({ ...trialing, deletion: confirmed.deletion }) })).toBe('workspace_deletion')
    expect(key({ platformState: 'payment_suspended', subscription: confirmed })).toBe('payment_suspended')
    expect(key({ userReadOnly: true, subscription: confirmed })).toBe('user_read_only')
    expect(key({ subscription: sub({ state: 'past_due', grace_ends_at: day(2), deletion: confirmed.deletion }) })).toBe('payment_overdue')
    expect(key({ subscription: confirmed, isDismissed: n => n.key === 'workspace_deletion' })).toBeNull()
  })
})

describe('the vendor support account', () => {
  const asSupport = (over: Partial<ShellNoticeInputs>) => selectNotice(inputs({ canManage: false, vendorSupport: true, ...over }))
  const deletion = (state: string) => sub({ deletion: { state, due_at: '2027-02-11T21:30:00Z', hold_until: '2027-02-14T08:00:00Z' } })
  const FACTS: Array<[string, Partial<ShellNoticeInputs>, string]> = [
    ['a payment suspension', { platformState: 'payment_suspended' }, 'paymentSuspended'],
    ['an overdue payment', { subscription: sub({ state: 'past_due', grace_ends_at: day(5) }) }, 'paymentOverdue'],
    ['an overdue payment in its last days', { subscription: sub({ state: 'past_due', grace_ends_at: day(2) }) }, 'paymentOverdue'],
    ['a trial that ends', { subscription: sub({ state: 'trialing', trial_ends_at: day(5) }) }, 'trialEnding'],
    ['a confirmed workspace deletion', { subscription: deletion('confirmed') }, 'workspaceDeletion.scheduled'],
    ['a workspace deletion in its final hold', { subscription: deletion('due') }, 'workspaceDeletion.hold'],
    ['a scheduled cancellation', { subscription: sub({ cancellation: { effective_on: '2026-12-12' } }) }, 'cancellationScheduled'],
    ['a pending free-base lock', { subscription: sub({ pending_free_base_lock: 'trial_end' }) }, 'freeBaseLockPending'],
  ]
  it.each(FACTS)('is told of %s like a manager, in its own words, with only a link to read the subscription', (_name, over, message) => {
    const { action: _action, messageKey: _messageKey, ...fact } = selectNotice(inputs(over))!
    expect(asSupport(over)).toEqual({ ...fact, messageKey: `subscription.notice.support.${message}`, action: { labelKey: 'subscription.notice.actions.viewSubscription', to: '/subscription' } })
  })
  it('is told its own account is read-only without being sent to an administrator', () => {
    const notice = asSupport({ userReadOnly: true })!
    expect(notice).toMatchObject({ key: 'user_read_only', messageKey: 'subscription.notice.support.userReadOnly' })
    expect(notice.action).toBeUndefined()
  })
  it('reads the one review text, with nothing to press, while a transfer waits for finance', () => {
    for (const over of [{ platformState: 'payment_suspended', subscription: sub({ state: 'suspended', transfer_under_review: true }) }, { subscription: sub({ state: 'past_due', grace_ends_at: day(5), transfer_under_review: true }) }]) {
      const notice = asSupport(over)!
      expect(notice.messageKey).toBe('subscription.bankTransfer.review.pending')
      expect(notice.action).toBeUndefined()
    }
  })
  it('has nothing to read for a healthy subscription, in non_saas or once dismissed', () => {
    expect(asSupport({})).toBeNull()
    expect(asSupport({ commercialMode: 'non_saas', platformState: 'payment_suspended' })).toBeNull()
    expect(asSupport({ subscription: deletion('confirmed'), isDismissed: n => noticeId(n) === 'workspace_deletion:scheduled' })).toBeNull()
  })
})

describe('selectNotice priority and audience', () => {
  const everything = sub({ state: 'past_due', grace_ends_at: day(2), cancellation: { effective_on: '2026-12-12' }, pending_free_base_lock: 'refund' })
  it('returns the highest-priority notice only', () => {
    expect(key({ platformState: 'payment_suspended', userReadOnly: true, subscription: everything })).toBe('payment_suspended')
    expect(key({ userReadOnly: true, subscription: everything })).toBe('user_read_only')
    expect(key({ subscription: everything })).toBe('payment_overdue')
    expect(key({ subscription: sub({ cancellation: everything.cancellation, pending_free_base_lock: 'refund' }) })).toBe('cancellation_scheduled')
  })
  it('shows nothing at all in non_saas', () => {
    expect(key({ commercialMode: 'non_saas', platformState: 'payment_suspended', userReadOnly: true, subscription: everything })).toBeNull()
  })
  it('lets a dismissed notice step aside for the next, but never dismisses a non-dismissible one', () => {
    expect(key({ subscription: everything, isDismissed: n => n.key === 'payment_overdue' })).toBe('cancellation_scheduled')
    const early = sub({ state: 'past_due', grace_ends_at: day(6) })
    expect(key({ subscription: early, isDismissed: n => n.key === 'payment_overdue' })).toBeNull()
  })
})

describe('the demo countdown', () => {
  const after = (minutes: number, seconds = 0) => new Date(NOW.getTime() + minutes * 60_000 + seconds * 1000).toISOString()
  const demo = (minutes: number, over: Partial<NonNullable<ShellNoticeInputs['demo']>> = {}) => ({ expiresAt: after(minutes), readOnlyApplication: false, ...over })

  it('cannot be dismissed and offers the quote request', () => {
    expect(selectNotice(inputs({ demo: demo(24 * 60) }))).toEqual({
      key: 'demo_active', severity: 'info', dismissible: false, params: { time: '24:00' }, messageKey: 'demo.notice.active',
      action: { labelKey: 'demo.notice.requestQuote', to: '/demo/quote' },
    })
    expect(isNoticeDismissed(memoryStorage(), selectNotice(inputs({ demo: demo(60) }))!, NOW)).toBe(false)
  })

  it('states the time left as HH:MM, rounded up to the minute, and never below zero', () => {
    const time = (expiresAt: string) => selectNotice(inputs({ demo: { expiresAt, readOnlyApplication: false } }))!.params.time
    expect(time(after(9 * 60 + 5))).toBe('09:05')
    expect(time(after(0, 30))).toBe('00:01')
    expect(time(after(0))).toBe('00:00')
    expect(time(after(-90))).toBe('00:00')
  })

  it('turns to the warning tone in the last two hours', () => {
    const severity = (minutes: number) => selectNotice(inputs({ demo: demo(minutes) }))!.severity
    expect(severity(121)).toBe('info')
    expect(severity(120)).toBe('warning')
    expect(severity(1)).toBe('warning')
  })

  it('adds the read-only sentence on an application the demo only shows', () => {
    expect(selectNotice(inputs({ demo: demo(60, { readOnlyApplication: true }) }))!.messageKey).toBe('demo.notice.activeReadOnly')
  })

  it.each(['ar', 'en'] as const)('words the read-only message as the countdown sentence followed by its own (%s)', locale => {
    const { t } = createI18n({ legacy: false, locale, messages: { ar: demoAr, en: demoEn } }).global
    const countdown = t('demo.notice.active', { time: '01:20' })
    expect(countdown).toContain('01:20')
    expect(t('demo.notice.activeReadOnly', { time: '01:20' }).startsWith(`${countdown} `)).toBe(true)
  })

  it('outranks every subscription notice and shows in non_saas', () => {
    const busy = { platformState: 'payment_suspended', userReadOnly: true, subscription: sub({ state: 'past_due', grace_ends_at: day(2) }) }
    expect(key({ ...busy, demo: demo(60) })).toBe('demo_active')
    expect(key({ ...busy, commercialMode: 'non_saas', demo: demo(60) })).toBe('demo_active')
  })

  it.each(['saas', 'non_saas'] as const)('tells vendor support the same countdown, above every subscription notice, with no quote to request (%s)', commercialMode => {
    for (const readOnlyApplication of [false, true]) {
      const over = { commercialMode, platformState: 'payment_suspended', userReadOnly: true, canManage: false, demo: demo(60, { readOnlyApplication }) }
      const { action, ...fact } = selectNotice(inputs(over))!
      expect(action).toEqual({ labelKey: 'demo.notice.requestQuote', to: '/demo/quote' })
      expect(selectNotice(inputs({ ...over, vendorSupport: true }))).toEqual(fact)
    }
  })
})

describe('dismissal storage', () => {
  const notice = selectNotice(inputs({ subscription: sub({ state: 'past_due', grace_ends_at: day(6) }) }))!
  it('keys by notice and level', () => expect(noticeId(notice)).toBe('payment_overdue:early'))
  it('holds for 24 hours and then expires', () => {
    const storage = memoryStorage()
    dismissNotice(storage, notice, NOW)
    expect(isNoticeDismissed(storage, notice, new Date(NOW.getTime() + 23 * 3_600_000))).toBe(true)
    expect(isNoticeDismissed(storage, notice, new Date(NOW.getTime() + 24 * 3_600_000))).toBe(false)
  })
  it('does not carry a dismissal to another level', () => {
    const storage = memoryStorage()
    dismissNotice(storage, notice, NOW)
    expect(isNoticeDismissed(storage, { ...notice, level: 'final' }, NOW)).toBe(false)
  })
  it('never throws when storage is missing or blocked', () => {
    const blocked = { getItem: () => { throw new Error('blocked') }, setItem: () => { throw new Error('blocked') }, removeItem: () => {} }
    expect(() => dismissNotice(null, notice, NOW)).not.toThrow()
    expect(() => dismissNotice(blocked, notice, NOW)).not.toThrow()
    expect(isNoticeDismissed(null, notice, NOW)).toBe(false)
    expect(isNoticeDismissed(blocked, notice, NOW)).toBe(false)
  })
  it('ignores a non-dismissible notice', () => {
    const storage = memoryStorage()
    const fixed = { ...notice, dismissible: false as const }
    dismissNotice(storage, fixed, NOW)
    expect(storage.getItem('liwan:shell-notice:payment_overdue:early')).toBeNull()
  })
})
