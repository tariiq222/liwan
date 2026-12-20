import { GUIDE_INCLUDED_DEFAULTS, guidePriceSchema, type CatalogRelease, type GuidePrice } from '@liwan/commercial-contracts'
import { CURRENCY, EXPONENT, minorToInput, parseCount, parseVendorMoneyInput } from './vendorCommercial'
import { sellableApps } from './vendorEntitlement'

export const GUIDE_UNITS = ['month', 'year'] as const
export type GuideUnit = (typeof GUIDE_UNITS)[number]
export type CapacityItem = keyof typeof GUIDE_INCLUDED_DEFAULTS
export const CAPACITY_ITEMS = Object.keys(GUIDE_INCLUDED_DEFAULTS) as CapacityItem[]
export const isCapacityItem = (item: string): item is CapacityItem => (CAPACITY_ITEMS as string[]).includes(item)

/** One row of the table as typed. Both prices blank: the item has no guide price for that unit. */
export type GuideRowDraft = { item: string; unit: GuideUnit; guide: string; floor: string; included: string }
export type GuideRowProblem = 'guide' | 'floor' | 'belowFloor' | 'included'

/** A row for each application on sale and each unit of capacity, monthly and yearly, plus any stored row whose application is no longer on sale, so saving never drops it unseen. */
export function guideRows(release: CatalogRelease | undefined, stored: readonly GuidePrice[]): GuideRowDraft[] {
  const items = [...new Set([...sellableApps(release).map(app => `app:${app.id}`), ...stored.map(row => row.item).filter(item => !isCapacityItem(item)), ...CAPACITY_ITEMS])]
  return GUIDE_UNITS.flatMap(unit => items.map((item) => {
    const row = stored.find(price => price.item === item && price.unit === unit)
    return {
      item, unit, guide: row ? minorToInput(row.guide_minor, row.exponent) : '', floor: row ? minorToInput(row.floor_minor, row.exponent) : '',
      included: isCapacityItem(item) ? String(row?.included ?? GUIDE_INCLUDED_DEFAULTS[item]) : '0',
    }
  }))
}

const isBlank = (row: GuideRowDraft) => !row.guide.trim() && !row.floor.trim()
const priceOf = (row: GuideRowDraft) => ({
  item: row.item, unit: row.unit, guide_minor: parseVendorMoneyInput(row.guide), floor_minor: parseVendorMoneyInput(row.floor), currency: CURRENCY, exponent: EXPONENT, included: parseCount(row.included),
})
/** What stops a row, by the contract's own schema; null for a good row and for one left without a price. */
export function guideRowProblem(row: GuideRowDraft): GuideRowProblem | null {
  if (isBlank(row)) return null
  const issue = guidePriceSchema.safeParse(priceOf(row)).error?.issues[0]
  if (!issue) return null
  if (issue.message === 'guide_price_below_floor') return 'belowFloor'
  return issue.path[0] === 'guide_minor' ? 'guide' : issue.path[0] === 'floor_minor' ? 'floor' : 'included'
}
/** The table to store: the rows that have a price. Read only when no row has a problem. */
export const guidePricesFromRows = (rows: readonly GuideRowDraft[]): GuidePrice[] => rows.filter(row => !isBlank(row)).map(row => guidePriceSchema.parse(priceOf(row)))
