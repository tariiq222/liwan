import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { mountScript } from './scriptHarness'
import { CHANNEL_KIND_FEATURE } from '../../../composables/inbox/inboxChannelKind'
import { answer, renderGated, type GatedCase } from '../../../utils/__tests__/renderGated'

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
  const composer = (endsAt: string | null, retained: string[], writable = true) => renderGated(
    { file: 'components/inbox/InboxComposer.vue', props: { conversation: conversation(kind, endsAt) }, retained, real: ['InboxChannelOffNotice'] }, writable,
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

  it('announces the notice to a screen reader', async () => {
    expect((await composer(open, [feature])).control('inbox-channel-off').map(found => found.attrs.role)).toEqual(['status'])
  })

  it('does not call the module off on a tenant that is only read-only', async () => {
    expect((await composer(open, [], false)).control('inbox-channel-off')).toEqual([])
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
          team: null, last_event_at: null, last_error: null, needs_reconnect: false, tiktok_welcome_audit: null,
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

// WhatsApp off on the screens that only WhatsApp has. A read-only tenant keeps its own alerts: the notice is never drawn.
const whatsappOff = ['inbox.whatsapp']
const offNotice = async (gated: GatedCase, writable: boolean, retained: string[]) =>
  (await renderGated({ ...gated, retained, real: ['InboxChannelOffNotice'] }, writable)).control('inbox-channel-off')
const channels = { items: [], total: 0 }

it.each([
  'pages/inbox/campaigns/index.vue', 'pages/inbox/campaigns/new.vue', 'pages/inbox/campaigns/[campaignId].vue',
  'pages/inbox/campaigns/audiences/index.vue', 'pages/inbox/campaigns/audiences/new.vue', 'pages/inbox/campaigns/audiences/[audienceId].vue',
])('%s says campaigns wait while WhatsApp is off', async (file) => {
  const page = { file, params: { campaignId: '3', audienceId: '3' } }
  expect((await offNotice(page, true, whatsappOff)).map(found => found.attrs.description)).toEqual(['inbox.channelOff.campaigns'])
  expect(await offNotice(page, true, [])).toEqual([])
  expect(await offNotice(page, false, [])).toEqual([])
})

it('offers no test send on a campaign while WhatsApp is off', async () => {
  const page = (retained: string[]) => renderGated({
    file: 'pages/inbox/campaigns/[campaignId].vue', params: { campaignId: '3' }, retained,
    data: { useInboxCampaign: { id: 3, name: 'Offer', state: 'draft', channel: { id: 4, name: 'Support' }, template: { id: 1, name: 't', category: 'marketing' }, audience: { id: 1, name: 'All' }, can_edit: true } },
  }, true)
  expect((await page([])).child('InboxCampaignTestSend')).toHaveLength(1)
  const off = await page(whatsappOff)
  expect(off.child('InboxCampaignTestSend')).toEqual([])
  // The server takes a launch or a resume while the module is off and holds the messages, so the actions stay.
  expect(off.child('InboxCampaignActions')).toHaveLength(1)
})

describe.each(kinds)('a connected %s channel while its module is off', (kind, feature) => {
  const row = { id: 4, company_id: 1, name: 'Support', kind, state: 'connected', team: null, connection: { id: 2, provider: kind === 'tiktok' ? 'tiktok' : 'meta', state: 'connected', label: 'x' } }
  const screens: Array<[string, GatedCase, string]> = [
    ['the channels card', { file: 'components/inbox/InboxChannelsSection.vue', data: { useInboxChannels: { items: [row], total: 1 } } }, 'SharedStatusBadge'],
    ['its page', {
      file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' }, data: { useInboxChannel: row, useInboxChannelAccounts: { items: [] } },
      hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
    }, 'SharedRecordPage'],
  ]

  it.each(screens)('is said to be off on %s, not connected', async (_name, gated, holder) => {
    const shown = async (retained: string[]) => {
      const screen = await renderGated({ ...gated, retained, real: ['InboxChannelOffNotice'] }, true)
      const { attrs } = screen.child(holder)[0]!
      const label = holder === 'SharedStatusBadge' ? attrs.label : (attrs.tags as Array<{ label: string }>)[0]!.label
      return [screen.control('inbox-channel-off').length, label]
    }
    expect(await shown([])).toEqual([0, 'inbox.channelStates.connected'])
    expect(await shown([feature])).toEqual([1, 'inbox.channelStates.moduleOff'])
  })
})

describe('the templates of a channel while WhatsApp is off', () => {
  const list: GatedCase = {
    file: 'components/inbox/InboxTemplateList.vue', props: { channelId: 4 }, real: ['InboxChannelOffNotice'],
    data: { useInboxChannelTemplates: { items: [], total: 0 } },
  }

  it('says why, and asks for no new or synced template', async () => {
    const on = await renderGated(list, true)
    expect([on.control('inbox-channel-off').length, on.control('inbox-template-create').length]).toEqual([0, 1])
    expect(on.html).toContain('inbox.templates.empty<')
    const off = await renderGated({ ...list, retained: ['inbox.whatsapp'] }, true)
    expect([off.control('inbox-channel-off').length, off.control('inbox-template-create').length]).toEqual([1, 0])
    expect(off.html).toContain('inbox.templates.emptyReadonly<')
  })
})

// The messages of a channel are on the auto-reply board, which does not offer a channel of an off kind.
describe.each(kinds)('the entries to the automatic messages of a %s channel', (kind, feature) => {
  const entry = async (gated: GatedCase, id: string, writable: boolean, retained: string[]) =>
    (await renderGated({ ...gated, retained }, writable)).control(id)
  const section = (company = 1): GatedCase => ({
    file: 'components/inbox/InboxChannelsSection.vue', capabilities: ['inbox.automation.manage'],
    data: { useInboxChannelWork: { items: [{ id: 4, company_id: company, name: 'Support', kind, team: null }], total: 1 } },
  })
  const page = (company = 1): GatedCase => ({
    file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' },
    data: {
      useInboxChannel: {
        id: 4, company_id: company, name: 'Support', kind, state: 'connected', connection: { id: 2, provider: kind === 'tiktok' ? 'tiktok' : 'meta', state: 'connected', label: 'x' },
        team: null, last_event_at: null, last_error: null, needs_reconnect: false, tiktok_welcome_audit: null,
      },
      useInboxChannelAccounts: { items: [] },
    },
    hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
  })

  it.each([['the channels list', section, 'inbox-work-automation-4'], ['the channel page', page, 'inbox-channel-automation']] as const)(
    '%s offers them only while the module is on, for a channel of the working company', async (_name, gated, id) => {
      expect(await entry(gated(), id, true, [])).toHaveLength(1)
      expect(await entry(gated(), id, true, [feature])).toEqual([])
      expect(await entry(gated(), id, false, [])).toHaveLength(1)
      expect(await entry(gated(2), id, true, [])).toEqual([])
    },
  )
})

describe('the WhatsApp business profile page', () => {
  const page = async (writable: boolean, retained: string[]) => {
    const enabled: boolean[] = []
    const screen = await renderGated({
      file: 'pages/settings/apps/inbox/channels/[id]/profile.vue', params: { id: '4' }, retained, real: ['InboxChannelOffNotice'],
      data: { useInboxChannel: { id: 4, name: 'Support', kind: 'whatsapp', state: 'connected', connection: { id: 2, provider: 'meta', state: 'connected', app_id: '1' } } },
      hooks: {
        useInboxBusinessProfile: (_id: never, on: never) => {
          enabled.push((on as { value: boolean }).value)
          return answer((on as { value: boolean }).value ? { about: '' } : undefined)
        },
      },
    }, writable)
    return { enabled, screen }
  }

  it('asks Meta nothing while WhatsApp is off, and says why', async () => {
    const off = await page(true, whatsappOff)
    expect(off.enabled).toEqual([false])
    expect(off.screen.control('inbox-channel-off')).toHaveLength(1)
    expect(off.screen.child('InboxBusinessProfileForm')).toEqual([])
    expect(off.screen.child('SharedLoadingSkeleton')).toEqual([])
    expect(off.screen.child('InboxChannelTabs')).toHaveLength(1)
  })

  it.each([true, false])('reads the profile on a tenant that has WhatsApp (writable: %s)', async (writable) => {
    const { enabled, screen } = await page(writable, [])
    expect(enabled).toEqual([true])
    expect(screen.control('inbox-channel-off')).toEqual([])
    expect(screen.child('InboxBusinessProfileForm')).toHaveLength(1)
  })
})

describe('forms while WhatsApp is off', () => {
  const flow = {
    id: 5, channel: { id: 4, name: 'Support' }, name: 'Form', category: 'lead_generation', language: 'ar', status: 'draft', supported: true, editable: true,
    provider_flow_id: '1', error_count: 0, submission_count: 0, validation_errors: [], screens: [],
  }
  const pair = async (gated: GatedCase) => [await renderGated(gated, true), await renderGated({ ...gated, retained: whatsappOff, real: ['InboxChannelOffNotice'] }, true)] as const

  it('offers no new form and no sync', async () => {
    const [list, listOff] = await pair({ file: 'components/inbox/InboxFlowList.vue', props: { channelId: 4 }, data: { useInboxChannelFlows: { items: [], total: 0 } } })
    expect([list.control('inbox-flow-create').length, listOff.control('inbox-flow-create').length]).toEqual([1, 0])
    const [page, pageOff] = await pair({ file: 'pages/inbox/flows/channels/[id]/index.vue', params: { id: '4' }, data: { useInboxChannelRef: { name: 'Support', provider: 'meta', has_meta: true } } })
    expect([page.control('inbox-flows-sync').length, pageOff.control('inbox-flows-sync').length]).toEqual([1, 0])
    const [create, createOff] = await pair({ file: 'pages/inbox/flows/channels/[id]/new.vue', params: { id: '4' } })
    expect([create.child('InboxFlowCreateForm').length, createOff.child('InboxFlowCreateForm').length]).toEqual([1, 0])
    expect(createOff.control('inbox-channel-off')).toHaveLength(1)
    expect(createOff.child('SharedForbiddenState')).toEqual([])
  })

  it('opens a form read only, with no preview, publish, copy or delete', async () => {
    const [page, pageOff] = await pair({ file: 'pages/inbox/flows/channels/[id]/[flowId].vue', params: { id: '4', flowId: '5' }, data: { useInboxFlow: flow } })
    expect([page, pageOff].map(screen => screen.child('InboxFlowBuilder').map(found => Boolean(found.attrs.readonly)))).toEqual([[false], [true]])
    for (const status of ['draft', 'published']) {
      const [actions, actionsOff] = await pair({ file: 'components/inbox/InboxFlowLifecycle.vue', props: { flow: { ...flow, status } } })
      const offered = (screen: typeof actions) => ['preview-link', 'publish', 'copy', 'deprecate', 'delete'].filter(name => screen.control(`inbox-flow-${name}`).length)
      expect(offered(actions)).toEqual(status === 'draft' ? ['preview-link', 'publish', 'copy', 'delete'] : ['preview-link', 'copy', 'deprecate'])
      expect(offered(actionsOff)).toEqual([])
      expect(actionsOff.control('inbox.flows.responses.open')).toHaveLength(1)
    }
  })
})

describe('catalog while WhatsApp is off', () => {
  const pair = async (gated: GatedCase) => [await renderGated(gated, true), await renderGated({ ...gated, retained: whatsappOff, real: ['InboxChannelOffNotice'] }, true)] as const

  it.each([
    ['components/inbox/InboxCatalogsSection.vue', 'inbox-catalog-connect-cta'], ['pages/inbox/catalog/index.vue', 'inbox-catalog-connect'],
  ])('%s offers no connection', async (file, control) => {
    const [on, off] = await pair({ file, data: { useInboxCatalogs: channels } })
    expect([on.control(control).length, off.control(control).length]).toEqual([1, 0])
  })

  it('offers no connection form at its address', async () => {
    const [on, off] = await pair({ file: 'pages/inbox/catalog/new.vue' })
    expect([on.child('InboxCatalogConnectForm').length, off.child('InboxCatalogConnectForm').length]).toEqual([1, 0])
    expect(off.control('inbox-channel-off')).toHaveLength(1)
    expect(off.child('SharedForbiddenState')).toEqual([])
  })

  const commerce = (catalog: object | null) => ({
    file: 'components/inbox/InboxChannelCommerceSection.vue', props: { channelId: 4, manage: true },
    data: { useInboxChannelCommerce: { catalog, cart_enabled: true, catalog_visible: true, paid_notice_enabled: true, paid_notice_text: 'Paid' } },
  })

  it('locks the two Meta switches of a number and keeps the paid notice', async () => {
    const [on, off] = await pair(commerce({ id: 2, name: 'Shop' }))
    const disabled = (screen: typeof on) => ['cart', 'visible', 'paid-notice', 'paid-notice-text'].map(name => Boolean(screen.control(`inbox-channel-${name}`)[0]?.attrs.disabled))
    expect(disabled(on)).toEqual([false, false, false, false])
    expect(disabled(off)).toEqual([true, true, false, false])
  })

  it('offers no connection link on a number with no catalog', async () => {
    const [on, off] = await pair(commerce(null))
    expect([on, off].map(screen => screen.control('inbox.catalog.connect.title').length)).toEqual([1, 0])
  })
})

it('offers no channel to connect for templates or forms while WhatsApp, the kind they need, is off', async () => {
  for (const section of ['templates', 'flows']) {
    const picker = (retained: string[]) => renderGated({
      file: 'components/inbox/InboxChannelPicker.vue', props: { section }, retained, data: { useInboxChannels: channels },
    }, true)
    expect((await picker([])).control('inbox-channel-picker-connect')).toHaveLength(1)
    expect((await picker(whatsappOff)).control('inbox-channel-picker-connect')).toEqual([])
  }
})

describe('the Meta account of a Twilio channel while WhatsApp is off', () => {
  const account = { id: 7, provider: 'meta', state: 'connected', app_id: '1', label: 'Shop' }
  const channelPage = (linked: boolean) => {
    const asked: boolean[] = []
    const gated: GatedCase = {
      file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' },
      data: {
        useInboxChannel: {
          id: 4, name: 'Support', kind: 'whatsapp', state: 'connected', connection: { id: 2, provider: 'twilio', state: 'connected', label: 'x' },
          meta_connection: linked ? account : null, meta_phone_number_id: linked ? '123' : null, team: null,
        },
        useInboxTeams: { items: [] },
      },
      hooks: {
        useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
        useInboxChannelAccounts: (_kind: never, on: never) => {
          asked.push((on as { value: boolean }).value)
          return answer({ items: [] })
        },
      },
    }
    return { asked, gated }
  }

  it.each([['retained off', { retained: ['inbox.whatsapp'] }], ['off', { featuresOff: ['inbox.whatsapp'] }]])('asks for no account while %s, and offers nothing to link', async (_name, off) => {
    const { asked, gated } = channelPage(false)
    const screen = await renderGated({ ...gated, ...off }, true)
    expect(asked).toEqual([false])
    expect(screen.child('InboxMetaLinkFields')).toEqual([])
  })

  it('keeps the linked account to unlink, and lets nothing new be linked', async () => {
    const on = channelPage(true)
    expect((await renderGated(on.gated, true)).child('InboxMetaLinkFields').map(found => found.attrs.unlinkOnly)).toEqual([false])
    expect(on.asked).toEqual([true])
    const off = channelPage(true)
    const fields = (await renderGated({ ...off.gated, retained: ['inbox.whatsapp'] }, true)).child('InboxMetaLinkFields')
    expect(fields.map(found => [found.attrs.unlinkOnly, found.attrs.accounts])).toEqual([[true, [account]]])
  })

  it('lists only the linked account once WhatsApp goes off, whatever the list held before', async () => {
    const other = { ...account, id: 8, label: 'Other' }
    const off = channelPage(true)
    const screen = await renderGated({
      ...off.gated, retained: ['inbox.whatsapp'],
      // A query switched off still answers what it read while it was on.
      hooks: { ...off.gated.hooks, useInboxChannelAccounts: () => answer({ items: [account, other] }) },
    }, true)
    expect(screen.child('InboxMetaLinkFields').map(found => found.attrs.accounts)).toEqual([[account]])
  })

  it('saves an unlink and no other change of the account while WhatsApp is off', async () => {
    const idle = () => ({ mutate: vi.fn(), isPending: Vue.ref(false) })
    const { state, stop } = mountScript(new URL('../../../pages/settings/apps/inbox/channels/[id]/index.vue', import.meta.url), {
      InboxChannelFailedDeliveries: null, InboxTikTokTurnOff: null, InboxTwilioWebhook: null, InboxMetaLinkFields: null, InboxChannelTabs: null,
      statusTag: () => ({}), channelKindLabelKey: () => '', CHANNEL_STATE_TONE: {}, SHORTCUT_AUDIT_TONE: {},
      channelCanManageMeta: () => false, connectionOptionLabel: () => '', connectionPagePath: () => '', selectableAccounts: () => [],
      inboxTikTokErrorKey: () => null,
      InboxChannelPatchSchema: { safeParse: (data: unknown) => ({ success: true, data }) },
      useRoute: () => ({ params: { id: '4' } }), useInboxProviderError: () => ({ providerText: String }),
      useInboxChannel: () => ({ data: Vue.ref({ id: 4, name: 'Support', kind: 'whatsapp', state: 'connected', connection: { provider: 'twilio' }, meta_connection: account, meta_phone_number_id: '123', team: null }), error: Vue.ref(null), isPending: Vue.ref(false) }),
      useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }), useInboxTeams: () => ({ data: Vue.ref({ items: [] }) }),
      usePatchInboxChannel: idle, useTestInboxChannel: idle, useSyncInboxTemplates: idle, useDeleteInboxChannel: idle,
      useInboxChannelAccounts: () => ({ data: Vue.ref(undefined) }), useInboxTeamOpen: () => Vue.ref(false),
      useInboxBoardGate: () => ({ features: () => true }), openChannels: () => [],
      useInboxChannelKindWritable: () => Vue.ref(false),
      InboxChannelOffNotice: null, useInboxChannelKindOff: () => Vue.ref(false), useSsrQuerySeed: () => {},
      useInboxCatalogEnabled: () => Vue.ref(false), useInboxWhatsAppEnabled: () => Vue.ref(false), useInboxFlowsEnabled: () => Vue.ref(false),
    }, {})
    state.metaConnection = 'none'
    state.metaPhone = ''
    await Vue.nextTick()
    expect(state.details.data).toEqual({ name: 'Support', meta_connection_id: null, meta_phone_number_id: null })
    // Choosing the linked account again: the fields clear the number on a change, and it comes back with the account.
    state.metaConnection = '7'
    await Vue.nextTick()
    expect([state.metaPhone, state.detailsDirty]).toEqual(['123', false])
    stop()
  })

  it('locks the number of the linked account while only unlinking is allowed', async () => {
    const fields = (unlinkOnly: boolean) => renderGated({
      file: 'components/inbox/InboxMetaLinkFields.vue',
      props: { accounts: [account], connection: '7', phone: '123', disabled: false, canOpenIntegrations: false, unlinkOnly },
    }, true)
    const locked = async (unlinkOnly: boolean) => (await fields(unlinkOnly)).control('inbox-channel-meta-phone-id').map(found => Boolean(found.attrs.disabled))
    expect([await locked(false), await locked(true)]).toEqual([[false], [true]])
  })
})

describe('the forms page of a channel whose reference the server refuses', () => {
  const page = async (status: number, featuresOff: string[]) => {
    const screen = await renderGated({
      file: 'pages/inbox/flows/channels/[id]/index.vue', params: { id: '4' }, featuresOff, real: ['InboxChannelOffNotice'],
      hooks: { useInboxChannelRef: () => ({ ...answer(undefined), error: Vue.ref(Object.assign(new Error('refused'), { status })) }) },
    }, true)
    return {
      failed: screen.child('SharedRecordPage').map(found => Boolean(found.attrs.error)),
      title: screen.child('SharedRecordPage')[0]!.attrs.title,
      list: screen.child('InboxFlowList').length,
      notice: screen.control('inbox-channel-off').length,
    }
  }

  it('shows the list and the notice while WhatsApp is off', async () => {
    expect(await page(403, ['inbox.whatsapp'])).toEqual({ failed: [false], title: 'inbox.flows.title', list: 1, notice: 1 })
  })

  it('keeps the page error for another failure', async () => {
    expect(await page(404, ['inbox.whatsapp'])).toMatchObject({ failed: [true] })
    expect(await page(403, [])).toMatchObject({ failed: [true], list: 0 })
  })
})

it.each([
  [[], 1], [['inbox.tiktok'], 1], [['inbox.whatsapp', 'inbox.tiktok'], 0],
])('the empty inbox with %j retained off offers to connect a channel while a kind is writable', async (retained, offered) => {
  const screen = await renderGated({
    file: 'components/inbox/InboxWorkspace.vue', retained, data: { useInboxConversations: { items: [], total: 0 } },
    hooks: {
      useKpiVisibility: () => ({ shown: Vue.ref(false) }), useInboxConversationKpis: () => ({ tiles: Vue.ref([]), loading: Vue.ref(false) }),
    },
  }, true)
  expect(screen.control('inbox-connect-channel')).toHaveLength(offered)
})
