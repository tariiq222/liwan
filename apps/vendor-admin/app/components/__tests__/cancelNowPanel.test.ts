import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { commercialErrorKey } from '../../utils/vendorCommercial'
import { cancelNowVoids } from '../../utils/vendorSubscriptions'
import { formatBusinessDate } from '../../utils/vendorTime'
import { loadSfc } from './sfc'

const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
const invoice = (over: Record<string, unknown> = {}) => ({ id: 'i1', status: 'issued', total: money(34500), period_start: '2999-02-15', period_end: '2999-03-15', ...over })
// Counts and money are shown as the control plane's text with its parameters, so the test reads them back.
const useI18n = () => ({ t: (key: string, named?: Record<string, unknown>) => (named ? `${key}:${JSON.stringify(named)}` : key), locale: Vue.ref('en') })

function load(grants = ['vendor.subscriptions.manage']) {
  const cancelNow = vi.fn(async () => ({}))
  const sfc = loadSfc('components/vendor/CancelNowPanel.vue', {
    useI18n, useHydrated: () => Vue.ref(true), useVendorContext: () => ({ can: (grant: string) => grants.includes(grant) }), useVendorSubscriptions: () => ({ cancelNow }),
    formatCommercialMoney, commercialErrorKey, cancelNowVoids, formatBusinessDate,
  })
  return { sfc, cancelNow }
}
const subscription = { id: 's1', state: 'active' }

describe('ending a subscription now from the vendor console', () => {
  it('names the total of the unpaid invoices that will be voided, and says none when there is none', () => {
    const { sfc } = load()
    const some = sfc.setup({ subscription, invoices: [invoice(), invoice({ id: 'i2', total: money(10000) }), invoice({ id: 'i3', status: 'paid' })] })
    expect(some.voids.value).toMatchObject({ count: 2, total: money(44500) })
    expect(sfc.setup({ subscription, invoices: [invoice({ status: 'paid' })] }).voids.value?.total).toBeNull()
    // Invoices not offered to this account: the panel says what ending does and claims no figure.
    expect(sfc.setup({ subscription }).voids.value).toBeNull()
  })
  it('names an unpaid invoice that is for a period the customer already used', () => {
    const { sfc } = load()
    const rejected = invoice({ id: 'old', status: 'void', transfer_review: { state: 'rejected', activated: true, replacement_invoice_id: 'new' } })
    const replacement = invoice({ id: 'new', period_start: '2020-01-01', period_end: '2020-02-01' })
    expect(sfc.setup({ subscription, invoices: [rejected, replacement] }).voids.value?.used).toEqual({ period_start: '2020-01-01', period_end: '2020-02-01', total: money(34500) })
    expect(sfc.setup({ subscription, invoices: [invoice()] }).voids.value?.used).toBeNull()
  })
  it('asks for a reason of three characters or more and sends it once, then reports done', async () => {
    const { sfc, cancelNow } = load()
    const emit = vi.fn()
    const panel = sfc.setup({ subscription }, emit)
    panel.open.value = true
    panel.reason.value = 'ab'
    await panel.perform(); expect(cancelNow).not.toHaveBeenCalled()
    panel.reason.value = '  The contract ended  '
    await panel.perform()
    expect(cancelNow).toHaveBeenCalledWith('s1', 'The contract ended')
    expect(emit).toHaveBeenCalledWith('done')
    expect(panel.open.value).toBe(false)
  })
  it('belongs to those who manage subscriptions', async () => {
    const { sfc, cancelNow } = load(['vendor.read'])
    const panel = sfc.setup({ subscription })
    panel.open.value = true; panel.reason.value = 'The contract ended'
    await panel.perform(); expect(cancelNow).not.toHaveBeenCalled()
  })
  it('shows a refusal through the vendor error map', async () => {
    const { sfc, cancelNow } = load()
    cancelNow.mockRejectedValueOnce({ data: { code: 'transfer_review_pending' }, statusCode: 409 })
    const panel = sfc.setup({ subscription })
    panel.open.value = true; panel.reason.value = 'The contract ended'
    await panel.perform()
    expect(panel.failure.value).toBe('vendor.commercialErrors.transfer_review_pending')
    expect(panel.open.value).toBe(true)
  })
})
