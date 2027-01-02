import { describe, expect, it } from 'vitest'
import { PLATFORM_READ_PAGE_SIZE } from '../platform/read/common.js'
import { platformOperationDetailInputSchema, platformOperationDetailSchema, platformOperationListInputSchema, platformOperationListSchema, platformOperationSchema } from '../platform/read/operations.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const operation = {
  id, workspace_id: id, workspace_name: 'Acme', customer_id: null, type: 'backup', status: 'verified', stage: 'verified', request_id: id,
  reason: 'shared_execution_verified', source: 'shared', created_at: at, updated_at: null, last_event_at: at,
}
const detail = {
  ...operation, events: [{ stage: 'verified', status: 'verified', at }], abandonment: null, recovery: { state: 'pending', requested_at: at },
  publication: { status: 'published', code: null }, deployment_incomplete: false, backup_unverified: false, retry: { allowed: false, reason: 'shared_not_retryable' },
}

describe('platform read contracts: operations', () => {
  it('accepts an operation and refuses an extra key, such as the stored result', () => {
    expect(platformOperationSchema.safeParse(operation).success).toBe(true)
    expect(platformOperationSchema.safeParse({ ...operation, result: {} }).success).toBe(false)
  })
  it('accepts a list and refuses an extra key', () => {
    const valid = { items: [operation], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }
    expect(platformOperationListSchema.safeParse(valid).success).toBe(true)
    expect(platformOperationListSchema.safeParse({ ...valid, extra: 1 }).success).toBe(false)
  })
  it('accepts the detail and refuses an extra key in it or in its parts', () => {
    expect(platformOperationDetailSchema.safeParse(detail).success).toBe(true)
    expect(platformOperationDetailSchema.safeParse({ ...detail, extra: 1 }).success).toBe(false)
    for (const state of ['requeued', 'cleaned', 'not_applied']) expect(platformOperationDetailSchema.safeParse({ ...detail, recovery: { state, requested_at: at } }).success).toBe(true)
    expect(platformOperationDetailSchema.safeParse({ ...detail, recovery: { state: 'pending', requested_at: at, error: 'x' } }).success).toBe(false)
    expect(platformOperationDetailSchema.safeParse({ ...detail, publication: { status: 'published', code: null, host: 'h' } }).success).toBe(false)
    expect(platformOperationDetailSchema.safeParse({ ...detail, events: [{ stage: 's', status: 's', at, extra: 1 }] }).success).toBe(false)
  })
  it('checks the inputs', () => {
    expect(platformOperationListInputSchema.parse({ status: 'attention' })).toEqual({ page: 1, status: 'attention' })
    expect(platformOperationListInputSchema.safeParse({ status: 'bogus' }).success).toBe(false)
    expect(platformOperationListInputSchema.safeParse({ workspace_id: 'nope' }).success).toBe(false)
    expect(platformOperationListInputSchema.safeParse({ extra: 1 }).success).toBe(false)
    expect(platformOperationDetailInputSchema.safeParse({ source: 'shared' }).success).toBe(true)
    expect(platformOperationDetailInputSchema.safeParse({}).success).toBe(false)
    expect(platformOperationDetailInputSchema.safeParse({ source: 'legacy', extra: 1 }).success).toBe(false)
  })
})
