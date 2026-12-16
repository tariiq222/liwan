/** API error codes the asset pages explain in the user's language; any other code shows the server's own message. */
const CODE_KEYS = {
  not_draft: 'notDraft',
  period_locked: 'periodLocked',
  invalid_state: 'invalidState',
  immutable_with_posted_entries: 'immutableWithPostedEntries',
  asset_linked_to_bill: 'assetLinkedToBill',
  reason_required: 'reasonRequired',
  base_below_depreciated: 'baseBelowDepreciated',
  duration_before_posted: 'durationBeforePosted',
  has_posted_depreciation: 'hasPostedDepreciation',
  not_latest_posted_line: 'notLatestPostedLine',
} as const

export function assetErrorKey(code: string): string | null {
  const key = (CODE_KEYS as Record<string, string>)[code]
  return key ? `financeAssets.errors.${key}` : null
}

export function lockedAssetDates(details?: Record<string, unknown>): string[] {
  if (!Array.isArray(details?.lines)) return []
  return [...new Set(details.lines.flatMap((line: unknown) => {
    if (typeof line !== 'object' || line === null || !('date' in line)) return []
    return typeof line.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(line.date) ? [line.date] : []
  }))].sort()
}
