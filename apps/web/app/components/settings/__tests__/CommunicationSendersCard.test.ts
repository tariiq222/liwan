import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as contracts from '@liwan/contracts'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationMessaging from '../../../utils/integrationMessaging'
import { providers, senders, twilio, unifonic } from '../../../../stories/settings/integrationFixtures'

const filename = resolve(import.meta.dirname, '../CommunicationSendersCard.vue')

const passthrough = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, [slots.actions?.(), slots.default?.()]) },
})
const choice = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('div', attrs) } })
const stubs = {
  ...DEFAULT_STUBS,
  ...Object.fromEntries(['SharedRecordSection', 'SharedPageState', 'SharedFilterBar', 'SharedInlineConfirm', 'SharedDataTable', 'SharedStatusBadge'].map(name => [name, passthrough])),
  SharedFilterChoice: choice,
}

const byTestId = (root: HostNode, testId: string) => findNode(root, candidate => candidate.props['data-testid'] === testId)
const values = (items: unknown) => (items as { value: string }[]).map(item => item.value)

async function mount(accounts: unknown[], senderRows: unknown[] = []) {
  const channelEnabled = new Map<string, () => boolean>()
  const component = loadShared(filename, {
    messages: {},
    modules: {
      '@liwan/contracts': contracts,
      '@/utils/integrationLabels': integrationLabels,
      '@/utils/integrationMessaging': integrationMessaging,
      '@/composables/useIntegrationConnections': {
        useIntegrationConnections: () => ({
          data: Vue.ref({ items: accounts, total: accounts.length }),
          isSuccess: Vue.ref(true),
          isLoading: Vue.ref(false),
          error: Vue.ref(null),
          refetch: async () => undefined,
        }),
      },
      '@/composables/useIntegrationProviders': {
        useIntegrationProviders: () => ({
          data: Vue.ref(providers),
          isSuccess: Vue.ref(true),
          isLoading: Vue.ref(false),
          error: Vue.ref(null),
          refetch: async () => undefined,
        }),
      },
      '@/composables/useIntegrationCommunications': {
        COMMUNICATION_PAGE_SIZE: 20,
        useIntegrationSenders: (filters: unknown, enabled?: unknown) => {
          const isPerChannel = Boolean(filters && typeof filters === 'object' && 'channel' in filters && typeof (filters as { channel?: unknown }).channel === 'string')
          if (isPerChannel && typeof enabled === 'function')
            channelEnabled.set((filters as { channel: string }).channel, enabled as () => boolean)
          const items = isPerChannel ? [] : senderRows
          return {
            data: Vue.ref({ items, total: items.length }),
            isSuccess: Vue.ref(true),
            isLoading: Vue.ref(false),
            error: Vue.ref(null),
            refetch: async () => undefined,
          }
        },
        useUpdateIntegrationSender: () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined }),
        useArchiveIntegrationSender: () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined }),
      },
    },
    globals: {
      useI18n: () => ({ t: (key: string) => key, te: () => false }),
      useToast: () => ({ add: () => undefined }),
    },
  })
  const app = hostRenderer.createApp(component, { canManage: true })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  await Vue.nextTick()
  return {
    channelChoices: () => values(byTestId(root, 'communication-senders-channel')!.props.items),
    hasNoSenderAlert: (channel: string) => byTestId(root, `communication-no-sender-${channel}`) !== undefined,
    queriesChannel: (channel: string) => Boolean(channelEnabled.get(channel)?.()),
  }
}

describe('CommunicationSendersCard channels by account provider', () => {
  it('shows only SMS for a tenant with only a Unifonic account', async () => {
    const card = await mount([unifonic])
    expect(card.channelChoices()).toEqual(['', 'sms'])
    expect(card.queriesChannel('sms')).toBe(true)
    expect(card.queriesChannel('whatsapp')).toBe(false)
    expect(card.queriesChannel('voice')).toBe(false)
    expect(card.hasNoSenderAlert('sms')).toBe(true)
    expect(card.hasNoSenderAlert('whatsapp')).toBe(false)
    expect(card.hasNoSenderAlert('voice')).toBe(false)
  })

  it('shows all channels for a tenant with a Twilio account', async () => {
    const card = await mount([twilio])
    expect(card.channelChoices()).toEqual(['', 'sms', 'whatsapp', 'voice'])
    expect(card.queriesChannel('sms')).toBe(true)
    expect(card.queriesChannel('whatsapp')).toBe(true)
    expect(card.queriesChannel('voice')).toBe(true)
    expect(card.hasNoSenderAlert('sms')).toBe(true)
    expect(card.hasNoSenderAlert('whatsapp')).toBe(true)
    expect(card.hasNoSenderAlert('voice')).toBe(true)
  })

  it('includes disabled accounts in the channel filter while checking only connected accounts for missing senders', async () => {
    const card = await mount([unifonic, { ...twilio, state: 'disabled' }])
    expect(card.channelChoices()).toEqual(['', 'sms', 'whatsapp', 'voice'])
    expect(card.queriesChannel('sms')).toBe(true)
    expect(card.queriesChannel('whatsapp')).toBe(false)
    expect(card.queriesChannel('voice')).toBe(false)
    expect(card.hasNoSenderAlert('sms')).toBe(true)
    expect(card.hasNoSenderAlert('whatsapp')).toBe(false)
    expect(card.hasNoSenderAlert('voice')).toBe(false)
  })

  it('keeps the channel filter for existing senders when no account is connected and shows no missing-sender notices', async () => {
    const card = await mount([{ ...twilio, state: 'disabled' }, { ...unifonic, state: 'error' }], [senders.items[0]!])
    expect(card.channelChoices()).toEqual(['', 'sms', 'whatsapp', 'voice'])
    expect(card.queriesChannel('sms')).toBe(false)
    expect(card.queriesChannel('whatsapp')).toBe(false)
    expect(card.queriesChannel('voice')).toBe(false)
    expect(card.hasNoSenderAlert('sms')).toBe(false)
    expect(card.hasNoSenderAlert('whatsapp')).toBe(false)
    expect(card.hasNoSenderAlert('voice')).toBe(false)
  })
})
