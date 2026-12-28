import { describe, expect, it } from 'vitest'
import { z } from 'zod'
import { profileReadPages, profileReadBatches } from '../app/components/platform-center/customers/profileData'

const schema = z.object({ items: z.array(z.object({ id: z.number(), customer_id: z.number() })), total: z.number() })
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
