import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useProcessListPage } from '../listPage'

const lock = vi.hoisted(() => ({ locked: false }))
vi.mock('../../settings/useApprovalSettingsLock', () => ({ useApprovalSettingsLock: () => ({ locked: { get value() { return lock.locked } } }) }))

describe('the process list page', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('offers no new process to a locked support account', () => {
    vi.stubGlobal('computed', Vue.computed)
    vi.stubGlobal('reactive', Vue.reactive)
    vi.stubGlobal('useRoute', () => ({ query: {}, hash: '' }))
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
    vi.stubGlobal('useAccess', () => ({ can: () => true }))
    lock.locked = false
    expect(useProcessListPage().createTo).toBeDefined()
    lock.locked = true
    expect(useProcessListPage().createTo).toBeUndefined()
  })
})
