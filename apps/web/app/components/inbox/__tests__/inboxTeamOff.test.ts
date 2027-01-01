import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxRule } from '@liwan/contracts'
import { emptyRuleDraft, ruleToDraft } from '../../../composables/inbox/inboxAutomation'
import { useInboxTeamOpen } from '../../../composables/inbox/inboxFeatures'
import { useInboxTeams } from '../../../composables/inbox/useInboxSettings'
import { answer, identity, renderGated, type GatedCase } from '../../../utils/__tests__/renderGated'
import { mountScript } from './scriptHarness'

// The real `useSettingsForm` reads this Nuxt auto-import.
vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))

const queries = vi.hoisted(() => [] as Array<{ enabled: { value: boolean } }>)
vi.mock('@tanstack/vue-query', async importOriginal => ({
  ...await importOriginal<object>(),
  useQuery: (options: { enabled: { value: boolean } }) => { queries.push(options); return {} },
  useMutation: () => ({}), useQueryClient: () => ({}), useInfiniteQuery: () => ({}), keepPreviousData: undefined,
}))

// Team and distribution (`inbox.team`) off: the server refuses the team and agent routes and takes no new
// team or team setting, so no screen draws or sends them. Each check pairs with the team-on render.
const lock = () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) })
const channel = {
  id: 4, name: 'Support', kind: 'whatsapp', state: 'connected', connection: { id: 2, provider: 'meta', state: 'connected', app_id: '1', label: 'x' },
  meta_connection: null, meta_phone_number_id: null, phone_number_id: '1', team: { id: 3, name: 'Sales' }, last_event_at: null,
  last_error: null, needs_reconnect: false, tiktok_welcome_audit: null,
}
const conversation = {
  id: 5, can_reply: true, can_assign: true, unread: false, state: 'open', priority: 'normal', csat: null, referral_source: null, assignee: null,
  team: { id: 3, name: 'Sales' }, tags: [], contact: { id: 9, name: 'Sara', phone: null, email: null, erased: false },
  channel: { id: 1, name: 'Support', kind: 'whatsapp' },
}
const empty = { items: [], total: 0 }
const listed = (...items: unknown[]) => ({ items, total: items.length })
const channelPage = 'pages/settings/apps/inbox/channels/[id]/index.vue'

const panel = (team: typeof conversation.team | null): GatedCase => ({
  file: 'components/inbox/InboxContactPanel.vue', props: { conversation: { ...conversation, team } },
  hooks: {
    useInboxConversationSave: () => ({ save: () => {}, patching: Vue.ref(false) }),
    useCustomerConflict: () => ({ candidates: Vue.ref(null), offer: () => false, choose: () => {}, clear: () => {} }),
  },
})
const conversationList: GatedCase = {
  file: 'components/inbox/InboxConversationList.vue',
  props: { routeState: { assignee: 'all', state: '', priority: '', channel: '', channelId: null, teamId: null, csat: '', unreadOnly: false, q: '', sort: 'recent', offset: 0 } },
  data: { useInboxTeams: listed(conversation.team) },
  hooks: { useInboxConversations: () => ({ ...answer(empty), isPlaceholderData: Vue.ref(false) }) },
}
const newChannel: GatedCase = {
  file: 'components/inbox/InboxChannelForm.vue', props: { backTo: '/back', kinds: ['whatsapp'] }, data: { useInboxChannelAccounts: empty },
}
const ruleLists = { useInboxTeams: empty, useInboxTags: empty, useInboxAgents: empty }
const storedRule = (team: typeof conversation.team | null) => ({
  id: 2, company_id: 1, name: 'rule', active: true, sequence: 1, channel: null, flow: null, match_kind: 'any', keywords: [], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true, team, assignee: null, tags: [], priority: null,
})
const ruleActions = (rule?: ReturnType<typeof storedRule>): GatedCase => ({
  file: 'components/inbox/board/InboxBoardRuleThen.vue', data: ruleLists,
  props: { rule, modelValue: rule ? ruleToDraft(rule as InboxRule) : emptyRuleDraft(), kind: 'whatsapp', disabled: false, errors: {} },
})
const channelSettings = (team: typeof channel.team | null): GatedCase => ({
  file: channelPage, params: { id: '4' }, data: { useInboxChannel: { ...channel, team }, useInboxTeams: empty, useInboxChannelAccounts: empty },
  hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: lock },
})

