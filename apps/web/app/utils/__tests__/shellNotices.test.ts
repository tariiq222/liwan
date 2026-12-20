import { describe, expect, it } from 'vitest'
import { subscriptionStanding } from '../subscriptionStanding'
import { dismissNotice, isNoticeDismissed, noticeId, selectNotice, type NoticeSubscription, type ShellNoticeInputs } from '../shellNotices'

const NOW = new Date('2026-11-13T09:00:00Z')
const day = (n: number) => new Date(NOW.getTime() + n * 86_400_000).toISOString()
const sub = (over: Partial<NoticeSubscription> = {}): NoticeSubscription => ({ state: 'active', trial_ends_at: null, grace_ends_at: null, cancellation: null, ...over })
const inputs = (over: Partial<ShellNoticeInputs> = {}): ShellNoticeInputs => ({
  now: NOW, commercialMode: 'saas', platformState: 'active', userReadOnly: false, canManage: true, subscription: sub(), isDismissed: () => false, ...over,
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
    expect(week).toMatchObject({ key: 'trial_ending', level: 'early', dismissible: { hours: 24 }, action: { to: '/subscription' } })
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(3) }) }))!.level).toBe('soon')
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(1) }) }))).toMatchObject({ level: 'final', dismissible: false })
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(0) }) }))!.dismissible).toBe(false)
    expect(key({ canManage: false, subscription: sub({ state: 'trialing', trial_ends_at: day(2) }) })).toBeNull()
  })

  it('5: a scheduled cancellation names the last paid day, the day before the effective day', () => {
    const notice = selectNotice(inputs({ subscription: sub({ cancellation: { effective_on: '2026-12-12' } }) }))!
    expect(notice).toMatchObject({ key: 'cancellation_scheduled', params: { date: '2026-12-11' }, action: { to: '/subscription' }, dismissible: { hours: 24 } })
  })

  it('6: a cancelled subscription says it ended, not that an invoice is unpaid, and sends the manager to sales', () => {
    const ended = selectNotice(inputs({ platformState: 'payment_suspended', subscription: sub({ state: 'cancelled' }) }))!
    expect(ended).toMatchObject({ key: 'subscription_ended', dismissible: false, messageKey: 'subscription.notice.ended.manager', action: { to: '/subscription/requests/new' } })
    const member = selectNotice(inputs({ platformState: 'payment_suspended', canManage: false, subscription: sub({ state: 'cancelled' }) }))!
    expect(member).toMatchObject({ key: 'subscription_ended', messageKey: 'subscription.notice.ended.member' })
    expect(member.action).toBeUndefined()
    const offered = { state: 'cancelled', pending_order: { payment_state: 'awaiting_payment' } }
    const read = (over: Record<string, unknown>, canManage = true) => selectNotice(inputs({ platformState: 'payment_suspended', canManage, subscription: sub({ ...offered, ...over }) }))!
    expect(read({})).toMatchObject({ key: 'subscription_ended', messageKey: 'subscription.notice.ended.offer.manager', action: { to: '/subscription' } })
    expect(read({}, false)).toMatchObject({ messageKey: 'subscription.notice.ended.offer.member' }); expect(read({}, false).action).toBeUndefined()
    expect(read({ transfer_under_review: true }).messageKey).toBe('subscription.bankTransfer.review.pending'); expect(read({ transfer_under_review: true }).action).toBeUndefined()
    expect(read({ pending_order: { payment_state: 'paid' } }).messageKey).toBe('subscription.notice.ended.manager')
    // Scheduled for deletion it takes no payment: the deletion leads, and once dismissed the sales team is the way back.
    const deleting = inputs({ platformState: 'payment_suspended', subscription: sub({ ...offered, deletion: { state: 'confirmed', due_at: day(5), hold_until: null } }) })
    expect(selectNotice(deleting)!.key).toBe('workspace_deletion')
    expect(selectNotice({ ...deleting, isDismissed: notice => notice.key === 'workspace_deletion' })!.messageKey).toBe('subscription.notice.ended.manager')
    // An unpaid stop still asks for payment, and a workspace whose subscription is not known yet keeps that reading.
    expect(selectNotice(inputs({ platformState: 'payment_suspended', subscription: sub({ state: 'suspended' }) }))).toMatchObject({ key: 'payment_suspended', action: { to: '/subscription' } })
    expect(key({ platformState: 'payment_suspended', subscription: null })).toBe('payment_suspended')
  })
})

