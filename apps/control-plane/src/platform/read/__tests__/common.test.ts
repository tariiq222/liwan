import { describe, expect, it } from 'vitest'
import { z } from 'zod'
import { AUDIT_PAGE_SIZE, BACKUP_STATUS_PAGE_SIZE } from '@liwan/commercial-contracts'
import { PLATFORM_READ_PAGE_SIZE, platformListSchema } from '@liwan/commercial-contracts/platform/read'
import { OPERATION_FEED_PAGE_SIZE } from '../../../operation-feed.js'
import { listAnswer, pageOffset, recordAnswer, uuidPath } from '../common.js'

const item = z.strictObject({ id: z.string() })
const list = platformListSchema(item)

describe('platform read answers', () => {
  it('pages every list by the page size of the console readers it reuses', () => {
    expect([AUDIT_PAGE_SIZE, BACKUP_STATUS_PAGE_SIZE, OPERATION_FEED_PAGE_SIZE]).toEqual([PLATFORM_READ_PAGE_SIZE, PLATFORM_READ_PAGE_SIZE, PLATFORM_READ_PAGE_SIZE])
  })

  it('offsets a page by the fixed page size', () => {
    expect([1, 2, 10].map(pageOffset)).toEqual([0, PLATFORM_READ_PAGE_SIZE, 9 * PLATFORM_READ_PAGE_SIZE])
  })

  it('builds a list answer and throws on an item with a key the schema does not name', () => {
    expect(listAnswer(list, 2, [{ id: 'a' }], 26)).toEqual({ status: 200, data: { items: [{ id: 'a' }], total: 26, page: 2, page_size: PLATFORM_READ_PAGE_SIZE } })
    expect(() => listAnswer(list, 1, [{ id: 'a', secret: 'x' }], 1)).toThrow()
  })

  it('validates a record answer and throws on an extra key', () => {
    expect(recordAnswer(item, { id: 'a' })).toEqual({ status: 200, data: { id: 'a' } })
    expect(() => recordAnswer(item, { id: 'a', secret: 'x' })).toThrow()
  })

  it('matches only a lowercase uuid in a path', () => {
    const pattern = new RegExp(`^/x/${uuidPath}$`)
    expect(pattern.test('/x/11111111-1111-4111-8111-111111111111')).toBe(true)
    expect(pattern.test('/x/not-a-uuid')).toBe(false)
  })
})