const stored = conversation.team
const checks: Array<[string, GatedCase, string[]]> = [
  ['the team of a conversation', panel(stored), ['inbox-contact-team']],
  ['a conversation with no team', panel(null), ['inbox-contact-team']],
  ['a new channel', newChannel, ['inbox-channel-team']],
  ['a channel with a team', channelSettings(stored), ['inbox-channel-edit-team']],
  ['a channel with no team', channelSettings(null), ['inbox-channel-edit-team']],
  // A rule moves and assigns nobody while the module is off, so it shows neither.
  ['a new rule', ruleActions(), ['inbox-rule-team', 'inbox-rule-assignee']],
  ['a rule with a team', ruleActions(storedRule(stored)), ['inbox-rule-team', 'inbox-rule-assignee']],
  ['the conversation list', conversationList, ['inbox.list.team']],
]

describe('team fields while the team module is off', () => {
  it.each(checks)('%s', async (_name, check, keys) => {
    const on = await renderGated(check, true)
    const off = await renderGated({ ...check, featuresOff: ['inbox.team'] }, true)
    const kept = await renderGated({ ...check, retained: ['inbox.team'] }, true)
    for (const key of keys) {
      expect(on.control(key).map(found => Boolean(found.attrs.disabled)), `on: ${key}`).toEqual([false])
      expect(off.control(key), `never held: ${key}`).toEqual([])
      expect(kept.control(key), `off: ${key}`).toEqual([])
    }
  })

  it('shows a reader of the channel its team only while the module is on', async () => {
    const reader = { ...channelSettings(stored), capabilities: ['inbox.channels.manage'] }
    const shown = async (retained: string[]) => (await renderGated({ ...reader, retained }, false)).control('inbox.settings.channels.team').map(found => found.attrs.value)
    expect(await shown([])).toEqual(['Sales'])
    // The page of a tenant that can write, for someone who may only see the channel.
    const support = await renderGated({ ...reader, retained: ['inbox.team'], hooks: { ...reader.hooks, useAccess: () => ({ can: () => false, canView: () => true }) } }, true)
    expect(support.control('inbox.settings.channels.team')).toEqual([])
  })

  it.each([
    ['a conversation', panel(stored), 'inbox-contact-team'],
    ['a channel', channelSettings(stored), 'inbox-channel-edit-team'],
  ])('names the stored team of %s that the list does not hold', async (_name, check, key) => {
    expect((await renderGated(check, true)).control(key)[0]!.attrs.items).toContainEqual({ value: '3', label: 'Sales' })
  })

  const listedChannel = { ...channel, company_id: 1, connection: { ...channel.connection, label: 'x' } }
  const channelLists: Array<[string, GatedCase]> = [
    ['the channels card', { file: 'components/inbox/InboxChannelsSection.vue', data: { useInboxChannels: listed(listedChannel) } }],
    ['the channels card of an automation manager', {
      file: 'components/inbox/InboxChannelsSection.vue', capabilities: ['inbox.automation.manage'], data: { useInboxChannelWork: listed(listedChannel) },
    }],
    ['the channel picker', {
      file: 'components/inbox/InboxChannelPicker.vue', props: { section: 'templates' },
      data: { useInboxChannels: listed(listedChannel, { ...listedChannel, id: 5 }) },
    }],
  ]

  it.each(channelLists)('names the team of a channel in %s only while teams act', async (_name, check) => {
    const named = async (gated: GatedCase, writable = true) => (await renderGated(gated, writable)).html.includes('Sales')
    expect(await named(check)).toBe(true)
    expect(await named({ ...check, retained: ['inbox.team'] })).toBe(false)
    // A tenant that may write nothing is told what its policy says, as the server decides.
    expect(await named(check, false)).toBe(true)
    expect(await named({ ...check, retained: ['inbox.team'] }, false)).toBe(false)
  })

  it('narrows the inbox by no team of its address while the module is off', async () => {
    const workspace = async (retained: string[]) => {
      const asked: { teamId: number | null }[] = []
      const screen = await renderGated({
        file: 'components/inbox/InboxWorkspace.vue', retained,
        hooks: {
          useRoute: () => ({ query: { team_id: '3', state: 'open' }, path: '/inbox' }),
          useInboxConversationKpis: () => ({ tiles: Vue.ref([]), loading: Vue.ref(false) }), useKpiVisibility: () => ({ shown: Vue.ref(false) }),
          useInboxConversations: ((route: () => { teamId: number | null }) => { asked.push(route()); return answer(listed(conversation)) }) as never,
        },
      }, true)
      return [asked[0], screen.child('InboxConversationList')[0]!.attrs.routeState]
    }
    for (const route of await workspace([])) expect(route).toMatchObject({ teamId: 3, state: 'open' })
    for (const route of await workspace(['inbox.team'])) expect(route).toMatchObject({ teamId: null, state: 'open' })
  })

  it('draws the availability switch only with the module', async () => {
    const workspace: GatedCase = {
      file: 'components/inbox/InboxWorkspace.vue', props: { conversationId: 5 },
      data: { useInboxConversation: conversation, useInboxConversations: listed(conversation), useInboxChannelCommerce: {} },
      hooks: {
        useInboxConversationKpis: () => ({ tiles: Vue.ref([]), loading: Vue.ref(false) }), useKpiVisibility: () => ({ shown: Vue.ref(false) }),
        useInboxConversations: () => answer(listed(conversation)),
      },
    }
    expect((await renderGated(workspace, true)).child('InboxAvailabilitySwitch')).toHaveLength(1)
    expect((await renderGated({ ...workspace, featuresOff: ['inbox.team'] }, true)).child('InboxAvailabilitySwitch')).toEqual([])
    expect((await renderGated({ ...workspace, retained: ['inbox.team'] }, true)).child('InboxAvailabilitySwitch')).toEqual([])
  })

  it('keeps the agents of a retained-off team listed with their switch disabled', async () => {
    const section: GatedCase = {
      file: 'components/inbox/InboxAgentsSection.vue',
      data: { useInboxAgents: listed({ id: 1, name: 'Sara', available: true, in_shift: true }) },
      hooks: { refDebounced: (source: unknown) => source },
    }
    const switched = (screen: Awaited<ReturnType<typeof renderGated>>) => screen.control('inbox.settings.agents.available').map(found => found.attrs.disabled === true)
    expect(switched(await renderGated(section, true))).toEqual([false])
    expect(switched(await renderGated({ ...section, retained: ['inbox.team'] }, true))).toEqual([true])
  })

  it('says nothing of automatic distribution to the agents while the module is off', async () => {
    const hint = async (retained: string[]) => (await renderGated({
      file: 'components/inbox/InboxAgentsSection.vue', retained,
      data: { useInboxAgents: listed() }, hooks: { refDebounced: (source: unknown) => source },
    }, true)).child('SharedRecordSection')[0]!.attrs.description
    expect(await hint([])).toBe('inbox.settings.agents.hint')
    expect(await hint(['inbox.team'])).toBe('inbox.settings.agents.hintNoTeams')
  })

  it('asks for no team list', () => {
    vi.stubGlobal('useApi', () => ({ $api: vi.fn() }))
    vi.stubGlobal('computed', Vue.computed)
    vi.stubGlobal('toValue', Vue.toValue)
    for (const [featuresOff, retained, asked] of [[[], [], true], [['inbox.team'], [], false], [[], ['inbox.team'], false]] as const) {
      vi.stubGlobal('useMe', () => ({ me: Vue.ref(identity(true, undefined, featuresOff, retained)) }))
      queries.length = 0
      useInboxTeams()
      expect(queries.map(query => query.enabled.value)).toEqual([asked])
    }
  })

  it.each([[true, { name: 'New name', team_id: 3 }], [false, { name: 'New name' }]])(
    'saves a channel with the module %s', (teamOn, body) => {
      const idle = () => ({ mutate: vi.fn(), isPending: Vue.ref(false) })
      vi.stubGlobal('computed', Vue.computed)
      vi.stubGlobal('useMe', () => ({ me: Vue.ref(identity(true, undefined, [], teamOn ? [] : ['inbox.team'])) }))
      const { state, stop } = mountScript(new URL(`../../../${channelPage}`, import.meta.url), {
        InboxChannelFailedDeliveries: null, InboxTikTokTurnOff: null, InboxTwilioWebhook: null, InboxMetaLinkFields: null, InboxChannelTabs: null,
        statusTag: () => ({}), channelKindLabelKey: () => '', CHANNEL_STATE_TONE: {}, SHORTCUT_AUDIT_TONE: {},
        channelCanManageMeta: () => false, connectionOptionLabel: () => '', connectionPagePath: () => '', selectableAccounts: () => [],
        inboxTikTokErrorKey: () => null,
        InboxChannelPatchSchema: { safeParse: (data: unknown) => ({ success: true, data }) },
        useRoute: () => ({ params: { id: '4' } }), useInboxProviderError: () => ({ providerText: String }),
        useInboxChannel: () => ({ data: Vue.ref(channel), error: Vue.ref(null), isPending: Vue.ref(false) }),
        useApprovalSettingsLock: lock, useInboxTeams: () => ({ data: Vue.ref(empty) }),
        usePatchInboxChannel: idle, useTestInboxChannel: idle, useSyncInboxTemplates: idle, useDeleteInboxChannel: idle,
        useInboxChannelAccounts: () => ({ data: Vue.ref(empty) }), useInboxTeamOpen,
        useInboxChannelKindWritable: () => Vue.ref(true),
        useInboxBoardGate: () => ({ features: () => true }), openChannels: () => [],
        InboxChannelOffNotice: null, useInboxChannelKindOff: () => Vue.ref(false), useSsrQuerySeed: () => {},
        useInboxCatalogEnabled: () => Vue.ref(false), useInboxWhatsAppEnabled: () => Vue.ref(true), useInboxFlowsEnabled: () => Vue.ref(false),
      }, {})
      state.name = 'New name'
      expect(state.details.data).toEqual(body)
      stop()
    },
  )
})

