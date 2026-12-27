import { computed, ref, toValue } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'

const state = vi.hoisted(() => ({ scheduleId: null as any, baselineEnabled: null as any }))
vi.mock('../useProjectBaselines', () => ({ useBaselineVariance: (_id: unknown, enabled: unknown) => { state.baselineEnabled = enabled; return { data: ref(undefined) } } }))
vi.mock('../useProjectSchedule', () => ({ useProjectSchedule: (id: unknown) => { state.scheduleId = id; return { data: ref(undefined) } } }))
vi.mock('@/utils/projectSchedule', () => import('../../utils/projectSchedule'))
import { useProjectTimeline } from '../useProjectTimeline'

afterEach(() => vi.unstubAllGlobals())
describe('timeline optional baseline overlay', () => {
  it('keeps the schedule open while skipping baselines when their feature is disabled', () => {
    const me = ref({ entitlements: { 'pmo.enabled': true, 'pmo.baselines': false } })
    vi.stubGlobal('computed', computed)
    vi.stubGlobal('ref', ref)
    vi.stubGlobal('useMe', () => ({ me }))
    vi.stubGlobal('useRoute', () => ({ query: {} }))
    vi.stubGlobal('useRouter', () => ({ replace: vi.fn() }))
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: () => true, locale: ref('en') }))
    useProjectTimeline(ref(7), ref(undefined), true)
    expect(toValue(state.scheduleId)).toBe(7)
    expect(toValue(state.baselineEnabled)).toBe(false)
    me.value.entitlements['pmo.baselines'] = true
    expect(toValue(state.baselineEnabled)).toBe(true)
  })
})
