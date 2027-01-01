import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { answer, renderGated } from '../../../utils/__tests__/renderGated'

// The server waits for the channel after the page's setup has run, so the form has to be filled from what arrives then:
// an empty server form against a filled client one is a hydration mismatch.
const channel = {
  id: 4, company_id: 1, name: 'Support', kind: 'whatsapp', state: 'connected', team: { id: 3, name: 'Sales' },
  connection: { id: 2, provider: 'meta', state: 'connected', label: 'x' },
}

describe('the channel page rendered on the server', () => {
  it('fills the name and the team from the channel that arrives after setup', async () => {
    const data = Vue.ref<typeof channel>()
    const screen = await renderGated({
      file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' },
      data: { useInboxChannelAccounts: { items: [] } },
      hooks: {
        useInboxChannel: () => ({ ...answer(), data }),
        useSsrQuerySeed: ((query: { data: { value: unknown } }, seed: (value: unknown) => void) => Vue.onServerPrefetch(() => {
          query.data.value = channel
          seed(channel)
        })) as never,
        useInboxProviderError: () => ({ providerText: String }),
        useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
      },
    }, true)
    expect(screen.control('inbox-channel-edit-name')[0]!.attrs.modelValue).toBe('Support')
    expect(screen.control('inbox-channel-edit-team')[0]!.attrs.modelValue).toBe('3')
  })
})
