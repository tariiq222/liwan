import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { CAPABILITIES, answer, renderGated, type GatedCase } from '../../../utils/__tests__/renderGated'

// The board finds its steps and panels by file, which plain vitest cannot load; each panel has a row of its own.
vi.mock('../board/boardParts', () => ({ boardContent: () => undefined, boardPanel: () => undefined }))

// Every change the inbox offers, as a writer and as a reader of the same tenant: a writer keeps each control, so a gate
// that closes too much fails here, and a reader loses it, so the check can tell the two apart.
interface Check extends GatedCase {
  /** Controls a writer is drawn, enabled, and a reader is not (test id, label or accessible name). */
  offered?: string[]
  /** Save and reset buttons of an unchanged form: drawn to a writer only, and disabled until something changes. */
  saves?: string[]
  /** Controls both are drawn: enabled for a writer, disabled for a reader. */
  switched?: string[]
  /** Child components only a writer is drawn. */
  children?: string[]
  /** Child components both are drawn: writable for a writer, `readonly` for a reader. */
  forms?: string[]
  /** A prop of a child that is truthy for a writer only. */
  passed?: [child: string, prop: string][]
}

const at = '2026-12-01T08:00:00Z'
const health = { quality_rating: 'green', messaging_limit: 'tier_1k', checked_at: null, template_insights_enabled: false }
const channel = (kind: 'whatsapp' | 'tiktok') => ({
  id: 4, name: 'Support', kind, state: 'connected', connection: { id: 2, provider: kind === 'tiktok' ? 'tiktok' : 'meta', state: 'connected', app_id: '1', label: 'x' },
  meta_connection: null, meta_phone_number_id: null, phone_number_id: '1', team: null, health, last_event_at: null,
  last_error: null, needs_reconnect: false, tiktok_welcome_audit: null, tiktok_questions_enabled: true, tiktok_prompts_enabled: true, twilio_webhook_url: null,
})
const automation = {
  welcome: { enabled: false, idle_days: 0, content: null }, away: { enabled: false, repeat_hours: 4, content: null },
  csat: { enabled: false, question: 'q', good: 'g', neutral: 'n', bad: 'b' },
}
const hours = { timezone: 'Asia/Riyadh', days: [], holidays: [] }
const campaign = {
  id: 3, name: 'Offer', state: 'draft', channel: { id: 4, name: 'Support' }, template: { id: 1, name: 't', category: 'marketing', language: 'ar' },
  audience: { id: 1, name: 'All' }, can_edit: true, can_delete: true,
}
const audience = { id: 3, name: 'All', tags: [], tag_match: 'any', exclude_tags: [], active_within_days: 0, contact_count: 1, reachable_count: 1 }
const catalog = { id: 2, name: 'Shop', state: 'connected', channels: [], last_error: null }
const item = {
  id: 7, catalog_id: 2, name: 'Item', product_retailer_id: 'sku', availability: 'in_stock', listed: true, link_override: null, image: null,
  price: 10, currency: 'SAR', sync_state: 'synced', review_status: 'approved', sync_error: null, review_reason: null, last_synced_at: null,
}
const rule = (id: number) => ({
  id, company_id: 1, name: `rule ${id}`, active: true, sequence: id, channel: null, flow: null, match_kind: 'any', keywords: [], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true, team: null, assignee: null, tags: [], priority: null,
})
const flow = {
  id: 5, channel: { id: 4, name: 'Support' }, name: 'Form', category: 'lead_generation', language: 'ar', status: 'draft', supported: true, editable: true,
  completion_message: null, validation_errors: [], version_warning: null,
  screens: [{ id: 1, key: 'SCREEN_A', title: 'Details', footer_label: 'Send', fields: [{ id: 1, kind: 'text_input', key: 'name', label: 'Name', required: true, sensitive: false, input_type: 'text', helper_text: null, min_chars: null, max_chars: null }] }],
}
const template = {
  id: 3, name: 'reminder', language: 'ar', category: 'utility', status: 'rejected', status_reason: null, quality: 'unknown', header: null, body: 'Hi',
  body_examples: [], footer: null, buttons: [], add_security_recommendation: false, code_expiration_minutes: null, param_count: 0, editable: true,
  otp_button_text: null, supported: true,
}
const conversation = {
  id: 5, can_reply: true, can_assign: true, unread: false, state: 'open', priority: 'normal', csat: null, referral_source: null,
  contact: { id: 9, name: 'Sara', phone: null, erased: false }, channel: { id: 1, name: 'Support', kind: 'whatsapp' },
}
const boardChannel = { id: 4, name: 'Support', kind: 'whatsapp', team: null }
const policies = {
  visibility_policy: 'team', auto_close_hours: 72, retention_months: 24, assignment_policy: 'manual', first_response_alert_minutes: 0,
  report_retention_months: 36, agent_shifts_enabled: true, unavailable_release: 'keep',
}
const empty = { items: [], total: 0 }
const listed = (...items: unknown[]) => ({ items, total: items.length })
const automated = listed({ id: 4, name: 'Support', kind: 'whatsapp', state: 'connected' })
const oneChannel = { useInboxChannel: channel('whatsapp') }
const catalogList = { file: 'components/inbox/InboxCatalogsSection.vue', data: { useInboxCatalogs: empty } }
const sending = {
  marketing_api: 'cloud_api', marketing_onboarding: 'onboarded', messaging_limit: 'tier_1k', quality_rating: 'green', used_24h: 0,
  remaining_24h: null, checked_at: null,
}

