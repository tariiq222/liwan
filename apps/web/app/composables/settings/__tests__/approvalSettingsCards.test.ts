import { resolve } from 'node:path'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as crmIntakeUtils from '../../../utils/crmIntake'
import { buildHelpdeskSettingsPatch } from '../../../utils/helpdeskSettingsPatch'

/*
 * The settings of CRM, the Support Desk, telephony and the assistant that vendor support may not change while the
 * customer's switch is off: each is read-only with the reason, and the settings beside it stay open. The cards run from
 * their real SFCs; every control prints its name and whether it is disabled.
 */
const app = resolve(import.meta.dirname, '../../..')
const REASON = 'LOCKED-REASON'
const container = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('div', { 'data-can-edit': attrs['can-edit'] ?? attrs.canEdit }, [attrs.description, attrs.help, attrs['disabled-reason'], attrs.title, slots.actions?.(), slots.default?.()] as string[]),
})
const control = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs }) => () => Vue.h('i', { 'data-control': attrs['data-testid'] ?? attrs.id ?? attrs['aria-label'] ?? attrs.label, 'data-disabled': String(Boolean(attrs.disabled)) }),
})
const CONTAINERS = ['SharedSettingsCard', 'SharedPageState', 'SharedSettingRow', 'SharedRecordSection', 'SharedUnsavedChanges', 'SharedFormActions', 'SharedStatusBadge', 'SharedSettingsPage', 'SharedPageHeader', 'UForm', 'UFormField', 'UAlert']
const CONTROLS = ['SharedOptionCards', 'SharedPersonPicker', 'UInput', 'UInputNumber', 'USelect', 'USelectMenu', 'USwitch', 'UButton']
const stubs = Object.fromEntries([...CONTAINERS.map(tag => [tag, container] as const), ...CONTROLS.map(tag => [tag, control] as const)])

const query = (data: unknown) => ({ data: Vue.ref(data), error: Vue.ref(null), isLoading: Vue.ref(false), isPending: Vue.ref(false), refetch: async () => ({ data }) })
const mutation = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false) })
const form = (draft: object) => ({ draft: Vue.ref(draft), state: Vue.ref({ saving: false, reloading: false, conflict: false, dirty: false, message: '' }), save: () => undefined, revert: () => undefined, reload: () => undefined })

const crm = {
  options: { discount_max_percent: { min: 0, max: 100 }, preset: ['general', 'education'] }, distribution_users: [],
  values: {
    preset: 'general', discount_allowed: true, discount_max_percent: 5, price_above_list: 'managers', visibility: 'own', view_log_enabled: true,
    view_log_retention_months: 12, distribution_mode: 'manual', distribution_user_ids: [], start_stage_mode: 'auto', start_stage_id: null,
  },
}
const helpdesk = {
  preset: 'general', visibility: 'team', default_team_id: 3, default_priority: '1', reference_prefix: 'HD', auto_close_stage_ids: [],
  options: { presets: [], visibility: [], customer_stage_mail: [], priorities: [], priority_names: {} },
}
const telephony = {
  recordingPolicy: 'always', recordingAnnouncement: true, recordingRetentionDays: 90, queueDefaultStrategy: 'random', queueDefaultHoldMusic: 'default', agentStatusPolicy: 'both',
}
const team = { id: 3, name: 'Desk', active: true, member_ids: [{ id: 7, name: 'Huda' }], leader_id: 7 }
const agent = {
  key: 'probe', name: { ar: 'ar', en: 'en' }, description: { ar: 'ar', en: 'en' }, enabled: true, read_only: false, memory: true, memory_fixed: false, role_ids: [],
  tools: [{ name: 'probe.list', kind: 'read', mode: 'on', description: { ar: 'probe.list', en: 'probe.list' } }],
}
const ai = { messages_per_user_monthly: 0, input_tokens_per_run: 0, external_send: 'draft_only', knowledge_enabled: false }
const queueProps = { options: undefined }
const helpdeskIntake = { id: 5, name: 'Web', enabled: true, team: { id: 3, name: 'Desk' }, category: null, priority: null }
const requestType = { code: 'issue', team: { id: 3, name: 'Desk' }, next_step_ar: 'ar', next_step_en: 'en' }
const crmIntake = { id: 6, name: 'Web', user_id: 7, user_name: 'Huda', tags: [], mode: 'server' }
/** What the card under test saves with: its patch builder (CRM) or its save, and the body the server would get. */
const saving: { toPatch?: (draft: object) => unknown; save?: (draft: object, latest: object) => Promise<unknown>; sent?: unknown } = {}
const sends = () => ({ mutateAsync: async (body: unknown) => { saving.sent = body; return { items: [] } }, isPending: Vue.ref(false) })

