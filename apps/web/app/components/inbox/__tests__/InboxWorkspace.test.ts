import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import type { InboxConversationDetail } from '@liwan/contracts'
import { isWhatsAppChannel } from '../../../composables/inbox/inboxChannelKind'
import { mountScript } from './scriptHarness'

const filename = new URL('../InboxWorkspace.vue', import.meta.url)

// Orders and the catalog are WhatsApp only: the server refuses them on a TikTok conversation (422
// `inbox_channel_kind_unsupported`), so the commerce query is not asked for and the orders toggle and panel stay out.
function mount(channel: Omit<InboxConversationDetail['channel'], 'id' | 'name'>, ordersOpen = true, { writable = true, unread = false } = {}) {
  const commerceEnabled = vi.fn()
  const kpisEnabled = vi.fn()
  const markRead = vi.fn()
  const { state } = mountScript(filename, {
    useRoute: () => ({ query: {}, path: '/inbox/5' }),
    useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
    useEscapeBack: vi.fn(),
    useInboxCatalogEnabled: () => Vue.ref(true), useInboxCatalogOpen: () => Vue.ref(true),
    useInboxWhatsAppEnabled: () => Vue.ref(true),
    useInboxTeamWritable: () => Vue.ref(true), useInboxTeamOpen: () => Vue.ref(true), useInboxAnyKindWritable: () => Vue.ref(true),
    useInboxChannelCommerce: (_id: unknown, enabled: () => boolean) => { commerceEnabled.mockImplementation(enabled); return { data: Vue.ref(null) } },
    useInboxConversation: () => ({ data: Vue.ref({ id: 5, can_reply: true, can_assign: true, unread, contact: {}, channel: { id: 1, name: 'Support', ...channel } }), error: Vue.ref(null), refetch: vi.fn() }),
    useInboxConversations: () => ({ data: Vue.ref({ items: [], total: 1 }) }),
    useMarkInboxConversationRead: () => ({ mutate: markRead }),
    useInboxWritable: () => Vue.ref(writable),
    useKpiVisibility: () => ({ shown: Vue.ref(true) }),
    useInboxConversationKpis: (_scope: unknown, enabled: Vue.Ref<boolean>) => { kpisEnabled.mockImplementation(() => enabled.value); return { tiles: Vue.ref([]), loading: Vue.ref(false) } },
    parseInboxListRoute: () => ({ assignee: 'all' }),
    serializeInboxListRoute: () => ({}),
    inboxContactName: () => 'x',
    isWhatsAppChannel,
    EmptyState: null, avatarProps: () => ({}), InboxAvailabilitySwitch: null, InboxComposer: null, InboxConversationActions: null, InboxOpportunityHeaderAction: null, InboxContactPanel: null, InboxOrderPanel: null,
    InboxConversationList: null, InboxThread: null, ApiError: class {}, CHANNEL_KIND_ICON: {}, CONVERSATION_STATE_TONE: {}, CSAT_TONE: {}, INBOX_PRIORITY_TONE: {}, replyWindowOpen: () => true,
  }, { conversationId: 5, ordersOpen })
  return { state, commerceEnabled, kpisEnabled, markRead }
}

describe('InboxWorkspace read-only', () => {
  it('marks an opened conversation read and offers reply and assign while the inbox is writable', () => {
    const { state, markRead } = mount({ kind: 'whatsapp' }, false, { unread: true })
    expect(markRead).toHaveBeenCalledExactlyOnceWith(5)
    expect([state.data.can_reply, state.data.can_assign]).toEqual([true, true])
  })

  it('changes nothing on open and offers no reply or assign while the inbox is read-only', () => {
    const { state, markRead, commerceEnabled } = mount({ kind: 'whatsapp' }, false, { writable: false, unread: true })
    expect(markRead).not.toHaveBeenCalled()
    expect([state.data.can_reply, state.data.can_assign]).toEqual([false, false])
    expect(commerceEnabled()).toBe(false)
  })
})

describe('InboxWorkspace orders', () => {
  it('offers the orders toggle and panel and asks for the commerce answer on a WhatsApp conversation', () => {
    const { state, commerceEnabled } = mount({ kind: 'whatsapp' })
    expect(state.ordersAvailable).toBe(true)
    expect(state.ordersOpen).toBe(true)
    expect(commerceEnabled()).toBe(true)
  })

  it('asks for no KPI counts while a conversation is open', () => {
    expect(mount({ kind: 'whatsapp' }).kpisEnabled()).toBe(false)
  })

  it('offers none of them on a TikTok conversation', () => {
    const { state, commerceEnabled } = mount({ kind: 'tiktok' })
    expect(state.ordersAvailable).toBe(false)
    expect(state.ordersOpen).toBe(false)
    expect(commerceEnabled()).toBe(false)
  })

  it.each([false, true])('uses the working Meta link for Twilio orders (has_meta=%s)', (has_meta) => {
    const { state, commerceEnabled } = mount({ kind: 'whatsapp', provider: 'twilio', has_meta })
    expect(state.ordersAvailable).toBe(has_meta)
    expect(state.ordersOpen).toBe(has_meta)
    expect(commerceEnabled()).toBe(has_meta)
  })

  it('gates the orders toggle on that same answer', () => {
    const source = readFileSync(filename, 'utf8')
    expect(source).toContain('<UTooltip v-if="ordersAvailable"')
    expect(source).not.toContain('v-if="catalogOn"')
  })
})
