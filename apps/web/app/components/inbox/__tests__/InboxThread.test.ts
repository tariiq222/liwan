import { afterEach, describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { ApiError } from '../../../composables/useApi'
import { useInboxChannelRefusal } from '../../../composables/inbox/inboxFeatures'
import { windowClosedErrorKey } from '../../../composables/inbox/inboxWindow'
import { mountScript } from './scriptHarness'
import { renderGated } from '../../../utils/__tests__/renderGated'

const filename = new URL('../InboxThread.vue', import.meta.url)
const windowClosed = Object.assign(new Error('refused'), { status: 422, details: { reason: 'inbox_window_closed' } })
const off = (feature: string) => new ApiError(403, 'feature_not_included', 'refused', undefined, { feature })

// The thread's retry toast: a send the server refused because the reply window closed is the one refusal whose
// sentence depends on the channel kind (WhatsApp sends a template after it, TikTok can send nothing at all).
function mount(kind: 'tiktok' | 'whatsapp' | undefined, refused: Error = windowClosed) {
  const toast = vi.fn()
  const refresh = vi.fn()
  vi.stubGlobal('useMe', () => ({ refresh }))
  let onError: ((e: unknown) => void) | undefined
  const { state } = mountScript(filename, {
    useMediaQuery: () => Vue.ref(false),
    useInboxChannelKindWritable: () => Vue.ref(true),
    useInboxChannelRefusal,
    DELIVERY_ICON: {},
    INBOX_REACTION_EMOJIS: [],
    inboxDayKey: (date: string) => date.slice(0, 10),
    useInboxProviderError: () => ({ providerText: () => '' }),
    useInboxMessages: () => ({
      items: Vue.ref([]), isLoading: Vue.ref(false), isError: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn(),
      hasNextPage: Vue.ref(false), isFetchingNextPage: Vue.ref(false), fetchNextPage: vi.fn(),
    }),
    useRetryInboxMessage: () => ({
      mutate: (_id: number, options: { onError: (e: unknown) => void }) => { onError = options.onError },
      isPending: Vue.ref(false), variables: Vue.ref(null),
    }),
    useReactToInboxMessage: () => ({ mutate: (_body: unknown, options: { onError: (e: unknown) => void }) => options.onError(refused) }),
    useRoute: () => ({ query: {} }),
    windowClosedErrorKey,
    useI18n: () => ({ t: (key: string) => `T(${key})` }),
    useToast: () => ({ add: toast }),
  }, { conversationId: 5, channelId: 1, channelKind: kind, canReply: true, windowOpen: true })
  return {
    state, toast, refresh,
    fail: () => { state.retryMessage(9); onError?.(refused) },
    react: () => state.pickReaction({ id: 9, reactions: { agent: null } }, 'x'),
  }
}

describe('InboxThread', () => {
  it.each(['fail', 'react'] as const)('reads the identity again, with no toast, when a %s is refused because the module went off', (action) => {
    const thread = mount('whatsapp', off('inbox.whatsapp'))
    thread[action]()
    expect(thread.refresh).toHaveBeenCalledOnce()
    expect(thread.toast).not.toHaveBeenCalled()
  })

  it.each(['fail', 'react'] as const)('keeps the toast when a %s is refused for another feature', (action) => {
    const thread = mount('whatsapp', off('inbox.catalog'))
    thread[action]()
    expect(thread.refresh).not.toHaveBeenCalled()
    expect(thread.toast).toHaveBeenCalledOnce()
  })

  it('shows the closed-window line of the channel kind when a retry is refused for the window', () => {
    const tiktok = mount('tiktok')
    tiktok.fail()
    expect(tiktok.toast).toHaveBeenLastCalledWith({ title: 'T(inbox.inbox_window_closed.tiktok)', color: 'error' })
    const whatsapp = mount('whatsapp')
    whatsapp.fail()
    expect(whatsapp.toast).toHaveBeenLastCalledWith({ title: 'T(inbox.inbox_window_closed.whatsapp)', color: 'error' })
  })

  it('keeps the server message while the conversation kind is not loaded yet', () => {
    const { toast, fail } = mount(undefined)
    fail()
    expect(toast).toHaveBeenLastCalledWith({ title: 'refused', color: 'error' })
  })
})

const message = (id: number, extra: object = {}) => ({
  id, direction: 'out', kind: 'text', body: 'Hi', created_at: '2026-10-30T12:00:00Z', delivery_state: 'sent', reactions: { agent: null, customer: null },
  attachments: [], reply_to: null, author: null, automated: false, campaign: null, template: null, media_failed: false, error: null, unconfirmed: false, ...extra,
})
const render = (items: object[], hydrated = true) => renderGated({
  file: 'components/inbox/InboxThread.vue', props: { conversationId: 5, channelId: 1, channelKind: 'whatsapp', canReply: true, windowOpen: true },
  hooks: {
    useHydrated: () => Vue.ref(hydrated),
    useInboxMessages: () => ({
      items: Vue.ref(items), isLoading: Vue.ref(false), isError: Vue.ref(false), error: Vue.ref(null), refetch: () => {},
      hasNextPage: Vue.ref(false), isFetchingNextPage: Vue.ref(false), fetchNextPage: () => {},
    }),
    useInboxProviderError: () => ({ providerText: String }),
  },
}, true)

describe('InboxThread day separators', () => {
  afterEach(() => { vi.unstubAllEnvs() })
  const around = [message(1, { created_at: '2026-10-30T20:30:00Z' }), message(2, { created_at: '2026-10-30T22:30:00Z' })]
  const separators = (html: string) => [...html.matchAll(/datetime="(\d{4}-\d{2}-\d{2})"/g)].map(match => match[1])

  it('separates messages on both sides of the viewer\'s local midnight', async () => {
    vi.stubEnv('TZ', 'Asia/Riyadh')
    expect(separators((await render(around)).html)).toEqual(['2026-10-30', '2026-10-31'])
  })

  it('draws none before hydration, where the viewer\'s day is not known to the server', async () => {
    const { html } = await render(around, false)
    expect(separators(html)).toEqual([])
    expect(html.match(/data-message-id=/g)).toHaveLength(2)
  })
})

describe('InboxThread retry', () => {
  it('is offered on a failed message, but not on one a campaign sent', async () => {
    const failed = (campaign: object | null) => message(1, { delivery_state: 'failed', campaign })
    expect((await render([failed(null)])).control('inbox.thread.retry')).toHaveLength(1)
    expect((await render([failed({ id: 2, name: 'Offer' })])).control('inbox.thread.retry')).toEqual([])
  })
})
