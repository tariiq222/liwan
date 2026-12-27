import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as contracts from '@liwan/contracts'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared, pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationMessaging from '../../../utils/integrationMessaging'
import { providers, senders, twilio, unifonic } from '../../../../stories/settings/integrationFixtures'

const filename = resolve(import.meta.dirname, '../CommunicationSendersCard.vue')

const passthrough = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, [slots.actions?.(), slots.default?.()]) },
})
const filterBar = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => Vue.h('div', { ...attrs, 'data-testid': 'filter-bar' }, slots.default?.()) },
})
const choice = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('div', attrs) } })
// The shared stand-in draws no slot on an empty state; the card's «connect account» action lives there.
const pageState = Vue.defineComponent({
  inheritAttrs: false, props: ['loading', 'error', 'empty'],
  setup(props, { attrs, slots }) {
    return () => props.empty && !props.loading && !props.error
      ? Vue.h('div', { 'data-testid': 'page-state-empty' }, slots.emptyAction?.())
      : Vue.h(pageStateStub, { ...attrs, ...props }, slots)
  },
})
const stubs = {
  ...DEFAULT_STUBS,
  ...Object.fromEntries(['SharedRecordSection', 'SharedInlineConfirm', 'SharedDataTable', 'SharedStatusBadge'].map(name => [name, passthrough])),
  SharedPageState: pageState,
  SharedFilterBar: filterBar,
  SharedFilterChoice: choice,
}

const byTestId = (root: HostNode, testId: string) => findNode(root, candidate => candidate.props['data-testid'] === testId)
const values = (items: unknown) => (items as { value: string }[]).map(item => item.value)

interface MountOptions {
  connectionsError?: unknown
  connectionsLoaded?: boolean
  providersError?: unknown
  providersLoaded?: boolean
  canManage?: boolean
}

