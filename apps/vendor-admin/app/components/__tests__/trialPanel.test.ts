import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { daysBetween, riyadhDate } from '@liwan/commercial-contracts'
import { latinDigits } from '../../utils/digits'
import { commercialErrorKey } from '../../utils/vendorCommercial'
import { reopensTrial, trialEndAfter } from '../../utils/vendorSubscriptions'
import { formatBusinessDate } from '../../utils/vendorTime'
import { loadSfc } from './sfc'

const useI18n = () => ({ t: (key: string) => key })
const sub = (over: Record<string, unknown> = {}) => ({ id: 's1', state: 'trialing', trial_ends_at: '2027-06-01T09:00:00.000Z', trial_reopenable: false, ...over })

function load(grants = ['vendor.subscriptions.manage']) {
  const extendTrial = vi.fn(async () => ({ customer_id: 'c1', trial_ends_at: '2027-06-08T09:00:00.000Z' }))
  const sfc = loadSfc('components/vendor/TrialPanel.vue', {
    useI18n, useHydrated: () => Vue.ref(true), useVendorContext: () => ({ can: (grant: string) => grants.includes(grant) }), useVendorSubscriptions: () => ({ extendTrial }),
    daysBetween, riyadhDate, latinDigits, commercialErrorKey, reopensTrial, trialEndAfter, formatBusinessDate,
  })
  return { sfc, extendTrial }
}

