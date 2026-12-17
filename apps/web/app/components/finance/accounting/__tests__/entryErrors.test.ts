import { describe, expect, it } from 'vitest'
import { entryErrorKey } from '../entryErrors'

describe('entry errors', () => {
  it('maps the known codes to the accounting messages', () => {
    expect(entryErrorKey('unbalanced')).toBe('financeAccounting.errors.unbalanced')
    expect(entryErrorKey('has_reconciliations')).toBe('financeAccounting.errors.hasReconciliations')
    expect(entryErrorKey('asset_linked_entry')).toBe('financeAccounting.errors.assetLinkedEntry')
    expect(entryErrorKey('schedule_stop_required')).toBe('financeAccounting.errors.scheduleStopRequired')
    expect(entryErrorKey('nope')).toBeNull()
  })
})
