import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { mountScript } from '../../components/inbox/__tests__/scriptHarness'

function mountPage(page: 'health' | 'profile', kind: 'whatsapp' | 'tiktok', provider = 'meta') {
  let profileEnabled: Vue.MaybeRefOrGetter<boolean> = false
  const channel = Vue.ref({ id: 2, name: 'Channel', kind, state: 'connected', connection: { provider }, health: { checked_at: null, quality_rating: 'unknown', messaging_limit: 'unknown' } })
  const { state } = mountScript(new URL(`../settings/apps/inbox/channels/[id]/${page}.vue`, import.meta.url), {
    ...Object.fromEntries(['InboxChannelActions', 'InboxChannelAlerts', 'InboxChannelFailedDeliveries', 'InboxChannelHealthCard', 'InboxChannelSending', 'InboxChannelTabs', 'InboxTwilioWebhook', 'InboxWebhookFields', 'InboxBusinessProfileForm', 'InboxChannelOffNotice'].map(name => [name, {}])),
    useRoute: () => ({ params: { id: '2' } }),
    useInboxProviderError: () => ({ providerText: (v: string) => v }),
    useInboxCampaignsEnabled: () => Vue.ref(true), useInboxWhatsAppWritable: () => Vue.ref(true), useInboxChannelKindOff: () => Vue.ref(false),
    useInboxChannel: () => ({ data: channel, error: Vue.ref(null), isPending: Vue.ref(false) }),
    useTestInboxChannel: () => ({ mutate: vi.fn(), isPending: Vue.ref(false) }),
    useInboxBusinessProfile: (_id: unknown, enabled: Vue.MaybeRefOrGetter<boolean>) => { profileEnabled = enabled; return { data: Vue.ref(null), isPending: Vue.ref(true) } },
    CHANNEL_STATE_TONE: { connected: 'success' }, statusTag: (v: unknown) => v,
    formatDateTime: (v: string) => v,
  }, {})
  return { state, profileEnabled: () => Vue.toValue(profileEnabled) }
}

describe('WhatsApp channel settings', () => {
  it.each(['health', 'profile'] as const)('%s ends with a not-found state for TikTok', (page) => {
    expect(mountPage(page, 'tiktok').state.pageError).toEqual({ status: 404 })
    expect(mountPage(page, 'whatsapp').state.pageError).toBeNull()
    expect(mountPage(page, 'whatsapp', 'twilio').state.pageError).toBeNull()
  })
  it('does not request a WhatsApp profile for a TikTok channel', () => {
    expect(mountPage('profile', 'tiktok').profileEnabled()).toBe(false)
    expect(mountPage('profile', 'whatsapp').profileEnabled()).toBe(true)
  })
})
