import { ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useCallChipHost } from '../useCallChipHost'
import { hasSessionTeardown } from '../../utils/sessionTeardown'

function host(client: boolean) {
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
    client,
  })
}

describe('useCallChipHost session teardown registration', () => {
  it('registers nothing when rendered on the server', () => {
    const view = host(false)
    expect(hasSessionTeardown()).toBe(false)
    void view.dispose()
  })

  it('registers on the client and releases on dispose', () => {
    const view = host(true)
    expect(hasSessionTeardown()).toBe(true)
    void view.dispose()
    expect(hasSessionTeardown()).toBe(false)
  })
})