describe('the trial panel of the vendor console', () => {
  it('has no way to end a trial by hand: only extend, or reopen once it is over', async () => {
    const running = await load().sfc.html({ subscription: sub() })
    expect(running).toContain('vendor.customers.trial.extend'); expect(running).not.toContain('vendor.customers.trial.end"'); expect(running).not.toContain('trial.endHint')
    const stopped = load().sfc.setup({ subscription: sub({ state: 'suspended', trial_reopenable: true }) })
    expect(stopped.actionKey.value).toBe('reopen')
    expect(load().sfc.setup({ subscription: sub() }).actionKey.value).toBe('extend')
  })
  it('shows the old and the new trial end before anything is confirmed', async () => {
    const { sfc } = load()
    const panel = sfc.setup({ subscription: sub() })
    panel.choose()
    // Seven days from the current end.
    expect(panel.oldEnd.value).toBe('2027-06-01T09:00:00.000Z')
    expect(panel.newEnd.value).toBe('2027-06-08T09:00:00.000Z')
    panel.days.value = '٣'
    expect(panel.newEnd.value).toBe('2027-06-04T09:00:00.000Z')
    panel.days.value = '0'
    expect(panel.newEnd.value).toBeNull()
    expect(panel.valid.value).toBe(false)
  })
  it('sends the days and the reason once, only when both are valid, then reports done', async () => {
    const { sfc, extendTrial } = load()
    const emit = vi.fn()
    const panel = sfc.setup({ subscription: sub() }, emit)
    panel.choose()
    await panel.perform(); expect(extendTrial).not.toHaveBeenCalled()
    panel.reason.value = '  The customer is still testing  '
    await panel.perform()
    expect(extendTrial).toHaveBeenCalledWith('s1', { days: 7, reason: 'The customer is still testing' })
    expect(emit).toHaveBeenCalledWith('done')
  })
  it('is for whoever manages subscriptions (the owner and the sales manager) and for no one else', async () => {
    const { sfc, extendTrial } = load(['vendor.read'])
    const panel = sfc.setup({ subscription: sub() })
    expect(panel.blocked.value).toBe(true)
    panel.choose(); panel.reason.value = 'Customer asked for more time'
    await panel.perform(); expect(extendTrial).not.toHaveBeenCalled()
    expect(await sfc.html({ subscription: sub() })).toContain('vendor.customers.trial.readOnly')
  })
  it('shows the refusal through the vendor error map and keeps the form open', async () => {
    const { sfc, extendTrial } = load()
    extendTrial.mockRejectedValueOnce({ data: { code: 'trial_not_active' }, statusCode: 409 })
    const emit = vi.fn()
    const panel = sfc.setup({ subscription: sub() }, emit)
    panel.choose(); panel.reason.value = 'Customer asked for more time'
    await panel.perform()
    expect(panel.failure.value).toBe('vendor.commercialErrors.trial_not_active')
    expect(panel.open.value).toBe(true); expect(emit).not.toHaveBeenCalled()
  })
  it('has Arabic and English texts for what it shows, and none for ending a trial', () => {
    for (const lang of ['ar', 'en']) {
      const trial = JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../i18n/locales/${lang}/vendor.json`), 'utf8')).vendor.customers.trial
      for (const key of ['extend', 'reopen', 'extendHint', 'reopenHint', 'oldEnd', 'newEnd', 'days', 'reason', 'readOnly', 'blocked']) expect(trial[key], `${lang}.${key}`).toBeTruthy()
      expect(trial.end).toBeUndefined(); expect(trial.endHint).toBeUndefined()
    }
  })
})

describe('a stopped trial that cannot be reopened', () => {
  it('says which of the two reasons applies, by the field the control plane sends', async () => {
    const { sfc } = load()
    const reason = (over: Record<string, unknown>) => sfc.setup({ subscription: sub(over) }).blockedReason.value
    expect(reason({ state: 'suspended', trial_reopenable: false })).toBe('paidPeriod')
    expect(reason({ state: 'suspended', trial_reopenable: false, used_period_unpaid: true })).toBe('usedPeriod')
    expect(reason({ used_period_unpaid: true })).toBe('usedPeriod')
    expect(reason({ state: 'suspended', trial_reopenable: true })).toBeNull()
    expect(reason({})).toBeNull()
    expect(await sfc.html({ subscription: sub({ state: 'suspended', trial_reopenable: false }) })).toContain('vendor.customers.trial.blocked.paidPeriod')
    expect(await sfc.html({ subscription: sub({ used_period_unpaid: true }) })).toContain('vendor.customers.trial.blocked.usedPeriod')
    expect(await sfc.html({ subscription: sub({ state: 'suspended', trial_reopenable: true }) })).not.toContain('vendor.customers.trial.blocked')
  })
  it('words the refusal while a used period is owed, for extending and for cancelling the renewal', async () => {
    const { commercialErrorKey: key } = { commercialErrorKey }
    expect(key({ data: { code: 'used_period_unpaid' }, statusCode: 409 })).toBe('vendor.commercialErrors.used_period_unpaid')
  })
})

describe('days remaining and the tone of the dialog', () => {
  it('shows days only while the trial runs, never for a stopped or ended one', async () => {
    const { sfc } = load()
    expect(sfc.setup({ subscription: sub({ trial_ends_at: '2999-01-01T09:00:00.000Z' }) }).daysLeft.value).toBeGreaterThan(0)
    expect(sfc.setup({ subscription: sub({ trial_ends_at: '2000-01-01T09:00:00.000Z' }) }).daysLeft.value).toBe(0)
    for (const state of ['suspended', 'cancelled']) {
      expect(sfc.setup({ subscription: sub({ state, trial_ends_at: '2999-01-01T09:00:00.000Z' }) }).daysLeft.value, state).toBeNull()
      expect(await sfc.html({ subscription: sub({ state, trial_ends_at: '2999-01-01T09:00:00.000Z', trial_reopenable: true }) })).not.toContain('vendor.customers.trial.remaining')
    }
  })
  it('confirms in the primary tone: giving trial time destroys nothing', () => {
    const source = readFileSync(resolve(import.meta.dirname, '../vendor/TrialPanel.vue'), 'utf8')
    expect(source).toMatch(/<SharedInlineConfirm[^>]*color="primary"/)
    expect(source).not.toMatch(/<SharedInlineConfirm[^>]*color="error"/)
    expect(source).not.toMatch(/<UButton[^>]*color="error"/)
  })
})