const components: Check[] = [
  { file: 'components/inbox/InboxCatalogItemForm.vue', readerProps: { readonly: true }, props: { catalogId: 2, backTo: '/inbox/catalog/2' }, offered: ['inbox-item-submit'] },
  { ...catalogList, offered: ['inbox-catalog-connect-cta'] },
  { file: 'components/inbox/InboxChannelPicker.vue', props: { section: 'templates' }, data: { useInboxChannels: empty }, offered: ['inbox-channel-picker-connect'] },
  { file: 'components/inbox/InboxChannelsSection.vue', data: { useInboxChannels: empty }, offered: ['inbox-channel-connect'] },
  { file: 'components/inbox/InboxChannelFailedDeliveries.vue', readerProps: { readonly: true }, props: { channelId: 4 }, data: { useInboxChannelEvents: listed({ id: 1, state: 'failed', attempts: 1, created_at: at, error: null }) }, offered: ['inbox-health-delivery-retry-1'] },
  { file: 'components/inbox/InboxTikTokImport.vue', readerProps: { readonly: true }, props: { channelId: 4 }, data: { useInboxTikTokSync: { job: null } }, offered: ['inbox-tiktok-import-start'] },
  {
    file: 'components/inbox/board/InboxBoardTiktokShortcuts.vue', readerProps: { readonly: true }, props: { channelId: 4, questionsEnabled: true, promptsEnabled: true },
    data: { useInboxTikTokShortcuts: listed({ id: 1, kind: 'question', sequence: 1, question: 'q', answer: 'a', audit: 'approved', sync_error: null }) },
    offered: ['inbox-tiktok-question-add', 'inbox-tiktok-prompt-add', 'inbox-tiktok-edit-1', 'inbox-tiktok-delete-1'],
    switched: ['inbox-tiktok-question-enabled'],
  },
  { file: 'components/inbox/InboxBusinessProfileForm.vue', readerProps: { readonly: true }, props: { channelId: 4, channelName: 'Support', appId: '1', profile: { about: '', address: '', description: '', email: '', websites: [], vertical: null, picture_url: null } }, offered: ['inbox-profile-picture'], saves: ['inbox-profile-save', 'inbox-profile-reset'], switched: ['inbox-profile-about'] },
  { file: 'components/inbox/board/panels/Hours.vue', readerProps: { readonly: true }, props: { readonly: false }, real: ['InboxBoardPanelFrame'], data: { useInboxWorkingHours: hours }, saves: ['inbox-board-panel-save'] },
  {
    file: 'components/inbox/board/panels/AutoMessage.vue', readerProps: { readonly: true }, props: { stop: 'welcome', channelId: 4, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxAutomationChannels: automated, useInboxChannelAutomation: automation }, saves: ['inbox-board-panel-save'], switched: ['inbox-welcome-enabled'],
  },
  {
    file: 'components/inbox/board/panels/Survey.vue', readerProps: { readonly: true }, props: { channelId: 4, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxAutomationChannels: automated, useInboxChannelAutomation: automation }, saves: ['inbox-board-panel-save'], switched: ['inbox-csat-enabled'],
  },
  {
    file: 'components/inbox/board/panels/Alert.vue', readerProps: { readonly: true }, props: { readonly: false }, real: ['InboxBoardNumberSetting', 'InboxBoardPanelFrame'],
    data: { useInboxSettings: policies }, saves: ['inbox-board-panel-save'], switched: ['inbox-alert-minutes'],
  },
  {
    file: 'components/inbox/board/panels/Autoclose.vue', readerProps: { readonly: true }, props: { readonly: false }, real: ['InboxBoardNumberSetting', 'InboxBoardPanelFrame'],
    data: { useInboxSettings: policies }, saves: ['inbox-board-panel-save'], switched: ['inbox-autoclose-hours'],
  },
  {
    file: 'components/inbox/board/panels/Opportunity.vue', readerProps: { readonly: true }, props: { channelId: 4, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useChannelOpportunityMode: { channel_id: 4, opportunity_mode: 'manual' } }, saves: ['inbox-board-panel-save'], switched: ['inbox-opportunity-mode'],
  },
  {
    file: 'components/inbox/board/panels/Tiktok.vue', readerProps: { readonly: true }, props: { channelId: 4, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxChannelAutomation: automation, useInboxChannel: channel('tiktok') }, saves: ['inbox-board-panel-save'], switched: ['inbox-welcome-enabled'],
    forms: ['InboxBoardTiktokShortcuts'],
  },
  {
    file: 'components/inbox/board/panels/Rule.vue', readerProps: { readonly: true }, props: { stop: 'rule-1.when', channelId: null, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxRules: listed(rule(1), rule(2)), useInboxAutomationChannels: empty },
    saves: ['inbox-board-panel-save'], switched: ['inbox-rule-name', 'inbox-rule-active'],
  },
  {
    file: 'components/inbox/board/panels/Start.vue', readerProps: { readonly: true }, props: { channel: boardChannel, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxTeams: empty }, saves: ['inbox-board-panel-save'], switched: ['inbox-start-team'],
  },
  {
    file: 'components/inbox/board/panels/General.vue', readerProps: { readonly: true }, props: { channel: boardChannel, readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxTeams: empty }, offered: ['inbox-board-team-add'],
  },
  {
    file: 'components/inbox/board/panels/Team.vue', readerProps: { readonly: true }, props: { stop: 'team-3', readonly: false },
    real: ['InboxBoardPanelFrame', 'InboxBoardTeamMembers', 'InboxBoardTeamHours', 'InboxBoardMemberHours'],
    data: {
      useInboxTeams: listed({ id: 3, name: 'Sales', members: [], assignment_policy: null }), useInboxTeamWorkingHours: { working_hours: null },
      useInboxWorkingHours: hours, useInboxSettings: policies,
    },
    saves: ['inbox-board-panel-save'], offered: ['inbox-board-team-delete'],
    switched: ['inbox-team-name', 'inbox-team-members', 'inbox-team-policy', 'inbox-team-hours-own', 'inbox-team-member-hours'],
  },
  {
    file: 'components/inbox/board/panels/Distribution.vue', readerProps: { readonly: true }, props: { readonly: false }, real: ['InboxBoardPanelFrame'],
    data: { useInboxSettings: policies }, saves: ['inbox-board-panel-save'], switched: ['inbox-assignment', 'inbox-unavailable-release'],
  },
  {
    file: 'components/inbox/board/InboxBoard.vue', data: { useInboxRules: listed(rule(1)), useInboxTeams: empty },
    hooks: {
      useInboxBoardChannels: () => ({ data: Vue.ref([channel('whatsapp')]), error: Vue.ref(null) }),
      useInboxBoardLayout: () => ({ positions: Vue.ref({}), ready: Vue.ref(true), error: Vue.ref(null) }),
    },
    forms: ['SharedFlowBoard'], children: ['InboxBoardTester'],
  },
  { file: 'components/inbox/InboxPresets.vue', offered: ['inbox.settings.presets.apply'] },
  { file: 'components/inbox/InboxFlowBuilder.vue', readerProps: { readonly: true }, props: { flow, backTo: '/back' }, saves: ['inbox-flow-save'], switched: ['inbox-flow-add-screen'] },
  { file: 'components/inbox/InboxTemplateForm.vue', readerProps: { readonly: true }, props: { channelId: 4, template, backTo: '/back' }, saves: ['inbox-template-submit'] },
  { file: 'components/inbox/campaigns/InboxAudienceForm.vue', readerProps: { readonly: true }, props: { backTo: '/inbox/campaigns/audiences' }, data: { useInboxTags: empty }, offered: ['inbox-audience-submit'], switched: ['inbox-audience-name'] },
  { file: 'components/inbox/campaigns/InboxAudienceList.vue', data: { useInboxAudienceList: empty }, children: ['InboxContactImport'] },
  { file: 'components/inbox/campaigns/InboxCampaignList.vue', data: { useInboxCampaignList: empty, useInboxCampaignChannels: empty }, offered: ['inbox.campaigns.new'] },
  { file: 'components/inbox/campaigns/InboxChannelSending.vue', readerProps: { readonly: true }, props: { channelId: 4, canEdit: true }, data: { useInboxChannelSending: sending }, offered: ['inbox-sending-refresh', 'inbox-sending-mm'] },
]