/** The modules the cards import, each answering what the server would. */
const modules = (locked: boolean, recording = 'never') => ({
  '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(locked), reason: Vue.ref(locked ? REASON : undefined) }) },
  '@/composables/settings/useSettingsForm': { useSettingsForm: ({ source, read, save }: { source: () => unknown; read: (value: unknown) => object; save: typeof saving.save }) => { saving.save = save; return form(read(source())) } },
  '@/composables/crm/useCrmSettingsCard': { useCrmSettingsCard: ({ settings, read, toPatch }: { settings: () => typeof crm; read: (values: unknown) => object; toPatch: typeof saving.toPatch }) => { saving.toPatch = toPatch; return form(read(settings().values)) } },
  '@/composables/crm/useCrmLists': { useCrmStages: () => query({ items: [] }), useCrmSources: () => query({ items: [] }) },
  '@/composables/crm/useCrmIntakes': { useCreateCrmIntake: mutation, usePatchCrmIntake: mutation },
  '@/composables/helpdesk/useHelpdeskIntake': { useCreateHelpdeskIntake: mutation, useUpdateHelpdeskIntake: mutation, useUpdateHelpdeskRequestType: mutation },
  '../helpdeskStatus': { HELPDESK_INTAKE_PRIORITY: {} },
  '@/composables/helpdesk/useHelpdesk': { useSaveHelpdeskSettings: mutation },
  '@/composables/helpdesk/useHelpdeskResources': { useSaveHelpdeskResource: mutation },
  '@/composables/ai/useAiSettings': { useSaveAiSettings: mutation, useSaveAiAgent: sends, useRebuildAiKnowledge: mutation },
  '@/composables/telephony/queuePresentation': {
    TELEPHONY_SETTINGS_KEY: [], TELEPHONY_QUEUES_KEY: [], UNREAD_TELEPHONY_SETTINGS: telephony, rangeOf: () => queueProps, removeQueueFromList: () => undefined,
    useTelephonySettingsQuery: () => query(telephony), useTelephonyOptionsQuery: () => query({ enums: {}, ranges: {}, defaults: {} }),
    useTelephonyQueuesQuery: () => query({ items: [{ id: 8, name: 'Queue', recording }] }),
  },
  '@/composables/useAdminRoles': { useAdminRoleDetails: () => query([]) },
  '@/composables/useApi': { ApiError: class extends Error {} },
  '@/utils/crmIntake': crmIntakeUtils,
  '@/utils/helpdeskSettingsPatch': { buildHelpdeskSettingsPatch },
  '@/utils/formFeedback': { saveErrorMessage: () => '' },
  '@/modules/registry': { hasFeature: () => true },
  '@/components/telephony/TelephonyQueueForm.vue': { __esModule: true, default: container },
  '@tanstack/vue-query': { useQueryClient: () => ({}) },
  '@liwan/contracts': { TelephonySettingsSchema: {}, TelephonyQueueDeleteSchema: {}, AI_INPUT_TOKENS_PER_RUN_MAX: 1, AI_MESSAGES_PER_USER_MAX: 1 },
  '@liwan/ui/app/utils/safeReturnTo': { returnToQuery: () => ({}) },
})