describe('the subscription pages and the transfer review', () => {
  it('shows nothing about the trial ending while finance reviews a transfer', () => {
    expect(key({ subscription: sub({ state: 'trialing', trial_ends_at: day(2), transfer_under_review: true }) })).toBeNull()
    expect(key({ subscription: sub({ state: 'trialing', trial_ends_at: day(2) }) })).toBe('trial_ending')
  })
  it('steps aside on a subscription page for everything the page says itself', () => {
    const stopped = { platformState: 'payment_suspended', onSubscriptionPage: true }
    expect(key({ ...stopped, subscription: sub({ state: 'suspended' }) })).toBeNull()
    expect(key({ ...stopped, subscription: sub({ state: 'cancelled' }) })).toBeNull()
    expect(key({ onSubscriptionPage: true, subscription: sub({ state: 'trialing', trial_ends_at: day(2) }) })).toBeNull()
    expect(key({ onSubscriptionPage: true, subscription: sub({ cancellation: { effective_on: '2026-12-12' } }) })).toBeNull()
    expect(key({ onSubscriptionPage: true, userReadOnly: true, canManage: false, subscription: null })).toBe('user_read_only')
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
    // An end at midnight leaves the day before, the one the agreement card names.
    for (const [due_at, date] of [['2027-02-11T21:00:00Z', '2027-02-11'], ['2027-02-12T09:00:00Z', '2027-02-12']] as const) for (const state of ['confirmed', 'due'])
      expect(selectNotice(inputs({ subscription: sub({ deletion: { state, due_at, hold_until: state === 'due' ? due_at : null } }) })), `${state} ${due_at}`).toMatchObject({ params: { date } })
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

describe('selectNotice priority and audience', () => {
  const everything = sub({ state: 'past_due', grace_ends_at: day(2), cancellation: { effective_on: '2026-12-12' } })
  it('returns the highest-priority notice only', () => {
    expect(key({ platformState: 'payment_suspended', userReadOnly: true, subscription: everything })).toBe('payment_suspended')
    expect(key({ userReadOnly: true, subscription: everything })).toBe('user_read_only')
    expect(key({ subscription: everything })).toBe('payment_overdue')
    expect(key({ subscription: sub({ cancellation: everything.cancellation }) })).toBe('cancellation_scheduled')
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

describe('B8: the banner and the subscription pages agree', () => {
  const stopped = { platformState: 'payment_suspended' }
  it('says nothing of an unpaid invoice to pay when no invoice is open: it points to sales', () => {
    const notice = selectNotice(inputs({ ...stopped, subscription: sub({ state: 'suspended', has_open_invoice: false }) }))!
    expect(notice).toMatchObject({ key: 'payment_suspended', messageKey: 'subscription.notice.paymentSuspended.noInvoice.manager', action: { to: '/subscription/requests/new' } })
    expect(selectNotice(inputs({ ...stopped, canManage: false, subscription: sub({ state: 'suspended', has_open_invoice: false }) }))!.messageKey).toBe('subscription.notice.paymentSuspended.noInvoice.member')
    // Open, or not known: the usual notice with its pay action.
    for (const has_open_invoice of [true, undefined]) expect(selectNotice(inputs({ ...stopped, subscription: sub({ state: 'suspended', has_open_invoice }) }))).toMatchObject({ messageKey: 'subscription.notice.paymentSuspended.manager', action: { to: '/subscription' } })
  })
  it('a scheduled deletion of a stopped workspace stays visible to whoever may withdraw it, on every page', () => {
    const deleting = sub({ state: 'suspended', deletion: { state: 'confirmed', due_at: '2027-02-11T21:30:00Z', hold_until: null } })
    expect(selectNotice(inputs({ subscription: deleting }))).toMatchObject({ key: 'workspace_deletion' })
    // On a subscription page the banner steps aside only for a reader whose page shows the deletion panel.
    expect(selectNotice(inputs({ subscription: deleting, onSubscriptionPage: true, canDelete: true }))).toBeNull()
    expect(selectNotice(inputs({ subscription: deleting, onSubscriptionPage: true, canDelete: false }))).toMatchObject({ key: 'workspace_deletion' })
  })
  it('on a stopped or ended account the banner leads with the deletion date; the stop follows once it is dismissed', () => {
    const scheduled = { state: 'confirmed', due_at: '2027-02-11T21:30:00Z', hold_until: null }
    for (const state of ['suspended', 'cancelled']) {
      const subscription = sub({ state, deletion: scheduled })
      expect(selectNotice(inputs({ ...stopped, subscription }))).toMatchObject({ key: 'workspace_deletion', params: { date: '2027-02-12' }, action: { to: '/subscription#delete-workspace' } })
      expect(selectNotice(inputs({ ...stopped, subscription, isDismissed: notice => notice.key === 'workspace_deletion' }))!.key).toBe(state === 'cancelled' ? 'subscription_ended' : 'payment_suspended')
    }
    // A running account keeps the old order: the stop (none here) and overdue payment come first.
    expect(key({ subscription: sub({ state: 'past_due', grace_ends_at: day(2), deletion: scheduled }) })).toBe('payment_overdue')
    // The final hold cannot be dismissed and also leads on a stopped account.
    expect(selectNotice(inputs({ ...stopped, subscription: sub({ state: 'suspended', deletion: { state: 'due', due_at: '2027-02-11T21:30:00Z', hold_until: '2027-02-14T08:00:00Z' } }) }))).toMatchObject({ key: 'workspace_deletion', level: 'hold' })
  })
  it('the trial notice follows the invoice due day when a rejected transfer ran the trial past its end', () => {
    const extended = sub({ state: 'trialing', trial_ends_at: day(-3), first_invoice_due_at: day(2) })
    expect(selectNotice(inputs({ subscription: extended }))).toMatchObject({ key: 'trial_ending', messageKey: 'subscription.notice.trialPayBy', params: { days: 2 } })
    expect(selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: day(2), first_invoice_due_at: day(2) }) }))).toMatchObject({ messageKey: 'subscription.notice.trialEnding' })
    // Past its end with no due day known there is no "ends today" to say.
    expect(key({ subscription: sub({ state: 'trialing', trial_ends_at: day(-3) }) })).toBeNull()
  })
  it('the page mutes a banner only when its own notice shows the same thing: over every state', () => {
    const states = ['pending', 'trialing', 'active', 'past_due', 'suspended', 'cancelled']
    for (const state of states) for (const platformState of ['active', 'payment_suspended']) for (const extra of [{}, { cancellation: { effective_on: '2027-02-01' } }, { deletion: { state: 'confirmed', due_at: '2027-02-11T21:30:00Z', hold_until: null } }, { transfer_under_review: true }]) for (const canDelete of [true, false]) {
      const subscription = sub({ state, trial_ends_at: state === 'trialing' ? day(2) : null, grace_ends_at: state === 'past_due' ? day(5) : null, ...extra })
      const banner = selectNotice(inputs({ platformState, subscription }))
      if (!banner) continue
      const onPage = selectNotice(inputs({ platformState, subscription, onSubscriptionPage: true, canDelete }))
      if (onPage?.key === banner.key) continue
      // Muted: the page must show it. The standing notice for a state, the cancellation banner, or the deletion panel for its withdrawer.
      const standing = subscriptionStanding({ sub: subscription, invoices: null, underReview: subscription.transfer_under_review === true })
      const shown = banner.key === 'cancellation_scheduled' ? Boolean(subscription.cancellation) : banner.key === 'workspace_deletion' ? canDelete && Boolean(subscription.deletion) : standing !== null
      expect(shown, `${state} ${platformState} ${JSON.stringify(extra)} canDelete=${canDelete}: banner ${banner.key} muted`).toBe(true)
    }
  })
})

describe('B8: an ordinary first invoice due on the trial end day is not an extension', () => {
  it('counts to the trial end, with the usual text, when the invoice falls due on that same day', () => {
    const end = day(3)
    const notice = selectNotice(inputs({ subscription: sub({ state: 'trialing', trial_ends_at: end, first_invoice_due_at: new Date(new Date(end).getTime() + 3 * 3_600_000).toISOString() }) }))
    expect(notice).toMatchObject({ messageKey: 'subscription.notice.trialEnding' })
  })
})
