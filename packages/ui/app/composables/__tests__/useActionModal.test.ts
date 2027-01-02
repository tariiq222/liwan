import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { registerActionModal, useActionModalOpen } from '../usePageHeader'

describe('action modal heading signal', () => {
  beforeEach(() => {
    const count = Vue.ref(0)
    vi.stubGlobal('useState', () => count)
  })

  it('is closed until an action modal registers and closed again after it unregisters', () => {
    const open = useActionModalOpen()
    expect(open.value).toBe(false)
    const unregister = registerActionModal()
    expect(open.value).toBe(true)
    unregister()
    expect(open.value).toBe(false)
  })

  it('stays open while one of two overlapping modals remains', () => {
    const open = useActionModalOpen()
    const first = registerActionModal()
    const second = registerActionModal()
    first()
    expect(open.value).toBe(true)
    second()
    expect(open.value).toBe(false)
  })
})
