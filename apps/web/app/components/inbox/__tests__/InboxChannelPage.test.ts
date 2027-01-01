import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { InboxChannelPatchSchema } from '@liwan/contracts'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import * as connections from '../../../composables/inbox/inboxChannelConnection'
import { channelKindLabelKey } from '../../../composables/inbox/inboxChannelKind'
import { openChannels } from '../../../composables/inbox/useInboxBoardChannels'
import { hasFeature } from '../../../modules/registry'
import { channelStatus } from '../../../composables/inbox/inboxPresentation'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'

const section = Vue.defineComponent({ inheritAttrs: false, props: ['title', 'description'], setup: (props, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [Vue.h('h2', props.title), Vue.h('p', props.description), slots.default?.()]) })

const FEATURES = ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok']

function renderChannelPage(provider: 'meta' | 'tiktok' | 'twilio', metaState?: 'connected' | 'error', manage = true, view = manage, { locked = false, team = null as { id: number; name: string } | null, lastError = null as string | null } = {}) {
  const kind = provider === 'tiktok' ? 'tiktok' : 'whatsapp'
  const mutation = () => ({ mutate: vi.fn(), isPending: Vue.ref(false) })
  const query = () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })
  const empty = Vue.defineComponent({ render: () => null })
  const marker = (id: string) => Vue.defineComponent({ render: () => Vue.h('div', { 'data-testid': id }) })
  const recordPage = Vue.defineComponent({
    setup: (_, { slots }) => () => Vue.h('main', [slots.actions?.(), slots.default?.()]),
  })
  return renderShared(resolve(import.meta.dirname, '../../../pages/settings/apps/inbox/channels/[id]/index.vue'), {}, {}, {
    globals: {
      useRoute: () => ({ params: { id: '4' } }),
      useMe: () => ({ me: Vue.ref({ platform: { readable_features: FEATURES, writable_features: FEATURES } }) }),
      useToast: () => ({ add: vi.fn() }),
      useAccess: () => ({
        can: (capability: string) => capability !== 'inbox.channels.manage' || manage,
        canView: (capability: string) => capability !== 'inbox.channels.manage' || view,
      }),
    },
    modules: {
      '@liwan/contracts': { InboxChannelPatchSchema },
      '@/composables/inbox/useInboxBoardChannels': { openChannels },
      '@/composables/inbox/useInboxBoardGate': { useInboxBoardGate: () => ({ ownCompany: (id: number) => id === 1, features: (key: string, write?: boolean) => hasFeature({ platform: { readable_features: FEATURES, writable_features: FEATURES } } as never, key, write) }) },
      '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(locked), reason: Vue.ref(locked ? 'locked-reason' : undefined) }) },
      '@liwan/ui/app/utils/pageHeaderTag': { statusTag },
      '@/components/inbox/InboxChannelFailedDeliveries.vue': empty,
      '@/components/inbox/InboxTikTokTurnOff.vue': empty,
      '@/components/inbox/InboxTwilioWebhook.vue': empty,
      '@/components/inbox/InboxMetaLinkFields.vue': empty,
      '@/components/inbox/InboxChannelTabs.vue': empty,
      '@/composables/inbox/inboxProviderError': { useInboxProviderError: () => ({ providerText: (value: string) => `Meta: ${value}` }) },
      '@/composables/inbox/useInboxCatalog': { useInboxCatalogEnabled: () => Vue.ref(true) },
      '@/composables/inbox/inboxFeatures': { useInboxFlowsEnabled: () => Vue.ref(true), useInboxWhatsAppEnabled: () => Vue.ref(true), useInboxTeamOpen: () => Vue.ref(true), useInboxChannelKindWritable: () => Vue.ref(true), useInboxChannelKindOff: () => Vue.ref(false) },
      '@/composables/inbox/inboxChannelKind': { channelKindLabelKey },
      '@/composables/inbox/inboxPresentation': { channelStatus },
      '@/components/inbox/InboxChannelOffNotice.vue': empty,
      '@/lib/vueQuerySsr': { useSsrQuerySeed: vi.fn() },
      '@/composables/inbox/inboxChannelConnection': connections,
      '@/composables/inbox/inboxTikTok': { inboxTikTokErrorKey: vi.fn() },
      '@/composables/inbox/inboxTikTokShortcuts': { SHORTCUT_AUDIT_TONE: {} },
      '@/composables/inbox/useInboxSettings': {
        useInboxChannel: () => ({
          ...query(), isPending: Vue.ref(false), data: Vue.ref({
            id: 4, company_id: 1, name: 'Support', kind, state: 'connected', team, last_error: lastError, connection: { id: 2, provider, state: 'connected' },
            meta_connection: metaState ? { id: 3, provider: 'meta', state: metaState } : null,
          }),
        }),
        useInboxChannelAccounts: query, useInboxTeams: query,
        usePatchInboxChannel: mutation, useTestInboxChannel: mutation,
        useSyncInboxTemplates: mutation, useDeleteInboxChannel: mutation,
      },
    },
    stubs: {
      SharedRecordPage: recordPage, SharedRecordSection: section, SharedUnsavedChanges: empty,
      UAlert: Vue.defineComponent({ props: ['description'], setup: props => () => Vue.h('p', { 'data-testid': 'channel-error' }, props.description) }),
      UFormField: Vue.defineComponent({ props: ['description'], setup: (props, { slots }) => () => Vue.h('div', [props.description, slots.default?.()]) }),
      UInput: empty, USelect: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('select', { 'data-testid': attrs['data-testid'], disabled: attrs.disabled }) }),
      InboxChannelCommerceSection: marker('inbox-channel-commerce'),
    },
  })
}