async function controls(file: string, props: object, locked: boolean, recording?: string) {
  const html = await renderShared(resolve(app, file), { canEdit: true, ...props }, {}, {
    stubs, modules: modules(locked, recording),
    globals: {
      reactive: Vue.reactive, useId: () => 'form', useToast: () => ({ add: () => undefined }), useApi: () => ({ $api: async (_path: string, options?: { body: unknown }) => { saving.sent = options?.body } }), useAccess: () => ({ can: () => true }), useMe: () => ({ me: Vue.ref({}) }),
      useRoute: () => ({ fullPath: '/settings', path: '/settings', params: { id: '8' } }), navigateTo: async () => undefined,
    },
  })
  const disabled = Object.fromEntries([...html.matchAll(/data-control="([^"]*)" data-disabled="(true|false)"/g)].map(match => [match[1], match[2] === 'true']))
  return { html, disabled }
}

const CARDS: { file: string; props: object; closed: string[]; open: string[] }[] = [
  { file: 'components/crm/settings/CrmPresetCard.vue', props: { settings: crm }, closed: ['crm-preset'], open: [] },
  { file: 'components/crm/settings/CrmPricingCard.vue', props: { settings: crm }, closed: ['crm.settings.pricing.discountAllowed', 'discount-max', 'price-above-list'], open: [] },
  { file: 'components/crm/settings/CrmPrivacyCard.vue', props: { settings: crm }, closed: ['visibility', 'crm.settings.privacy.viewLog', 'view-log-retention'], open: [] },
  { file: 'components/crm/settings/CrmDistributionCard.vue', props: { settings: crm }, closed: ['distribution-members'], open: ['distribution-mode', 'start-stage-mode'] },
  { file: 'components/helpdesk/settings/HelpdeskPolicyCard.vue', props: { settings: helpdesk, stages: [], teams: [] }, closed: ['helpdesk-settings-visibility', 'helpdesk-settings-team'], open: ['helpdesk-settings-preset', 'helpdesk-settings-reopen', 'helpdesk-settings-portal'] },
  { file: 'components/crm/settings/CrmIntakeForm.vue', props: { intake: crmIntake }, closed: ['form-user_id'], open: ['crm-intake-name', 'crm-intake-active'] },
  { file: 'components/helpdesk/settings/HelpdeskIntakeForm.vue', props: { intake: helpdeskIntake, teams: [], categories: [] }, closed: ['helpdesk-intake-team'], open: ['helpdesk-intake-name', 'helpdesk-intake-enabled'] },
  { file: 'components/helpdesk/settings/HelpdeskRequestTypeForm.vue', props: { requestType, teams: [] }, closed: ['helpdesk-request-type-team'], open: ['helpdesk-request-type-save'] },
  { file: 'components/helpdesk/settings/HelpdeskTeamForm.vue', props: { team }, closed: ['helpdesk-team-members', 'helpdesk-team-leader'], open: ['helpdesk-team-name', 'helpdesk-team-save'] },
  { file: 'components/helpdesk/settings/HelpdeskTeamsSection.vue', props: { rows: [team] }, closed: ['helpdesk.settings.resources.active'], open: ['helpdesk-team-add', 'app.edit'] },
  { file: 'components/telephony/TelephonyRecordingSettingsCard.vue', props: { id: 'recording' }, closed: ['telephony-recording-policy', 'telephony-recording-announcement', 'telephony-recording-retention-days'], open: [] },
  { file: 'components/telephony/TelephonyQueueSettingsCard.vue', props: { id: 'queues' }, closed: ['telephony-agent-status-policy'], open: ['telephony-queue-default-strategy', 'telephony-setting-queueRingSeconds'] },
  { file: 'pages/settings/apps/telephony/queues/[id]/edit.vue', props: {}, closed: ['telephony-queue-delete'], open: [] },
  { file: 'components/ai/settings/AiPolicyCard.vue', props: { settings: ai }, closed: ['ai-per-user', 'ai-external-send'], open: ['ai-input-tokens'] },
  { file: 'components/ai/settings/AiKnowledgeCard.vue', props: { settings: ai }, closed: ['ai-knowledge-enabled'], open: ['ai-knowledge-rebuild'] },
  { file: 'components/ai/settings/AiAgentCard.vue', props: { agent, roles: [] }, closed: ['ai.settings.agents.enabled', 'ai.settings.agents.readOnly', 'ai.settings.agents.roles', 'probe.list'], open: ['ai.settings.agents.memory'] },
]

describe('the approval settings of the applications vendor support administers', () => {
  it.each(CARDS)('$file locks them alone, and says why', async ({ file, props, closed, open }) => {
    const locked = await controls(file, props, true)
    expect(locked.html).toContain(REASON)
    for (const name of closed) expect(locked.disabled, name).toHaveProperty([name], true)
    for (const name of open) expect(locked.disabled, name).toHaveProperty([name], false)
    const free = await controls(file, props, false)
    expect(free.html).not.toContain(REASON)
    for (const name of [...closed, ...open]) expect(free.disabled, name).toHaveProperty([name], false)
  })

  it('leaves the deletion of a queue that follows the tenant policy open', async () => {
    const { html, disabled } = await controls('pages/settings/apps/telephony/queues/[id]/edit.vue', {}, true, 'policy')
    expect(html).not.toContain(REASON)
    expect(disabled).toHaveProperty(['telephony-queue-delete'], false)
  })

  it('leaves the first choice of who gets new work open', async () => {
    const first: [string, object, string][] = [
      ['components/crm/settings/CrmIntakeForm.vue', { intake: { ...crmIntake, user_id: null } }, 'form-user_id'],
      ['components/helpdesk/settings/HelpdeskIntakeForm.vue', { intake: { ...helpdeskIntake, team: null }, teams: [], categories: [] }, 'helpdesk-intake-team'],
      ['components/helpdesk/settings/HelpdeskRequestTypeForm.vue', { requestType: { ...requestType, team: null }, teams: [] }, 'helpdesk-request-type-team'],
      ['components/helpdesk/settings/HelpdeskPolicyCard.vue', { settings: { ...helpdesk, default_team_id: null }, stages: [], teams: [] }, 'helpdesk-settings-team'],
    ]
    for (const [file, props, name] of first) expect((await controls(file, props, true)).disabled, file).toHaveProperty([name], false)
  })

  // The server judges every name of a list again, and settings without a revision take an old value for a change.
  it.each([true, false])('sends back no value support may not change (locked: %s)', async (locked) => {
    await controls('components/crm/settings/CrmDistributionCard.vue', { settings: crm }, locked)
    const pool = { distribution_mode: 'manual', start_stage_mode: 'auto', start_stage_id: null }
    expect(saving.toPatch?.({ ...pool, distribution_user_ids: [7] })).toEqual({ values: locked ? pool : { ...pool, distribution_user_ids: [7] } })

    await controls('components/telephony/TelephonyQueueSettingsCard.vue', { id: 'queues' }, locked)
    await saving.save?.({ queueRingSeconds: 30, agentStatusPolicy: 'both' }, {}).catch(() => undefined)
    expect(saving.sent).toEqual(locked ? { queueRingSeconds: 30 } : { queueRingSeconds: 30, agentStatusPolicy: 'both' })

    await controls('components/ai/settings/AiAgentCard.vue', { agent, roles: [] }, locked)
    const { enabled, read_only, tools } = { enabled: true, read_only: false, tools: { 'probe.list': 'on' } }
    await saving.save?.({ enabled, read_only, tools, memory: false, role_ids: [] }, { revision: 4 }).catch(() => undefined)
    expect(saving.sent).toEqual({ key: 'probe', patch: locked ? { memory: false, revision: 4 } : { enabled, read_only, tools, memory: false, revision: 4 } })
  })

  it('omits memory from the save payload and marks the card view-only when locked with memory_fixed', async () => {
    const fixedAgent = { ...agent, key: 'ai_help', memory: false, memory_fixed: true }
    const { enabled, read_only, tools } = { enabled: true, read_only: false, tools: { 'probe.list': 'on' } }

    const unlockedFixed = await controls('components/ai/settings/AiAgentCard.vue', { agent: fixedAgent, roles: [] }, false)
    expect(unlockedFixed.html).toContain('data-can-edit="true"')
    saving.sent = undefined
    await saving.save?.({ enabled, read_only, tools, memory: false, role_ids: [] }, { ...fixedAgent, revision: 4 })
    expect(saving.sent).toEqual({ key: 'ai_help', patch: { enabled, read_only, tools, revision: 4 } })
    expect((saving.sent as { patch: Record<string, unknown> }).patch).not.toHaveProperty('memory')

    saving.sent = undefined
    await saving.save?.({ enabled, read_only, tools, memory: false, role_ids: [2] }, { ...fixedAgent, revision: 4 })
    expect(saving.sent).toEqual({ key: 'ai_help', patch: { enabled, read_only, tools, role_ids: [2], revision: 4 } })
    expect((saving.sent as { patch: Record<string, unknown> }).patch).not.toHaveProperty('memory')

    const lockedEditable = await controls('components/ai/settings/AiAgentCard.vue', { agent, roles: [] }, true)
    expect(lockedEditable.html).toContain('data-can-edit="true"')

    const lockedFixed = await controls('components/ai/settings/AiAgentCard.vue', { agent: fixedAgent, roles: [] }, true)
    expect(lockedFixed.html).toContain('data-can-edit="false"')
    saving.sent = undefined
    const latest = { ...fixedAgent, revision: 4 }
    expect(await saving.save?.({ enabled, read_only, tools, memory: false, role_ids: [] }, latest)).toBe(latest)
    expect(saving.sent).toBeUndefined()
  })
})
