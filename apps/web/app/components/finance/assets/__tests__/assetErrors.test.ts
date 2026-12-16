import { describe, expect, it } from 'vitest'
import { assetErrorKey, lockedAssetDates } from '../assetErrors'

describe('asset errors', () => {
  it('maps the known codes to the assets messages', () => {
    expect(assetErrorKey('not_draft')).toBe('financeAssets.errors.notDraft')
    expect(assetErrorKey('period_locked')).toBe('financeAssets.errors.periodLocked')
    expect(assetErrorKey('reason_required')).toBe('financeAssets.errors.reasonRequired')
    expect(assetErrorKey('base_below_depreciated')).toBe('financeAssets.errors.baseBelowDepreciated')
    expect(assetErrorKey('duration_before_posted')).toBe('financeAssets.errors.durationBeforePosted')
    expect(assetErrorKey('immutable_with_posted_entries')).toBe('financeAssets.errors.immutableWithPostedEntries')
    expect(assetErrorKey('asset_linked_to_bill')).toBe('financeAssets.errors.assetLinkedToBill')
    expect(assetErrorKey('not_latest_posted_line')).toBe('financeAssets.errors.notLatestPostedLine')
    expect(assetErrorKey('nope')).toBeNull()
  })

  it('renders only distinct dates from the structured locked-line refusal', () => {
    expect(lockedAssetDates({ lines: [{ date: '2026-02-28' }, null, { date: '2026-01-31' }, { date: '2026-02-28' }, { date: 1 }] }))
      .toEqual(['2026-01-31', '2026-02-28'])
    expect(lockedAssetDates()).toEqual([])
  })
})
