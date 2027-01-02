import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { mountScript } from './scriptHarness'

const filename = new URL('../InboxAgentsSection.vue', import.meta.url)

const asked: unknown[] = []

function mount() {
  const { state } = mountScript(filename, {
    useMe: () => ({ me: Vue.ref({ id: 1 }) }),
    useAccess: () => ({ can: () => true }),
    useInboxTeamWritable: () => Vue.ref(true),
    useInboxTeamOpen: () => Vue.ref(true),
    refDebounced: (source: unknown) => source,
    useInboxAgents: (_enabled: unknown, term: unknown) => { asked.push(term); return { data: Vue.ref({ items: [{ id: 1 }, { id: 2 }] }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => {} } },
    useSetInboxAgentAvailability: () => ({ mutate: () => {}, isPending: Vue.ref(false) }),
    INBOX_AGENT_STATUS_TONE: {}, inboxAgentStatus: () => 'available',
  }, {})
  return state
}

describe('InboxAgentsSection search', () => {
  it('passes the typed term to the agents query and reports a search only for a non-blank term', () => {
    const state = mount()
    const term = asked.at(-1) as { value: string }
    expect(state.searching).toBe(false)
    state.search = '  '
    expect(state.searching).toBe(false)
    state.search = 'سارة'
    expect(term.value).toBe('سارة')
    expect(state.searching).toBe(true)
  })
})