const totals = {
  conversations_opened: 0, conversations_resolved: 0, first_response: { count: 0, average_seconds: null, buckets: {} },
  resolution: { average_seconds: null }, csat: { score: null }, automated_share: null, messages_in: 0, messages_out: 0, templates_failed: 0,
}

describe('reports while a module they draw from is off', () => {
  const overviewPage = async (featuresOff: string[], retained: string[] = []) => {
    const asked: Array<{ team_id?: number }> = []
    const screen = await renderGated({
      file: 'pages/inbox/reports/index.vue', featuresOff, retained,
      data: { useInboxReportBreakdown: empty },
      hooks: {
        useRoute: () => ({ query: { team_id: '3' }, path: '/inbox/reports' }),
        useInboxReportOverview: (query: () => { team_id?: number }) => {
          asked.push(query())
          return answer({ totals, previous: totals, series: [], timezone: 'Asia/Riyadh', granularity: 'day' })
        },
        useInboxReportOptions: () => answer([]), useKpiVisibility: () => ({ shown: Vue.ref(true) }),
      },
    }, true)
    const tiles = screen.child('SharedKpiStrip')[0]!.attrs.tiles as Array<{ id: string; to?: string }>
    return {
      teamId: asked[0]!.team_id,
      filter: screen.child('InboxReportFilters')[0]!.attrs.teams,
      charted: screen.child('InboxReportCharts')[0]!.attrs.teams,
      templatesLink: tiles.find(tile => tile.id === 'template-failures')!.to,
    }
  }

  it('narrows, filters and charts by team only with the team module', async () => {
    expect(await overviewPage([])).toMatchObject({ teamId: 3, filter: [], charted: [] })
    expect(await overviewPage(['inbox.team'])).toMatchObject({ teamId: undefined, filter: undefined, charted: undefined })
  })

  it('offers no team filter or chart while the team module is kept for reading', async () => {
    expect(await overviewPage([], ['inbox.team'])).toMatchObject({ teamId: undefined, filter: undefined, charted: undefined })
  })

  it('links template failures to the template report only with WhatsApp', async () => {
    expect((await overviewPage([])).templatesLink).toBe('/inbox/reports/templates')
    expect((await overviewPage(['inbox.whatsapp'])).templatesLink).toBeUndefined()
  })

  it('draws the team chart only when given teams', async () => {
    const charted = async (props: Record<string, unknown>) => (await renderGated(
      { file: 'components/inbox/reports/InboxReportCharts.vue', props: { overview: { totals, series: [], granularity: 'day' }, ...props } }, true,
    )).child('InboxChartPanel').map(panel => panel.attrs.testId)
    expect(await charted({ teams: [] })).toContain('inbox-chart-resolved-by')
    expect(await charted({})).not.toContain('inbox-chart-resolved-by')
  })

  it('offers the costs and templates tabs only with WhatsApp', async () => {
    const tabs = async (featuresOff: string[]) => ((await renderGated({ file: 'components/inbox/reports/InboxReportTabs.vue', featuresOff }, true))
      .child('SharedRouteTabs')[0]!.attrs.items as unknown[]).length
    expect([await tabs([]), await tabs(['inbox.whatsapp'])]).toEqual([3, 1])
  })
})
