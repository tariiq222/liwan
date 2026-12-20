import { describe, expect, it } from 'vitest'
import { dealRelease, guidePrice } from '../../__tests__/dealFixtures'
import { guidePricesFromRows, guideRowProblem, guideRows, type GuideRowDraft } from '../vendorGuidePrices'

const row = (over: Partial<GuideRowDraft> = {}): GuideRowDraft => ({ item: 'user', unit: 'month', guide: '30', floor: '25', included: '3', ...over })

describe('the guide price table', () => {
  it('has a row for each application on sale and each unit of capacity, with the proposed included quantities', () => {
    const rows = guideRows(dealRelease, [])
    expect(rows.filter(r => r.unit === 'month').map(r => r.item)).toEqual(['app:crm', 'app:sales', 'app:hr', 'user', 'storage_gb', 'branch'])
    expect(rows).toHaveLength(12)
    expect(rows.filter(r => r.unit === 'year' && !r.item.startsWith('app:')).map(r => r.included)).toEqual(['3', '10', '0'])
    expect(guidePricesFromRows(rows)).toEqual([])
  })
  it('keeps stored rows through a round trip, the row of an application no longer on sale too', () => {
    const stored = [guidePrice('app:old', 100, 100), guidePrice('user', 3000, 2500, 5, 'year')]
    const rows = guideRows(dealRelease, stored)
    expect(guidePricesFromRows(rows).sort((a, b) => a.item.localeCompare(b.item))).toEqual(stored)
  })
  it('names what stops a row: a missing or bad price, a floor above the guide, a bad quantity', () => {
    expect(guideRowProblem(row())).toBeNull()
    expect(guideRowProblem(row({ guide: '', floor: '' }))).toBeNull()
    expect(guideRowProblem(row({ guide: '' }))).toBe('guide'); expect(guideRowProblem(row({ floor: '1.234' }))).toBe('floor')
    expect(guideRowProblem(row({ floor: '31' }))).toBe('belowFloor'); expect(guideRowProblem(row({ included: '-1' }))).toBe('included')
  })
})
