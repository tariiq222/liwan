import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxRule } from '@liwan/contracts'
import { emptyRuleDraft, ruleToDraft } from '../../../composables/inbox/inboxAutomation'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { useInboxDepartments } from '../../../composables/inbox/useInboxSettings'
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

// Team and distribution (`inbox.team`) off: the server refuses the department and agent routes and takes no new
// department or team setting, so no screen draws or sends them. Each check pairs with the team-on render.
const lock = () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) })
const channel = {
  id: 4, name: 'Support', kind: 'whatsapp', state: 'connected', connection: { id: 2, provider: 'meta', state: 'connected', app_id: '1', label: 'x' },
  meta_connection: null, meta_phone_number_id: null, phone_number_id: '1', department: { id: 3, name: 'Sales' }, last_event_at: null,
  last_error: null, needs_reconnect: false, tiktok_welcome_audit: null,
}
const conversation = {
  id: 5, can_reply: true, can_assign: true, unread: false, state: 'open', priority: 'normal', csat: null, referral_source: null, assignee: null,
  department: { id: 3, name: 'Sales' }, tags: [], contact: { id: 9, name: 'Sara', phone: null, email: null, erased: false },
  channel: { id: 1, name: 'Support', kind: 'whatsapp' },
}
const empty = { items: [], total: 0 }
const listed = (...items: unknown[]) => ({ items, total: items.length })
const channelPage = 'pages/settings/apps/inbox/channels/[id]/index.vue'

const policy: GatedCase = {
  file: 'components/inbox/InboxPolicyCard.vue', props: { canEdit: true, settings: {
    visibility_policy: 'department', auto_close_hours: 72, retention_months: 24, assignment_policy: 'manual', first_response_alert_minutes: 0,
    report_retention_months: 36, agent_shifts_enabled: false, unavailable_release: 'keep',
  } },
  hooks: { useSettingsForm, useApprovalSettingsLock: lock },
}
const panel = (department: typeof conversation.department | null): GatedCase => ({
  file: 'components/inbox/InboxContactPanel.vue', props: { conversation: { ...conversation, department } },
  hooks: {
    useInboxConversationSave: () => ({ save: () => {}, patching: Vue.ref(false) }),
    useCustomerConflict: () => ({ candidates: Vue.ref(null), offer: () => false, choose: () => {}, clear: () => {} }),
  },
})
const newChannel: GatedCase = {
  file: 'components/inbox/InboxChannelForm.vue', props: { backTo: '/back', kinds: ['whatsapp'] }, data: { useInboxChannelAccounts: empty },
}
const ruleLists = { useInboxDepartments: empty, useInboxTags: empty, useInboxAgents: empty }
const storedRule = (department: typeof conversation.department | null) => ({
  id: 2, company_id: 1, name: 'rule', active: true, sequence: 1, channel: null, flow: null, match_kind: 'any', keywords: [], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true, department, assignee: null, tags: [], priority: null,
})
const ruleActions = (rule?: ReturnType<typeof storedRule>): GatedCase => ({
  file: 'components/inbox/board/InboxBoardRuleThen.vue', data: ruleLists,
  props: { rule, modelValue: rule ? ruleToDraft(rule as InboxRule) : emptyRuleDraft(), kind: 'whatsapp', disabled: false, errors: {} },
})
const channelSettings = (department: typeof channel.department | null): GatedCase => ({
  file: channelPage, params: { id: '4' }, data: { useInboxChannel: { ...channel, department }, useInboxDepartments: empty, useInboxChannelAccounts: empty },
  hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: lock },
})

// What a team field shows while the module is not writable: nothing, or the stored value read only.
type Shown = 'hidden' | 'locked'
const stored = conversation.department
const checks: Array<[string, GatedCase, string[], Shown, Shown]> = [
  // name, screen, fields, never held, retained off
  ['the policy card', policy, ['inbox-assignment', 'inbox-agent-shifts-enabled', 'inbox-unavailable-release'], 'hidden', 'locked'],
  ['the department of a conversation', panel(stored), ['inbox-contact-department'], 'locked', 'locked'],
  ['a conversation with no department', panel(null), ['inbox-contact-department'], 'hidden', 'locked'],
  ['a new channel', newChannel, ['inbox-channel-department'], 'hidden', 'hidden'],
  ['a channel with a department', channelSettings(stored), ['inbox-channel-edit-department'], 'locked', 'locked'],
  ['a channel with no department', channelSettings(null), ['inbox-channel-edit-department'], 'hidden', 'locked'],
  ['a new rule', ruleActions(), ['inbox-rule-department'], 'hidden', 'hidden'],
  ['a rule with a department', ruleActions(storedRule(stored)), ['inbox-rule-department'], 'locked', 'locked'],
  ['a rule with no department', ruleActions(storedRule(null)), ['inbox-rule-department'], 'hidden', 'locked'],
]

