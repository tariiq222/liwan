import { nextTick, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useCallChipHost } from '../useCallChipHost'
import { hasSessionTeardown } from '../../utils/sessionTeardown'

function host() {
  return useCallChipHost({
    surface: { capability: 'telephony.use', load: vi.fn() } as never,
    context: {
      $api: vi.fn(),
      t: (key: string) => key,
      me: ref(null),
      can: () => false,
      currentPath: () => '/',
    } as never,
    hydrated: ref(false),
    client: true,
  })
}

describe('useCallChipHost session teardown registration', () => {
  it('registers on the client and releases on dispose', () => {
    const view = host()
    expect(hasSessionTeardown()).toBe(true)
    void view.dispose()
    expect(hasSessionTeardown()).toBe(false)
  })
})

it('keeps the demo call log available without loading an active phone connection', async () => {
  const me = ref({ id: 7, company: { id: 1 }, capabilities: ['telephony.use'], platform: { is_demo: true, readable_features: ['telephony.enabled'], writable_features: ['telephony.enabled'] } })
  const load = vi.fn(async () => ({ createCallChip: () => ({ seam: {}, stop: async () => {} }) }))
  const view = useCallChipHost({ surface: { capability: 'telephony.use', load } as never, context: { me } as never, hydrated: ref(true), client: true })
  await nextTick()
  expect(load).not.toHaveBeenCalled()
  me.value.platform.is_demo = false
  await vi.waitFor(() => expect(load).toHaveBeenCalledTimes(1))
  await view.dispose()
})
