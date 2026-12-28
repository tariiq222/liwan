import { describe, expect, it } from 'vitest'
import assert from 'node:assert/strict'
import { z } from 'zod'
import { profileReadPages, profileReadBatches, profileAwaitDelivery, profileInvoiceCatchup, profileInvoiceQueryKey } from '../app/components/platform-center/customers/profileData'

const schema = z.object({ items: z.array(z.object({ id: z.number(), customer_id: z.number() })), total: z.number() })
describe('current customer invoice catchup', () => {
  it('refreshes at save and bounded delays without requiring a subscription revision change', async () => {
    const waits: number[] = []
    let reads = 0
    await profileInvoiceCatchup(async () => { reads++ }, () => true, new AbortController().signal, async milliseconds => { waits.push(milliseconds) })
    assert.equal(reads, 3)
    assert.deepEqual(waits, [3000, 5000])
    assert.deepEqual(profileInvoiceQueryKey(224), ['platform-center', 'customer-invoices', 224, true])
  })
  it('stops after ownership changes, leaving, or authorization refusal', async () => {
    let current = true
    let reads = 0
    await profileInvoiceCatchup(async () => { reads++ }, () => current, new AbortController().signal, async () => { current = false })
    assert.equal(reads, 1)
    const controller = new AbortController()
    await profileInvoiceCatchup(async () => { reads++ }, () => true, controller.signal, async () => { controller.abort() })
    assert.equal(reads, 2)
    await profileInvoiceCatchup(async () => { reads++; throw { statusCode: 403 } }, () => true, new AbortController().signal, async () => {})
    assert.equal(reads, 3)
  })
  it('can issue one post-delivery refresh without cancelling delayed price catchup', async () => {
    let reads = 0
    const controller = new AbortController()
    await profileInvoiceCatchup(async () => { reads++ }, () => true, controller.signal, async () => { throw new Error('should not wait') }, [0])
    assert.equal(reads, 1)
    assert.equal(controller.signal.aborted, false)
  })
})
describe('customer profile pagination', () => {
  it('reads every page with the same customer filter', async () => {
    const source = await profileReadPages(async (_path, query) => {
      if (query.customer_id !== 7) throw new Error('wrong customer')
      return query.offset === 0 ? { items: [{ id: 1, customer_id: 7 }], total: 2 } : { items: [{ id: 2, customer_id: 7 }], total: 2 }
    }, '/subscriptions', schema, { customer_id: 7 }, 7, row => row.customer_id)
    expect(source).toEqual({ items: [{ id: 1, customer_id: 7 }, { id: 2, customer_id: 7 }], complete: true })
  })
  it('marks an interrupted source partial and retains verified rows', async () => {
    const failure = new Error('unavailable')
    const source = await profileReadPages(async (_path, query) => {
      if (query.offset) throw failure
      return { items: [{ id: 1, customer_id: 7 }], total: 2 }
    }, '/subscriptions', schema, { customer_id: 7 }, 7, row => row.customer_id)
    expect(source.items).toHaveLength(1)
    expect(source.complete).toBe(false)
    expect(source.error).toBe(failure)
  })
  it('refuses rows from a different customer even on later pages', async () => {
    await expect(profileReadPages(async (_path, query) => ({ items: [{ id: query.offset ? 2 : 1, customer_id: query.offset ? 8 : 7 }], total: 2 }), '/subscriptions', schema, { customer_id: 7 }, 7, row => row.customer_id)).rejects.toThrow('identity')
  })
  it('does not claim completion for repeated or truncated pages', async () => {
    const repeated = await profileReadPages(async () => ({ items: [{ id: 1, customer_id: 7 }], total: 2 }), '/subscriptions', schema, { customer_id: 7 }, 7, row => row.customer_id)
    expect(repeated.complete).toBe(false)
    const capped = await profileReadPages(async () => ({ items: [{ id: 1, customer_id: 7 }], total: 2 }), '/subscriptions', schema, { customer_id: 7 }, 7, row => row.customer_id, 1)
    expect(capped.complete).toBe(false)
  })
})

describe('bounded subscription delivery reads', () => {
  const signal = new AbortController().signal
  const pause = async () => {}
  it('waits through old revisions and in-flight policy until the read confirms delivery', async () => {
    let reads = 0
    const result = await profileAwaitDelivery(async () => ++reads, state => state === 3, signal, () => true, 5, pause)
    assert.deepEqual(result, { state: 3, confirmed: true })
    assert.equal(reads, 3)
  })
  it('stops at the bound with a recoverable unconfirmed answer', async () => {
    let reads = 0
    const result = await profileAwaitDelivery(async () => ++reads, () => false, signal, () => true, 3, pause)
    assert.deepEqual(result, { state: 3, confirmed: false })
    assert.equal(reads, 3)
  })
  it('bounds the default delivery window to thirty reads', async () => {
    let reads = 0
    const result = await profileAwaitDelivery(async () => ++reads, () => false, signal, () => true, undefined, pause)
    assert.deepEqual(result, { state: 30, confirmed: false })
  })
  it('does not read again after session, customer, or subscription draft ownership changes', async () => {
    let current = true
    let reads = 0
    await assert.rejects(profileAwaitDelivery(async () => ++reads, () => false, signal, () => current, 3, async () => { current = false }), { name: 'AbortError' })
    assert.equal(reads, 1)
    await assert.rejects(profileAwaitDelivery(async () => ++reads, () => true, AbortSignal.abort(), () => true, 3, pause), { name: 'AbortError' })
    assert.equal(reads, 1)
  })
  it('recovers transient reads but stops immediately on authorization refusal', async () => {
    let reads = 0
    assert.deepEqual(await profileAwaitDelivery(async () => { if (++reads === 1) throw new Error('unavailable'); return reads }, () => true, signal, () => true, 3, pause), { state: 2, confirmed: true })
    reads = 0
    await assert.rejects(profileAwaitDelivery(async () => { reads++; throw { status: 403 } }, () => true, signal, () => true, 3, pause))
    assert.equal(reads, 1)
  })
})

describe('customer source authorization and request bounds', () => {
  it('discards a source when authorization is revoked on a later page', async () => {
    await expect(profileReadPages(async (_path, query) => {
      if (query.offset) throw Object.assign(new Error('forbidden'), { status: 403 })
      return { items: [{ id: 1, customer_id: 7 }], total: 2 }
    }, '/subscriptions', schema, { customer_id: 7 }, 7, row => row.customer_id)).rejects.toThrow('forbidden')
  })
  it('bounds state requests and preserves failures as settled results', async () => {
    let active = 0
    let peak = 0
    const result = await profileReadBatches([1, 2, 3, 4, 5], async value => {
      active++; peak = Math.max(peak, active)
      await Promise.resolve()
      active--
      if (value === 3) throw new Error('unavailable')
      return value * 2
    }, 2)
    expect(peak).toBe(2)
    expect(result.map(row => row.status)).toEqual(['fulfilled', 'fulfilled', 'rejected', 'fulfilled', 'fulfilled'])
    expect(result[4]).toEqual({ status: 'fulfilled', value: 10 })
  })
})