const pages: Check[] = [
  { file: 'pages/inbox/campaigns/index.vue', passed: [['SharedListPage', 'createTo']] },
  { file: 'pages/inbox/campaigns/audiences/index.vue', passed: [['SharedListPage', 'createTo']] },
  { file: 'pages/inbox/campaigns/audiences/[audienceId].vue', params: { audienceId: '3' }, data: { useInboxAudience: audience }, offered: ['inbox-audience-delete'], forms: ['InboxAudienceForm'] },
  { file: 'pages/inbox/campaigns/[campaignId].vue', params: { campaignId: '3' }, data: { useInboxCampaign: campaign }, children: ['InboxCampaignActions', 'InboxCampaignTestSend', 'InboxCampaignForm'], forms: ['InboxChannelSending'] },
  { file: 'pages/inbox/catalog/[catalogId]/index.vue', params: { catalogId: '2' }, data: { useInboxCatalog: catalog }, offered: ['inbox-catalog-page-sync', 'inbox-catalog-delete'], passed: [['InboxCatalogSettingsForm', 'manage'], ['InboxCatalogItemsSection', 'manage']] },
  { file: 'pages/inbox/catalog/[catalogId]/items/[itemId].vue', params: { catalogId: '2', itemId: '7' }, data: { useInboxCatalogItem: item }, offered: ['inbox-catalog-item-delete'], forms: ['InboxCatalogItemForm'] },
  { file: 'pages/inbox/flows/channels/[id]/index.vue', params: { id: '4' }, data: { useInboxChannelRef: { name: 'Support', provider: 'meta', has_meta: true } }, offered: ['inbox-flows-sync'] },
  { file: 'pages/inbox/templates/channels/[id]/index.vue', params: { id: '4' }, data: { useInboxChannelRef: { name: 'Support' } }, offered: ['inbox-templates-sync'] },
  { file: 'pages/inbox/reports/templates/index.vue', data: { useInboxReportChannels: [{ id: 4, name: 'Support' }], useInboxTemplateAnalytics: empty, useInboxChannel: channel('whatsapp') }, passed: [['UAlert', 'actions']] },
  { file: 'pages/settings/apps/inbox/channels/[id]/import.vue', params: { id: '4' }, data: { useInboxChannel: channel('tiktok') }, forms: ['InboxTikTokImport'] },
  { file: 'pages/settings/apps/inbox/channels/[id]/profile.vue', params: { id: '4' }, data: { ...oneChannel, useInboxBusinessProfile: {} }, forms: ['InboxBusinessProfileForm'] },
  {
    file: 'pages/settings/apps/inbox/channels/[id]/health.vue', params: { id: '4' }, data: { ...oneChannel, useInboxChannelSending: sending },
    hooks: { useInboxProviderError: () => ({ providerText: String }) }, real: ['InboxChannelSending'],
    offered: ['inbox-health-refresh', 'inbox-sending-refresh', 'inbox-sending-mm'], children: ['InboxChannelActions'], forms: ['InboxChannelFailedDeliveries'],
  },
  {
    file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' }, data: { ...oneChannel, useInboxTeams: empty, useInboxChannelAccounts: empty },
    hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
    saves: ['app.save'], offered: ['inbox-channel-toggle', 'inbox-channel-delete', 'inbox-channel-test', 'inbox-channel-sync'],
    passed: [['InboxChannelCommerceSection', 'manage']],
  },
]

