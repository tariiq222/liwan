import { computed, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useRailPins } from '../useRailPins'
import type { RailPinsCookie } from '../nav/railPins'

function harness(isDemo: boolean, saved: RailPinsCookie | null = null) {
  const me = ref({ id: 2, company: { id: 1 }, platform: { is_demo: isDemo } })
  const cookie = ref(saved)
  const state = ref(saved)
  const available = ref(['hr', 'crm'])
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useMe', () => ({ me }))
  vi.stubGlobal('useCookie', () => cookie)
  vi.stubGlobal('useState', () => state)
  return { me, cookie, state, available, pins: useRailPins(available) }
}

afterEach(() => vi.unstubAllGlobals())

describe('useRailPins', () => {
  it('starts unsaved demo empty and normal workspace full', () => {
    expect(harness(true).pins.pins.value).toEqual([])
    expect(harness(false).pins.pins.value).toEqual(['hr', 'crm'])
  })
  it('persists a filtered replacement and preserves it after reload', () => {
    const run = harness(true)
    expect(run.pins.hasSaved.value).toBe(false)
    run.pins.replace(['hr', 'forbidden', 'hr'])
    expect(run.pins.pins.value).toEqual(['hr'])
    expect(run.cookie.value).toEqual({ owner: '1:2', ids: ['hr'] })
    const reloaded = harness(true, run.cookie.value)
    expect(reloaded.pins.pins.value).toEqual(['hr'])
    expect(reloaded.pins.hasSaved.value).toBe(true)
  })
  it('distinguishes saved empty from unset and does not inherit another owner', () => {
    const run = harness(true)
    run.pins.replace([])
    expect(run.pins.hasSaved.value).toBe(true)
    expect(run.pins.pins.value).toEqual([])
    run.me.value.id = 3
    expect(run.pins.hasSaved.value).toBe(false)
    expect(run.pins.pins.value).toEqual([])
  })
  it('filters lost permission on reads and rejects unavailable toggles', () => {
    const run = harness(true, { owner: '1:2', ids: ['hr', 'crm'] })
    run.available.value = ['crm']
    expect(run.pins.pins.value).toEqual(['crm'])
    run.pins.toggle('forbidden')
    expect(run.cookie.value).toEqual({ owner: '1:2', ids: ['crm'] })
    run.pins.toggle('crm')
    expect(run.pins.pins.value).toEqual([])
  })
})