describe('team fields while the team module is off', () => {
  it.each(checks)('%s', async (_name, check, keys, neverHeld, retainedOff) => {
    const on = await renderGated(check, true)
    const off = await renderGated({ ...check, featuresOff: ['inbox.team'] }, true)
    const kept = await renderGated({ ...check, retained: ['inbox.team'] }, true)
    const state = (screen: typeof on, key: string) => screen.control(key).map(found => (found.attrs.disabled ? 'locked' : 'open'))
    for (const key of keys) {
      expect(state(on, key), `on: ${key}`).toEqual(['open'])
      expect(state(off, key), `off: ${key}`).toEqual(neverHeld === 'hidden' ? [] : [neverHeld])
      expect(state(kept, key), `retained off: ${key}`).toEqual(retainedOff === 'hidden' ? [] : [retainedOff])
    }
  })

  it.each([
    ['a conversation', panel(stored), 'inbox-contact-department'],
    ['a channel', channelSettings(stored), 'inbox-channel-edit-department'],
    ['a rule', ruleActions(storedRule(stored)), 'inbox-rule-department'],
  ])('names the stored department of %s although the list is not asked for', async (_name, check, key) => {
    const screen = await renderGated({ ...check, featuresOff: ['inbox.team'] }, true)
    expect(screen.control(key)[0]!.attrs.items).toContainEqual({ value: '3', label: 'Sales' })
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

  it('keeps a retained-off department list readable and offers no change to it', async () => {
    const section: GatedCase = {
      file: 'components/inbox/InboxDepartmentsSection.vue',
      data: { useInboxDepartments: listed({ id: 3, name: 'Sales', members: [], assignment_policy: null }) },
    }
    const on = await renderGated(section, true)
    expect([on.control('inbox-department-add').length, on.child('SharedRowActions').length]).toEqual([1, 1])
    const kept = await renderGated({ ...section, retained: ['inbox.team'] }, true)
    expect([kept.control('inbox-department-add').length, kept.child('SharedRowActions').length]).toEqual([0, 0])
    expect(kept.html).toContain('Sales')
  })

  it('keeps the agents of a retained-off team listed with their switch disabled and no shift editor', async () => {
    const section: GatedCase = {
      file: 'components/inbox/InboxAgentsSection.vue',
      data: { useInboxAgents: listed({ id: 1, name: 'Sara', available: true, in_shift: true }), useInboxSettings: { agent_shifts_enabled: true } },
      hooks: { refDebounced: (source: unknown) => source },
    }
    const switched = (screen: Awaited<ReturnType<typeof renderGated>>) => screen.control('inbox.settings.agents.available').map(found => found.attrs.disabled === true)
    const on = await renderGated(section, true)
    expect([switched(on), on.control('inbox-agent-shift-1').length]).toEqual([[false], 1])
    const kept = await renderGated({ ...section, retained: ['inbox.team'] }, true)
    expect([switched(kept), kept.control('inbox-agent-shift-1').length]).toEqual([[true], 0])
  })

  it('asks for no department list', () => {
    vi.stubGlobal('useApi', () => ({ $api: vi.fn() }))
    vi.stubGlobal('computed', Vue.computed)
    vi.stubGlobal('toValue', Vue.toValue)
    for (const [featuresOff, asked] of [[[], true], [['inbox.team'], false]] as const) {
      vi.stubGlobal('useMe', () => ({ me: Vue.ref(identity(true, undefined, featuresOff)) }))
      queries.length = 0
      useInboxDepartments()
      expect(queries.map(query => query.enabled.value)).toEqual([asked])
    }
  })

  it.each([[true, { name: 'New name', department_id: 3 }], [false, { name: 'New name' }]])(
    'saves a channel with the module %s', (teamOn, body) => {
      const idle = () => ({ mutate: vi.fn(), isPending: Vue.ref(false) })
      const { state, stop } = mountScript(new URL(`../../../${channelPage}`, import.meta.url), {
        InboxChannelFailedDeliveries: null, InboxTwilioWebhook: null, InboxMetaLinkFields: null, InboxChannelTabs: null,
        statusTag: () => ({}), channelKindLabelKey: () => '', CHANNEL_STATE_TONE: {}, SHORTCUT_AUDIT_TONE: {},
        channelCanManageMeta: () => false, connectionOptionLabel: () => '', connectionPagePath: () => '', selectableAccounts: () => [],
        inboxTikTokErrorKey: () => null,
        InboxChannelPatchSchema: { safeParse: (data: unknown) => ({ success: true, data }) },
        useRoute: () => ({ params: { id: '4' } }), useInboxProviderError: () => ({ providerText: String }),
        useInboxChannel: () => ({ data: Vue.ref(channel), error: Vue.ref(null), isPending: Vue.ref(false) }),
        useApprovalSettingsLock: lock, useInboxDepartments: () => ({ data: Vue.ref(empty) }),
        usePatchInboxChannel: idle, useTestInboxChannel: idle, useSyncInboxTemplates: idle, useDeleteInboxChannel: idle,
        useInboxChannelAccounts: () => ({ data: Vue.ref(empty) }), useInboxTeamWritable: () => Vue.ref(teamOn), useInboxTeamEnabled: () => Vue.ref(teamOn),
        useInboxChannelKindWritable: () => Vue.ref(true),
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
  const overviewPage = async (featuresOff: string[]) => {
    const asked: Array<{ department_id?: number }> = []
    const screen = await renderGated({
      file: 'pages/inbox/reports/index.vue', featuresOff,
      data: { useInboxReportBreakdown: empty },
      hooks: {
        useRoute: () => ({ query: { department_id: '3' }, path: '/inbox/reports' }),
        useInboxReportOverview: (query: () => { department_id?: number }) => {
          asked.push(query())
          return answer({ totals, previous: totals, series: [], timezone: 'Asia/Riyadh', granularity: 'day' })
        },
        useInboxReportOptions: () => answer([]), useKpiVisibility: () => ({ shown: Vue.ref(true) }),
      },
    }, true)
    const tiles = screen.child('SharedKpiStrip')[0]!.attrs.tiles as Array<{ id: string; to?: string }>
    return {
      departmentId: asked[0]!.department_id,
      filter: screen.child('InboxReportFilters')[0]!.attrs.departments,
      charted: screen.child('InboxReportCharts')[0]!.attrs.departments,
      templatesLink: tiles.find(tile => tile.id === 'template-failures')!.to,
    }
  }

  it('narrows, filters and charts by department only with the team module', async () => {
    expect(await overviewPage([])).toMatchObject({ departmentId: 3, filter: [], charted: [] })
    expect(await overviewPage(['inbox.team'])).toMatchObject({ departmentId: undefined, filter: undefined, charted: undefined })
  })

  it('links template failures to the template report only with WhatsApp', async () => {
    expect((await overviewPage([])).templatesLink).toBe('/inbox/reports/templates')
    expect((await overviewPage(['inbox.whatsapp'])).templatesLink).toBeUndefined()
  })

  it('draws the department chart only when given departments', async () => {
    const charted = async (props: Record<string, unknown>) => (await renderGated(
      { file: 'components/inbox/reports/InboxReportCharts.vue', props: { overview: { totals, series: [], granularity: 'day' }, ...props } }, true,
    )).child('InboxChartPanel').map(panel => panel.attrs.testId)
    expect(await charted({ departments: [] })).toContain('inbox-chart-resolved-by')
    expect(await charted({})).not.toContain('inbox-chart-resolved-by')
  })

  it('offers the costs and templates tabs only with WhatsApp', async () => {
    const tabs = async (featuresOff: string[]) => ((await renderGated({ file: 'components/inbox/reports/InboxReportTabs.vue', featuresOff }, true))
      .child('SharedRouteTabs')[0]!.attrs.items as unknown[]).length
    expect([await tabs([]), await tabs(['inbox.whatsapp'])]).toEqual([3, 1])
  })
})