describe.each([['inbox components', components], ['inbox pages', pages]])('%s', (_group, checks) => {
  it.each(checks.map(check => [check.file, check] as const))('%s offers every change to a writer and none to a reader', async (_file, check) => {
    const writer = await renderGated(check, true)
    const reader = await renderGated(check, false)
    for (const key of [...check.offered ?? [], ...check.saves ?? []]) {
      expect(writer.control(key).length, `writer: ${key}`).toBeGreaterThan(0)
      expect(reader.control(key), `reader: ${key}`).toEqual([])
    }
    for (const key of check.offered ?? []) {
      expect(writer.control(key).map(found => found.attrs.disabled === true), `writer: ${key}`).not.toContain(true)
    }
    for (const key of check.switched ?? []) {
      expect(writer.control(key).length, `writer: ${key}`).toBeGreaterThan(0)
      expect(writer.control(key).map(found => found.attrs.disabled === true), `writer: ${key}`).not.toContain(true)
      expect(reader.control(key).length, `reader: ${key}`).toBeGreaterThan(0)
      expect([...new Set(reader.control(key).map(found => found.attrs.disabled))], `reader: ${key}`).toEqual([true])
    }
    for (const name of check.children ?? []) {
      expect(writer.child(name).length, `writer: ${name}`).toBeGreaterThan(0)
      expect(reader.child(name), `reader: ${name}`).toEqual([])
    }
    for (const name of check.forms ?? []) {
      expect(writer.child(name).map(found => Boolean(found.attrs.readonly)), `writer: ${name}`).toEqual([false])
      expect(reader.child(name).map(found => Boolean(found.attrs.readonly)), `reader: ${name}`).toEqual([true])
    }
    for (const [name, prop] of check.passed ?? []) {
      expect(writer.child(name).map(found => Boolean(found.attrs[prop])), `writer: ${name}.${prop}`).toEqual([true])
      expect(reader.child(name).map(found => Boolean(found.attrs[prop])), `reader: ${name}.${prop}`).toEqual([false])
    }
  })
})