async function mount(accounts: unknown[], senderRows: unknown[] = [], options: MountOptions = {}) {
  const channelEnabled = new Map<string, () => boolean>()
  const accountsData = Vue.ref<{ items: unknown[], total: number } | undefined>(
    (options.connectionsLoaded ?? !options.connectionsError) ? { items: accounts, total: accounts.length } : undefined,
  )
  const providersData = (options.providersLoaded ?? !options.providersError) ? providers : undefined
  let listFilters: Vue.ComputedRef<{ channel?: string }> | undefined
  const component = loadShared(filename, {
    messages: {},
    modules: {
      '@liwan/contracts': contracts,
      '@/utils/integrationLabels': integrationLabels,
      '@/utils/integrationMessaging': integrationMessaging,
      '@/composables/useIntegrationConnections': {
        useIntegrationConnections: () => ({
          data: accountsData,
          isSuccess: Vue.ref(!options.connectionsError),
          isLoading: Vue.ref(false),
          error: Vue.ref(options.connectionsError ?? null),
          refetch: async () => undefined,
        }),
      },
      '@/composables/useIntegrationProviders': {
        useIntegrationProviders: () => ({
          data: Vue.ref(providersData),
          isSuccess: Vue.ref(!options.providersError),
          isLoading: Vue.ref(false),
          error: Vue.ref(options.providersError ?? null),
          refetch: async () => undefined,
        }),
      },
      '@/composables/useIntegrationCommunications': {
        COMMUNICATION_PAGE_SIZE: 20,
        useIntegrationSenders: (filters: unknown, enabled?: unknown) => {
          const isPerChannel = Boolean(filters && typeof filters === 'object' && 'channel' in filters && typeof (filters as { channel?: unknown }).channel === 'string')
          if (isPerChannel && typeof enabled === 'function')
            channelEnabled.set((filters as { channel: string }).channel, enabled as () => boolean)
          else if (!isPerChannel)
            listFilters = filters as Vue.ComputedRef<{ channel?: string }>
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
  const app = hostRenderer.createApp(component, { canManage: options.canManage ?? true })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  await Vue.nextTick()
  return {
    hasFilterBar: () => byTestId(root, 'filter-bar') !== undefined,
    hasAddButton: () => byTestId(root, 'communication-sender-add') !== undefined,
    hasEmptyState: () => byTestId(root, 'page-state-empty') !== undefined,
    hasConnectAccount: () => byTestId(root, 'communication-connect-account') !== undefined,
    pageError: () => byTestId(root, 'page-state-error')?.props.error,
    channel: () => byTestId(root, 'communication-senders-channel')?.props.modelValue,
    channelChoices: () => values(byTestId(root, 'communication-senders-channel')!.props.items),
    listChannelFilter: () => listFilters?.value.channel,
    hasNoSenderAlert: (channel: string) => byTestId(root, `communication-no-sender-${channel}`) !== undefined,
    queriesChannel: (channel: string) => Boolean(channelEnabled.get(channel)?.()),
    async chooseChannel(value: string) {
      const update = byTestId(root, 'communication-senders-channel')!.props['onUpdate:modelValue'] as (next: string) => void
      update(value)
      await Vue.nextTick()
    },
    async setAccounts(next: unknown[]) {
      accountsData.value = { items: next, total: next.length }
      await Vue.nextTick()
    },
  }
}

describe('CommunicationSendersCard channels by account provider', () => {
  it('offers to connect an account, on an empty card, to a manager only', async () => {
    expect((await mount([])).hasConnectAccount()).toBe(true)
    expect((await mount([], [], { canManage: false })).hasConnectAccount()).toBe(false)
  })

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

  it('renders the filter bar when the tenant has only a disabled account and no rows', async () => {
    const card = await mount([{ ...twilio, state: 'disabled' }])
    expect(card.hasFilterBar()).toBe(true)
    expect(card.channelChoices()).toEqual(['', 'sms', 'whatsapp', 'voice'])
    expect(card.hasAddButton()).toBe(false)
  })

  it('clears the channel filter when accounts change so the selected channel is no longer offered', async () => {
    const card = await mount([twilio, unifonic])
    await card.chooseChannel('whatsapp')
    expect(card.channel()).toBe('whatsapp')
    expect(card.listChannelFilter()).toBe('whatsapp')
    await card.setAccounts([unifonic])
    expect(card.channelChoices()).toEqual(['', 'sms'])
    expect(card.channel()).toBe('')
    expect(card.listChannelFilter()).toBeUndefined()
  })

  it('shows the error state when loading providers fails without prior data', async () => {
    const error = new Error('providers failed')
    const card = await mount([twilio], [], { providersError: error })
    expect(card.pageError()).toBe(error)
    expect(card.hasFilterBar()).toBe(false)
  })

  it('shows the error state when loading connections fails without prior data', async () => {
    const error = new Error('connections failed')
    const card = await mount([twilio], [], { connectionsError: error })
    expect(card.pageError()).toBe(error)
    expect(card.hasFilterBar()).toBe(false)
  })

  it('keeps the card content when a background providers refetch fails after data loaded', async () => {
    const error = new Error('providers refetch failed')
    const card = await mount([twilio], [], { providersError: error, providersLoaded: true })
    expect(card.pageError()).toBeUndefined()
    expect(card.hasFilterBar()).toBe(true)
    expect(card.channelChoices()).toEqual(['', 'sms', 'whatsapp', 'voice'])
  })

  it('keeps the card content when a background connections refetch fails after data loaded', async () => {
    const error = new Error('connections refetch failed')
    const card = await mount([twilio], [], { connectionsError: error, connectionsLoaded: true })
    expect(card.pageError()).toBeUndefined()
    expect(card.hasFilterBar()).toBe(true)
    expect(card.channelChoices()).toEqual(['', 'sms', 'whatsapp', 'voice'])
  })

  it('keeps the empty state when a background connections refetch fails after empty data loaded', async () => {
    const error = new Error('connections refetch failed')
    const card = await mount([], [], { connectionsError: error, connectionsLoaded: true })
    expect(card.pageError()).toBeUndefined()
    expect(card.hasEmptyState()).toBe(true)
    expect(card.hasFilterBar()).toBe(false)
  })

  it('keeps the empty state when a background providers refetch fails after empty data loaded', async () => {
    const error = new Error('providers refetch failed')
    const card = await mount([], [], { providersError: error, providersLoaded: true })
    expect(card.pageError()).toBeUndefined()
    expect(card.hasEmptyState()).toBe(true)
    expect(card.hasFilterBar()).toBe(false)
  })
})
