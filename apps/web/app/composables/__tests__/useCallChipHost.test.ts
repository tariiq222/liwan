import { ref } from 'vue'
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