describe('the inbox workspace', () => {
  const workspace: GatedCase = {
    file: 'components/inbox/InboxWorkspace.vue', props: { conversationId: 5, infoOpen: true },
    data: { useInboxConversation: conversation, useInboxConversations: listed(conversation), useInboxChannelCommerce: {} },
    hooks: {
      useInboxConversationKpis: () => ({ tiles: Vue.ref([]), loading: Vue.ref(false) }), useKpiVisibility: () => ({ shown: Vue.ref(false) }),
      useInboxConversations: () => answer(listed(conversation)),
    },
  }
  const assignable = (screen: Awaited<ReturnType<typeof renderGated>>, child: string) =>
    screen.child(child).map(found => (found.attrs.conversation as { can_assign: boolean }).can_assign)

  it('draws a writer the composer, the availability switch and an assignable conversation, and a reader none of them', async () => {
    const writer = await renderGated(workspace, true)
    expect(writer.child('InboxComposer')).toHaveLength(1)
    expect(writer.child('InboxAvailabilitySwitch')).toHaveLength(1)
    expect([...assignable(writer, 'InboxContactPanel'), ...assignable(writer, 'InboxConversationActions')]).toEqual([true, true])

    const reader = await renderGated(workspace, false)
    expect(reader.child('InboxComposer')).toEqual([])
    expect(reader.child('InboxAvailabilitySwitch')).toEqual([])
    expect([...assignable(reader, 'InboxContactPanel'), ...assignable(reader, 'InboxConversationActions')]).toEqual([false, false])
  })

  it('offers products in the composer only while the catalog module is on, and keeps the orders readable', async () => {
    const products = async (retained: string[]) => {
      const screen = await renderGated({ ...workspace, retained, data: { ...workspace.data, useInboxChannelCommerce: { catalog: { id: 2, name: 'Shop' } } } }, true)
      expect(screen.control('inbox-orders-toggle')).toHaveLength(1)
      return screen.child('InboxComposer').map(found => found.attrs.commerceReady)
    }
    expect(await products([])).toEqual([true])
    expect(await products(['inbox.catalog'])).toEqual([false])
  })
})

