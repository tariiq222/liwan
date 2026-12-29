import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { CHANNEL_KIND_FEATURE } from '../../../composables/inbox/inboxChannelKind'
import { renderGated, type GatedCase } from '../../../utils/__tests__/renderGated'

// A channel kind switched off stops in both directions: history stays readable and nothing the server would refuse with
// `feature_not_included` is drawn. Each check pairs with the same screen while the kind is writable.
const kinds = Object.entries(CHANNEL_KIND_FEATURE) as Array<['whatsapp' | 'tiktok', string]>
const conversation = (kind: string, endsAt: string | null) => ({
  id: 5, channel: { id: 1, name: 'Support', kind, state: 'connected' }, reply_window_ends_at: endsAt, image_send_capable: true,
})
const message = {
  id: 3, direction: 'out', kind: 'text', body: 'Hi', created_at: '2026-12-01T08:00:00Z', delivery_state: 'sent', reactions: { agent: null, customer: null },
  attachments: [], reply_to: null, author: null, automated: false, campaign: null, template: null, media_failed: false, error: null, unconfirmed: false,
}
const list = <T>(items: T[]) => ({
  items: Vue.ref(items), isLoading: Vue.ref(false), isError: Vue.ref(false), error: Vue.ref(null), refetch: () => {},
  hasNextPage: Vue.ref(false), isFetchingNextPage: Vue.ref(false), fetchNextPage: () => {},
})
const thread = (kind: string): GatedCase => ({
  file: 'components/inbox/InboxThread.vue', props: { conversationId: 5, channelId: 1, channelKind: kind, canReply: true, windowOpen: true },
  hooks: {
    useInboxMessages: () => list([message, { ...message, id: 4, delivery_state: 'failed' }]),
    useInboxProviderError: () => ({ providerText: String }),
  },
})

describe.each(kinds)('a %s conversation', (kind, feature) => {
  const composer = (endsAt: string | null, retained: string[]) => renderGated(
    { file: 'components/inbox/InboxComposer.vue', props: { conversation: conversation(kind, endsAt) }, retained }, true,
  )
  const open = new Date(Date.now() + 3_600_000).toISOString()

  it('offers a note and the notice instead of a reply or a template while its module is off', async () => {
    const on = await composer(open, [])
    expect(on.control('inbox.composer.placeholder')).toHaveLength(1)
    expect(on.control('inbox-channel-off')).toEqual([])
    for (const endsAt of [open, null]) {
      const off = await composer(endsAt, [feature])
      expect(off.control('inbox-channel-off')).toHaveLength(1)
      expect(off.control('inbox.composer.notePlaceholder')).toHaveLength(1)
      expect(off.control('inbox.composer.placeholder')).toEqual([])
      expect(off.control('inbox-mode-toggle')).toEqual([])
      expect(off.control('inbox-send')).toHaveLength(1)
      expect([off.child('InboxTemplatePicker'), off.child('SharedFileField'), off.control('inbox-canned-button')]).toEqual([[], [], []])
      expect(off.html).not.toContain('inbox-window-closed')
    }
  })

  it('offers no quote, reaction or retry on a message while its module is off', async () => {
    const actions = (screen: Awaited<ReturnType<typeof renderGated>>) => [
      screen.control('inbox-reply-action').length, screen.control('inbox-react-action').length, screen.control('inbox.thread.retry').length,
    ]
    expect(actions(await renderGated(thread(kind), true))).toEqual([1, kind === 'tiktok' ? 0 : 1, 1])
    expect(actions(await renderGated({ ...thread(kind), retained: [feature] }, true))).toEqual([0, 0, 0])
  })

  it('offers no connection test and no enabling on its channel page while its module is off', async () => {
    const page = (state: string, retained: string[]) => renderGated({
      file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' }, retained,
      data: {
        useInboxChannel: {
          id: 4, name: 'Support', kind, state, connection: { id: 2, provider: kind === 'tiktok' ? 'tiktok' : 'meta', state: 'connected', label: 'x' },
          department: null, last_event_at: null, last_error: null, needs_reconnect: false, tiktok_welcome_audit: null,
        },
        useInboxChannelAccounts: { items: [] },
      },
      hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
    }, true)
    const offered = (screen: Awaited<ReturnType<typeof renderGated>>) => [screen.control('inbox-channel-test').length, screen.control('inbox-channel-toggle').length]
    expect(offered(await page('disabled', []))).toEqual([1, 1])
    expect(offered(await page('disabled', [feature]))).toEqual([0, 0])
    expect(offered(await page('connected', [feature]))).toEqual([0, 1])
  })
})

it('sends no pay link while WhatsApp, the only kind with orders, is off', async () => {
  const actions = (retained: string[]) => renderGated({
    file: 'components/inbox/InboxOrderActions.vue', retained,
    props: { orderId: 7, state: 'cart', paymentStatus: null, conversationId: 3, channelId: 1, windowOpen: true },
  }, true)
  expect((await actions([])).control('inbox-order-checkout')).toHaveLength(1)
  const off = await actions(['inbox.whatsapp'])
  expect(off.control('inbox-order-checkout')).toEqual([])
  expect(off.control('inbox-order-cancel')).toHaveLength(1)
})
