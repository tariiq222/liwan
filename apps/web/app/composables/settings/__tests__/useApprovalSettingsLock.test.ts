import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useApprovalSettingsLock } from '../useApprovalSettingsLock'

function read(me: { can_change_approval_settings?: boolean } | null) {
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('useMe', () => ({ me: Vue.ref(me) }))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const { locked, reason } = useApprovalSettingsLock()
  return [locked.value, reason.value]
}

describe('useApprovalSettingsLock', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('locks only when the server says so', () => {
    expect(read({ can_change_approval_settings: false })).toEqual([true, 'access.supportAccess.locked'])
    for (const me of [{ can_change_approval_settings: true }, {}, null]) expect(read(me)).toEqual([false, undefined])
  })
})
