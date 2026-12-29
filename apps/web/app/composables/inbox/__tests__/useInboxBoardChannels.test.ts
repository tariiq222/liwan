import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'

// The server answers every channel of the company; what is checked is which of them the picker offers.
const CHANNELS = [{ id: 1, name: 'Support', kind: 'whatsapp' }, { id: 2, name: 'Shop', kind: 'tiktok' }]
vi.mock('@tanstack/vue-query', () => ({
  keepPreviousData: undefined,
  useQuery: ({ enabled }: { enabled: unknown }) => ({ data: Vue.computed(() => (Vue.toValue(enabled as never) ? { items: CHANNELS, total: 2 } : undefined)), error: Vue.ref(null) }),
  useMutation: () => ({}), useQueryClient: () => ({}),
}))
vi.stubGlobal('computed', Vue.computed)
vi.stubGlobal('toValue', Vue.toValue)
vi.stubGlobal('useApi', () => ({ $api: vi.fn() }))
const { useInboxBoardChannels } = await import('../useInboxBoardChannels')

const FEATURES = ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.automation']
interface Tenant { readable?: readonly string[]; writable?: readonly string[]; capability?: string }
function offered({ readable = FEATURES, writable = readable, capability = 'inbox.channels.manage' }: Tenant = {}) {
  const channels = useInboxBoardChannels({ features: (key, write = false) => (write ? writable : readable).includes(key), can: key => key === capability })
  return channels.data.value?.map(channel => channel.id)
}

describe('the channels the board offers', () => {
  it('leaves out a kind whose module is off, also one kept for reading', () => {
    const without = FEATURES.filter(key => key !== 'inbox.tiktok')
    expect(offered()).toEqual([1, 2])
    expect(offered({ readable: without })).toEqual([1])
    expect(offered({ writable: without })).toEqual([1])
    expect(offered({ readable: FEATURES.filter(key => key !== 'inbox.whatsapp') })).toEqual([2])
  })

  it('keeps every kind on a tenant that can only read', () => {
    expect(offered({ writable: [] })).toEqual([1, 2])
  })

  it('offers none to a user who may read no channel list', () => {
    expect(offered({ capability: 'inbox.settings.manage' })).toEqual([])
  })
})
