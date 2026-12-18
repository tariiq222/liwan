import { describe, expect, it } from 'vitest'
import type { InventoryPickingDetail } from '@liwan/contracts'
import { countBody, countDraftValid, scrapBody, scrapDraftValid } from '../inventoryAdjustmentDraft'
import { addDraftLine, removeDraftLine, type DraftLine } from '../inventoryLines'
import { doneValid, initialDone, shortLineCount, transferBody, transferDraftValid, validateBody } from '../inventoryPickingDraft'

const line = (productId: number, quantity: number | null): DraftLine => ({ productId, name: `p${productId}`, quantity })

describe('draft lines', () => {
  it('adds a product once and starts it at the given number', () => {
    const lines = addDraftLine([], { productId: 1, name: 'زيت' }, 1)
    expect(lines).toEqual([{ productId: 1, name: 'زيت', quantity: 1 }])
    expect(addDraftLine(lines, { productId: 1, name: 'زيت' }, 5)).toEqual(lines)
    expect(addDraftLine(lines, { productId: 2, name: 'سكر' }, null)[1]!.quantity).toBeNull()
    expect(removeDraftLine(lines, 1)).toEqual([])
  })
})

describe('transfer draft', () => {
  const draft = { sourceId: 1, destinationId: 2, scheduledDate: null, note: '  ', lines: [line(5, 2)] }

  it('needs two different places and lines above zero', () => {
    expect(transferDraftValid(draft)).toBe(true)
    expect(transferDraftValid({ ...draft, destinationId: 1 })).toBe(false)
    expect(transferDraftValid({ ...draft, sourceId: null })).toBe(false)
    expect(transferDraftValid({ ...draft, lines: [] })).toBe(false)
    expect(transferDraftValid({ ...draft, lines: [line(5, 0)] })).toBe(false)
    expect(transferDraftValid({ ...draft, lines: [line(5, null)] })).toBe(false)
  })

  it('sends only what was filled in', () => {
    expect(transferBody(draft)).toEqual({ source_location_id: 1, destination_location_id: 2, lines: [{ product_id: 5, quantity: 2 }] })
    expect(transferBody({ ...draft, scheduledDate: '2026-12-20', note: ' نقل ' })).toMatchObject({ scheduled_date: '2026-12-20', note: 'نقل' })
  })
})

describe('count and scrap drafts', () => {
  it('accepts a count of zero but not an empty one', () => {
    expect(countDraftValid({ locationId: 3, note: '', lines: [line(1, 0)] })).toBe(true)
    expect(countDraftValid({ locationId: 3, note: '', lines: [line(1, null)] })).toBe(false)
    expect(countDraftValid({ locationId: null, note: '', lines: [line(1, 4)] })).toBe(false)
    expect(countBody({ locationId: 3, note: ' جرد ', lines: [line(1, 0)] })).toEqual({ location_id: 3, note: 'جرد', lines: [{ product_id: 1, count: 0 }] })
  })

  it('needs a product, a place and a quantity above zero for a scrap', () => {
    expect(scrapDraftValid({ productId: 1, locationId: 2, quantity: 1, reason: '' })).toBe(true)
    expect(scrapDraftValid({ productId: 1, locationId: 2, quantity: 0, reason: '' })).toBe(false)
    expect(scrapDraftValid({ productId: null, locationId: 2, quantity: 1, reason: '' })).toBe(false)
    expect(scrapBody({ productId: 1, locationId: 2, quantity: 3, reason: ' تالف ' })).toEqual({ product_id: 1, location_id: 2, quantity: 3, reason: 'تالف' })
    expect(scrapBody({ productId: 1, locationId: 2, quantity: 3, reason: ' ' })).not.toHaveProperty('reason')
  })
})

describe('validating a picking', () => {
  const lines: InventoryPickingDetail['lines'] = [
    { id: 10, product: { id: 1, name: 'زيت' }, unit: null, demand: 5, reserved: 5, done: 0 },
    { id: 11, product: { id: 2, name: 'سكر' }, unit: null, demand: 4, reserved: 0, done: 0 },
  ]

  it('starts each line at what is reserved, or the whole demand when nothing is', () => {
    expect(initialDone(lines)).toEqual({ 10: 5, 11: 4 })
  })

  it('sends the typed quantities, and an empty body only when every line is done as reserved', () => {
    expect(validateBody(lines, { 10: 5, 11: 4 })).toEqual({ lines: [{ line_id: 10, quantity: 5 }, { line_id: 11, quantity: 4 }] })
    expect(validateBody([lines[0]!], { 10: 5 })).toEqual({})
    expect(validateBody([lines[0]!], { 10: 2 })).toEqual({ lines: [{ line_id: 10, quantity: 2 }] })
  })

  it('counts the lines left short and refuses an empty, negative or over-demand quantity', () => {
    expect(shortLineCount(lines, { 10: 5, 11: 1 })).toBe(1)
    expect(doneValid(lines, { 10: 5, 11: 4 })).toBe(true)
    expect(doneValid(lines, { 10: 0, 11: 0 })).toBe(false)
    expect(doneValid(lines, { 10: 6, 11: 4 })).toBe(false)
    expect(doneValid(lines, { 10: null, 11: 4 })).toBe(false)
    expect(doneValid(lines, { 10: -1, 11: 4 })).toBe(false)
  })
})
