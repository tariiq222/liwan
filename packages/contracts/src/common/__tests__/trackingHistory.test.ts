import { describe, expect, it } from 'vitest'
import { TrackingHistoryPageSchema } from '../trackingHistory'

const CHANGE = { field: 'user_id', label: 'Salesperson', old: 'Sara', new: '', old_id: 9, new_id: null }
const ITEM = { id: 4, author: { id: 12, name: 'Omar' }, at: '2026-12-25T09:00:00Z', changes: [CHANGE] }

describe('TrackingHistoryPageSchema', () => {
  it('is the {items, total} page of who changed what and when', () => {
    const page = { items: [ITEM, { ...ITEM, id: 3, author: null }], total: 2 }
    expect(TrackingHistoryPageSchema.parse(page)).toEqual(page)
  })

  it('takes the numbers and booleans Odoo formats for numeric and boolean fields', () => {
    const changes = [
      { ...CHANGE, field: 'expected_revenue', old: 0, new: 1250.5, old_id: null },
      { ...CHANGE, field: 'active', old: true, new: false, old_id: null },
    ]
    const page = { items: [{ ...ITEM, changes }], total: 1 }
    expect(TrackingHistoryPageSchema.parse(page)).toEqual(page)
  })

  it('requires both record ids and refuses an unknown key or a time that is not UTC', () => {
    const { new_id: _newId, ...withoutId } = CHANGE
    expect(TrackingHistoryPageSchema.safeParse({ items: [{ ...ITEM, changes: [withoutId] }], total: 1 }).success).toBe(false)
    expect(TrackingHistoryPageSchema.safeParse({ items: [{ ...ITEM, body: 'x' }], total: 1 }).success).toBe(false)
    expect(TrackingHistoryPageSchema.safeParse({ items: [{ ...ITEM, at: '2026-12-25 09:00:00' }], total: 1 }).success).toBe(false)
  })
})