describe('the canned replies page', () => {
  // The page itself opens for reading, so its gate is the capability.
  const page: GatedCase = { file: 'pages/inbox/canned-replies/index.vue' }

  it('draws the replies to a holder of the settings capability, writable or not', async () => {
    for (const writable of [true, false]) expect((await renderGated(page, writable)).child('InboxCannedRepliesSection')).toHaveLength(1)
  })

  it('refuses a writer without the capability', async () => {
    const screen = await renderGated({ ...page, capabilities: CAPABILITIES.filter(key => key !== 'inbox.settings.manage') }, true)
    expect(screen.child('InboxCannedRepliesSection')).toEqual([])
    expect(screen.child('SharedForbiddenState')).toHaveLength(1)
  })
})

it('offers no template action and no connection test on a WhatsApp channel while WhatsApp is off', async () => {
  const page = pages.find(check => check.file === 'pages/settings/apps/inbox/channels/[id]/index.vue')!
  const screen = await renderGated({ ...page, featuresOff: ['inbox.whatsapp'] }, true)
  expect(screen.control('inbox-channel-test')).toEqual([])
  expect(screen.control('inbox-channel-templates')).toEqual([])
  expect(screen.control('inbox-channel-sync')).toEqual([])
})

it.each([
  [[], 1, ['whatsapp', 'tiktok']],
  [['inbox.tiktok'], 1, ['whatsapp']],
  [['inbox.whatsapp'], 1, ['tiktok']],
  [['inbox.whatsapp', 'inbox.tiktok'], 0, []],
])('the new channel panel with %j off offers the kinds that are on', async (featuresOff, forms, kinds) => {
  const screen = await renderGated({ file: 'pages/settings/apps/inbox/channels/new.vue', featuresOff }, true)
  expect(screen.child('InboxChannelForm')).toHaveLength(forms)
  if (forms) expect(screen.child('InboxChannelForm')[0]!.attrs.kinds).toEqual(kinds)
  else expect(screen.child('SharedForbiddenState')).toHaveLength(1)
})

// A module switched off stays readable and stops being writable: the server refuses every change to it.
it.each([
  [['inbox.tiktok'], 1, ['whatsapp']],
  [['inbox.whatsapp'], 1, ['tiktok']],
  [['inbox.whatsapp', 'inbox.tiktok'], 0, []],
])('the new channel panel with %j retained off offers the kinds that are writable', async (retained, forms, kinds) => {
  const screen = await renderGated({ file: 'pages/settings/apps/inbox/channels/new.vue', retained }, true)
  expect(screen.child('InboxChannelForm')).toHaveLength(forms)
  if (forms) expect(screen.child('InboxChannelForm')[0]!.attrs.kinds).toEqual(kinds)
  else expect(screen.child('SharedForbiddenState')).toHaveLength(1)
})

it.each([
  ['import', 'inbox.tiktok'], ['health', 'inbox.whatsapp'],
])('the %s page of a kind retained off is read only', async (name, feature) => {
  const page = pages.find(check => check.file === `pages/settings/apps/inbox/channels/[id]/${name}.vue`)!
  const screen = await renderGated({ ...page, retained: [feature] }, true)
  for (const form of page.forms!) {
    expect(screen.child(form).map(found => Boolean(found.attrs.readonly)), form).toEqual([true])
  }
  for (const key of page.offered ?? []) expect(screen.control(key), key).toEqual([])
  for (const child of page.children ?? []) expect(screen.child(child), child).toEqual([])
})

it.each([
  [['inbox.whatsapp'], 1],
  [['inbox.tiktok'], 1],
  [['inbox.whatsapp', 'inbox.tiktok'], 0],
])('the channels card with %j retained off offers to connect while a kind is writable', async (retained, offered) => {
  const screen = await renderGated({ file: 'components/inbox/InboxChannelsSection.vue', data: { useInboxChannels: empty }, retained }, true)
  expect(screen.control('inbox-channel-connect')).toHaveLength(offered)
})

it('offers no sending refresh on a campaign while WhatsApp is retained off', async () => {
  const page = pages.find(check => check.file === 'pages/inbox/campaigns/[campaignId].vue')!
  const screen = await renderGated({ ...page, retained: ['inbox.whatsapp'] }, true)
  expect(screen.child('InboxChannelSending').map(found => Boolean(found.attrs.readonly))).toEqual([true])
})