describe('the channel page', () => {
  it.each(['twilio', 'tiktok', 'meta'] as const)('attributes channel errors to %s', async (provider) => {
    const message = 'Unable to configure the incoming webhook.'
    const html = await renderChannelPage(provider, undefined, true, true, { lastError: message })
    expect(html).toContain(provider === 'meta' ? `Meta: ${message}` : message)
    if (provider !== 'meta') expect(html).not.toContain(`Meta: ${message}`)
  })

  it.each([
    { provider: 'meta', metaState: undefined, whatsapp: true, advanced: true },
    { provider: 'tiktok', metaState: undefined, whatsapp: false, advanced: false },
    { provider: 'twilio', metaState: undefined, whatsapp: true, advanced: false },
    { provider: 'twilio', metaState: 'connected', whatsapp: true, advanced: true },
    { provider: 'twilio', metaState: 'error', whatsapp: true, advanced: false },
  ] as const)('offers the supported actions for $provider (linked Meta state $metaState)', async ({ provider, metaState, whatsapp, advanced }) => {
    const html = await renderChannelPage(provider, metaState)
    expect(html).toContain('data-testid="inbox-channel-test"')
    // Every kind has automatic messages on the auto-reply board; a TikTok channel has the away message only.
    expect(html).toContain('data-testid="inbox-channel-automation"')
    for (const action of ['templates', 'sync']) {
      expect(html.includes(`data-testid="inbox-channel-${action}"`)).toBe(whatsapp)
    }
    // What TikTok shows when a chat opens is a step of the board.
    expect(html.includes('data-testid="inbox-channel-tiktok-board"')).toBe(provider === 'tiktok')
    for (const action of ['flows', 'commerce']) {
      expect(html.includes(`data-testid="inbox-channel-${action}"`)).toBe(advanced)
    }
  })

  it.each([
    { locked: true, team: { id: 7, name: 'Care' }, fenced: true },
    { locked: true, team: null, fenced: false },
    { locked: false, team: { id: 7, name: 'Care' }, fenced: false },
  ])('fences the held team and the delete while support is locked ($locked, $team)', async ({ fenced, ...state }) => {
    const html = await renderChannelPage('meta', undefined, true, true, state)
    const disabled = (id: string) => new RegExp(' disabled[ =>]').test(html.match(new RegExp(`<[a-z]+[^>]*data-testid="${id}"[^>]*>`))![0])
    expect(disabled('inbox-channel-edit-team')).toBe(fenced)
    expect(disabled('inbox-channel-delete')).toBe(fenced)
    expect(disabled('inbox-channel-toggle')).toBe(false)
    expect(html.includes('locked-reason')).toBe(fenced)
  })

  // Only a Twilio page reads the parsed body while rendering; that body is what a save sends.
  it.each([true, false])('leaves the held team out of the saved body only while support is locked (%s)', async (locked) => {
    const safeParse = vi.spyOn(InboxChannelPatchSchema, 'safeParse')
    await renderChannelPage('twilio', undefined, true, true, { locked, team: { id: 7, name: 'Care' } })
    expect(safeParse).toHaveBeenLastCalledWith(locked ? { name: 'Support' } : { name: 'Support', team_id: 7 })
    safeParse.mockRestore()
  })

  it('keeps the management actions hidden without channel management permission', async () => {
    const html = await renderChannelPage('meta', undefined, false)
    expect(html).not.toContain('data-testid="inbox-channel-test"')
  })

  it('keeps the navigation of a read-only inbox and offers no change', async () => {
    const html = await renderChannelPage('meta', undefined, false, true)
    for (const action of ['templates', 'flows', 'commerce']) expect(html).toContain(`data-testid="inbox-channel-${action}"`)
    for (const action of ['test', 'toggle', 'delete']) expect(html).not.toContain(`data-testid="inbox-channel-${action}"`)
  })
})
