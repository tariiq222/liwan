import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import * as VueRouter from 'vue-router'
import * as contracts from '@liwan/contracts'
import { afterEach, vi } from 'vitest'
import type { InboxAgentShifts, InboxAgentShiftSource, InboxChannelAutomation, InboxShiftRequest, InboxTeam, InboxRule, InboxSettings, InboxTikTokShortcut, InboxWorkingHours } from '@liwan/contracts'
import { DEFAULT_STUBS, pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { canReach } from '../../../../utils/accessPolicy'
import * as calendarDate from '../../../../../../../packages/ui/app/composables/calendarDate'

// The board against the real queries, the real route guard and a router: what is stubbed is the server, the drawing and
// the controls. A part of the board is mounted through it, so that what it emits and what it reads are the real thing.
vi.stubGlobal('computed', Vue.computed)
vi.stubGlobal('toValue', Vue.toValue)
// The guard listens for the browser closing the page.
vi.stubGlobal('window', { addEventListener: () => {}, removeEventListener: () => {} })
const $api = vi.fn()
vi.stubGlobal('useApi', () => ({ $api }))
const me = Vue.ref()
vi.stubGlobal('useMe', () => ({ me }))
const t = (key: string, values?: Record<string, unknown>) => (values ? `${key} ${Object.values(values).join(' ')}` : key)
vi.stubGlobal('useI18n', () => ({ t, locale: Vue.ref('ar') }))
vi.mock('@/modules/registry', () => import('../../../../modules/registry'))
vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
// `v-show` writes the style of an element, which a host node does not have.
const styles = new WeakMap<object, Record<string, string>>()
Object.defineProperty(Object.getPrototypeOf(createHostNode()), 'style', {
  configurable: true,
  get(this: object) {
    if (!styles.has(this)) styles.set(this, {})
    return styles.get(this)
  },
})

const APP = resolve(import.meta.dirname, '../../../..')
const SHARED = resolve(APP, '../../../packages/ui/app/components/shared')
const HERE = '../../../../'
const sources = import.meta.glob([
  '../../../../composables/inbox/*.ts', '../../../../composables/useInboxChannelOpportunityMode.ts', '../../../../composables/useInboxAgentHrShifts.ts', '../../../../composables/settings/useApprovalSettingsLock.ts', '../../../../utils/{accessPolicy,formFeedback,listFormat,routeParams,routeQuery}.ts',
  '../../../../modules/registry.ts', '../../../../modules/inbox/companyHours.ts',
], { eager: true })
/** Editors with tests of their own, drawn as an element that keeps what they are given. */
const MARKED = ['InboxAutoContentEditor', 'InboxFlowPicker']

export const FEATURES = ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.automation', 'inbox.campaigns', 'inbox.flows']
export const MANAGE = ['inbox.automation.manage', 'inbox.settings.manage', 'inbox.channels.manage']
export const rule = (id: number, channel: number | null = null, extra: Partial<InboxRule> = {}): InboxRule => ({
  id, company_id: 1, sequence: id * 10, channel: channel === null ? null : { id: channel, name: `channel ${channel}` }, flow: null, name: `rule ${id}`, active: true,
  match_kind: 'any', keywords: [], option_id: null, flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true,
  team: null, assignee: null, tags: [], priority: null, ...extra,
})
export const FORM = {
  id: 6, name: 'Visit', channel: { id: 1, name: 'WhatsApp' },
  screens: [{ id: 1, key: 'SCREEN_A', title: 'Details', footer_label: 'Send', fields: [
    { id: 1, kind: 'heading', text: 'Hello' },
    { id: 2, kind: 'dropdown', key: 'service', label: 'Service', required: true, sensitive: false, options: [{ key: 'o1', title: 'Checkup', description: null }, { key: 'o2', title: 'Follow up', description: null }] },
    { id: 3, kind: 'checkbox', key: 'topics', label: 'Topics', required: false, sensitive: false, min_selected: null, max_selected: null, options: [{ key: 'o1', title: 'Booking', description: null }] },
    { id: 4, kind: 'opt_in', key: 'consent', label: 'Consent', required: false },
    { id: 5, kind: 'date', key: 'day', label: 'Day', required: false, sensitive: false, helper_text: null, min_date: null, max_date: null },
    { id: 6, kind: 'text_input', key: 'city', label: 'City', required: false, sensitive: false, input_type: 'text', helper_text: null, min_chars: null, max_chars: null },
  ] }],
}

const list = <T>(items: T[]) => ({ items, total: items.length })
const named = (id: unknown, label: string) => (typeof id === 'number' ? { id, name: `${label} ${id}` } : null)
/** What the server stores for the write body of a rule. */
function storedRule(body: Record<string, any>, before: InboxRule): InboxRule {
  const { channel_id, flow_id, team_id, assignee_id, tag_ids, ...fields } = body
  return {
    ...before, ...fields,
    ...('channel_id' in body && { channel: named(channel_id, 'channel') }), ...('flow_id' in body && { flow: named(flow_id, 'form') }),
    ...('team_id' in body && { team: named(team_id, 'team') }), ...('assignee_id' in body && { assignee: named(assignee_id, 'agent') }),
    ...('tag_ids' in body && { tags: (tag_ids as number[]).map(id => named(id, 'tag')!) }),
  }
}

export const HOURS: InboxWorkingHours = {
  timezone: 'Asia/Riyadh', holidays: [],
  days: [6, 0, 1, 2, 3].map(weekday => ({ weekday, from: '09:00', to: '17:00' })),
}
export const AUTOMATION: InboxChannelAutomation = {
  welcome: { enabled: true, idle_days: 0, content: { body: 'Welcome' } },
  away: { enabled: false, repeat_hours: 12, content: null },
  csat: { enabled: false, question: 'How was it?', good: 'Good', neutral: 'Fine', bad: 'Bad' },
}

export const SETTINGS: InboxSettings = {
  visibility_policy: 'team', auto_close_hours: 72, retention_months: 24, assignment_policy: 'manual', first_response_alert_minutes: 0,
  report_retention_months: 36, agent_shifts_enabled: false, unavailable_release: 'keep',
}

export const SHORTCUTS: InboxTikTokShortcut[] = [
  { id: 1, kind: 'question', sequence: 0, question: 'Where?', answer: 'Riyadh', title: null, content: null, audit: 'approved', sync_error: null },
  { id: 2, kind: 'prompt', sequence: 1, question: null, answer: null, title: 'Book', content: 'Book a visit', audit: 'approved', sync_error: null },
] as InboxTikTokShortcut[]

/** HR's week of an agent whose working time it owns: Sunday to Saturday, one day worked. */
export const HR_WEEK: InboxAgentShiftSource['week'] = Array.from({ length: 7 }, (_, day) => ({ date: `2026-11-0${day + 1}`, shifts: day === 0 ? [{ from: '09:00', to: '17:00' }] : [] }))
export const shiftRequest = (extra: Partial<InboxShiftRequest> = {}): InboxShiftRequest => ({
  id: 31, date_start: '2026-11-08', date_end: null, note: 'Mornings', state: 'pending', rejection_reason: null, can_withdraw: true, created_at: '2026-11-01T08:00:00Z', ...extra,
})
export const hrSource = (request: InboxShiftRequest | null = null): InboxAgentShiftSource => ({ managed_by: 'hr', week: HR_WEEK, request, can_request: true })

export interface Request { method?: string; body?: Record<string, any>; query?: { limit?: number; offset?: number } }
export type Refusal = Error | boolean | undefined

function serve(rules: InboxRule[], refuse?: (path: string, request: Request) => Refusal) {
  const server = {
    hours: structuredClone(HOURS),
    automation: { 1: structuredClone(AUTOMATION), 2: structuredClone(AUTOMATION) } as Record<number, InboxChannelAutomation>,
    channels: [{ id: 1, company_id: 1, name: 'WhatsApp', kind: 'whatsapp', team: null }, { id: 2, company_id: 1, name: 'TikTok', kind: 'tiktok', team: null }] as Record<string, unknown>[],
    teams: [{ id: 4, name: 'Reception', members: [{ id: 8, name: 'Sara' }, { id: 9, name: 'Omar' }], assignment_policy: null }] as InboxTeam[],
    teamHours: {} as Record<number, InboxWorkingHours | null>,
    settings: { ...SETTINGS },
    shifts: {} as Record<number, InboxAgentShifts>,
    /** The agents whose working time HR owns, by user; the inbox owns everybody else's. */
    hr: {} as Record<number, InboxAgentShiftSource>,
    ownership: { agents: 3, managed_by_hr: 1 },
    agents: [{ id: 8, name: 'Sara', available: true, in_shift: true }] as { id: number; name: string; available: boolean; in_shift: boolean }[],
    rules,
    nodes: [{ key: 'hours', rule_id: null, x: 5, y: 7 }] as { key: string | null; rule_id: number | null; x: number; y: number }[],
    tags: [{ id: 1, name: 'tag 1' }],
    shortcuts: structuredClone(SHORTCUTS),
    shortcutsEnabled: { question: true, prompt: false },
    opportunity: 'manual',
    tried: { inside_hours: true, auto_message: null, rules: [] } as { inside_hours: boolean; auto_message: string | null; rules: { id: number; name: string }[] },
  }
  const requests: [method: string, path: string, body?: any][] = []
  $api.mockImplementation(async (target: string, request: Request = {}) => {
    const { method = 'GET', body } = request
    const path = target.replace('/api/v1/inbox', '')
    requests.push(body ? [method, path, body] : [method, path])
    await Promise.resolve()
    const refusal = refuse?.(path, request)
    if (refusal) throw refusal === true ? new Error('the server said no') : refusal
    const id = Number(path.split('/')[2])
    const shortcut = /^\/channels\/(\d+)\/tiktok\/shortcuts(?:\/(\w+))?$/.exec(path)
    if (shortcut) {
      const [, , item] = shortcut
      if (item === 'enable') {
        server.shortcutsEnabled[body!.kind as 'question' | 'prompt'] = body!.enabled
        return { kind: body!.kind, enabled: body!.enabled, ...list(server.shortcuts) }
      }
      if (method === 'GET') return list(server.shortcuts)
      if (method === 'DELETE') return void (server.shortcuts = server.shortcuts.filter(stored => stored.id !== Number(item)))
      const before = server.shortcuts.find(stored => stored.id === Number(item)) ?? { id: 90 + server.shortcuts.length, sequence: 0, audit: 'draft' as const, sync_error: null }
      const saved = { ...before, ...body } as InboxTikTokShortcut
      server.shortcuts = [...server.shortcuts.filter(stored => stored.id !== saved.id), saved]
      return saved
    }
    if (/^\/channels\/\d+\/crm-settings$/.test(path)) {
      if (method === 'PATCH') server.opportunity = body!.opportunity_mode
      return { channel_id: id, opportunity_mode: server.opportunity }
    }
    if (/^\/channels\/\d+\/automation$/.test(path)) {
      return method === 'PATCH' ? (server.automation[id] = { ...server.automation[id]!, ...body }) : server.automation[id]
    }
    if (/^\/teams\/\d+\/working-hours$/.test(path)) {
      if (method === 'PUT') server.teamHours[id] = body!.working_hours
      return { working_hours: server.teamHours[id] ?? null }
    }
    // The four routes of the bridge to HR.
    if (/^\/agents\/\d+\/shift-source$/.test(path)) return structuredClone(server.hr[id] ?? { managed_by: 'inbox', week: [], request: null, can_request: false })
    if (/^\/agents\/\d+\/shift-requests$/.test(path)) return (server.hr[id]!.request = shiftRequest({ date_end: null, ...body }))
    if (/^\/agents\/\d+\/shift-requests\/\d+\/withdraw$/.test(path)) return (server.hr[id]!.request = { ...server.hr[id]!.request!, state: 'withdrawn', can_withdraw: false })
    if (path === '/hr/shift-ownership') return { ...server.ownership }
    if (/^\/agents\/\d+\/shifts$/.test(path)) return method === 'PUT' ? (server.shifts[id] = body as InboxAgentShifts) : server.shifts[id] ?? { ranges: [] }
    if (path === '/api/v1/settings/inbox') return method === 'PATCH' ? (server.settings = { ...server.settings, ...body }) : server.settings
    if (path === '/working-hours') return method === 'PUT' ? (server.hours = body as InboxWorkingHours) : server.hours
    switch (`${method} ${path.replace(/\/\d+$/, '/id')}`) {
      case 'GET /channels/id': {
        const channel = server.channels.find(item => item.id === id)!
        return { ...channel, tiktok_pauses: [], tiktok_questions_enabled: server.shortcutsEnabled.question, tiktok_prompts_enabled: server.shortcutsEnabled.prompt }
      }
      case 'GET /channels':
      case 'GET /channels/work': return list(server.channels.map(channel => ({ ...channel })))
      case 'GET /automation/channels': return list(server.channels.map(({ team: _team, ...channel }) => channel))
      case 'PATCH /channels/id': {
        const channel = server.channels.find(item => item.id === id)!
        channel.team = server.teams.find(item => item.id === body!.team_id) ?? null
        return { ...channel, connection: { provider: 'meta' } }
      }
      case 'GET /teams': {
        // The server's page: 50 teams unless more are asked for, and never over 200.
        const { limit = 50, offset = 0 } = request.query ?? {}
        return { items: server.teams.slice(offset, offset + Math.min(limit, 200)), total: server.teams.length }
      }
      case 'POST /teams':
      case 'PATCH /teams/id': {
        const { member_ids, ...fields } = body!
        const before = server.teams.find(item => item.id === id) ?? { id: 40 + server.teams.length, name: '', members: [], assignment_policy: null }
        const saved = { ...before, ...fields, ...(member_ids && { members: (member_ids as number[]).map(member => named(member, 'agent')!) }) }
        server.teams = [...server.teams.filter(item => item.id !== saved.id), saved]
        return saved
      }
      case 'DELETE /teams/id': return void (server.teams = server.teams.filter(item => item.id !== id))
      case 'GET /agents': return list(server.agents)
      case 'GET /tags': return list(server.tags)
      case 'POST /tags': {
        const tag = { id: 50 + server.tags.length, name: body!.name as string }
        server.tags = [...server.tags, tag]
        return tag
      }
      case 'GET /flows/id': return FORM
      case 'GET /rules': return list(server.rules)
      case 'POST /rules': {
        const added = storedRule(body!, rule(90 + server.rules.length))
        server.rules = [...server.rules, added]
        return added
      }
      case 'PATCH /rules/id': {
        server.rules = server.rules.map(item => (item.id === id ? storedRule(body!, item) : item))
        return server.rules.find(item => item.id === id)
      }
      case 'DELETE /rules/id': return void (server.rules = server.rules.filter(item => item.id !== id))
      case 'POST /rules/reorder': return list(server.rules = (body!.ids as number[]).map(wanted => server.rules.find(item => item.id === wanted)!))
      case 'POST /rules/test': return server.tried
      case 'GET /board/layout': return list(server.nodes)
      case 'DELETE /board/layout': return void (server.nodes = [])
      case 'PATCH /board/layout': {
        for (const node of body!.nodes as typeof server.nodes) server.nodes = [...server.nodes.filter(item => item.key !== node.key || item.rule_id !== node.rule_id), node]
        return list(server.nodes)
      }
    }
    throw new Error(`unexpected ${method} ${target}`)
  })
  return { server, requests }
}

export const settle = async () => { for (let round = 0; round < 6; round += 1) { await new Promise(done => setTimeout(done)); await Vue.nextTick() } }
const apps: Vue.App[] = []
afterEach(() => {
  for (const app of apps.splice(0)) app.unmount()
  $api.mockReset()
})

const element = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
/** A section draws what stands in its header too. */
const section = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('SharedRecordSection', attrs, [slots.actions?.(), slots.default?.()]) })
const confirm = Vue.defineComponent({
  emits: ['confirm', 'cancel'],
  setup: (_, { emit }) => () => Vue.h('div', { 'data-testid': 'inline-confirm' }, [Vue.h('button', { 'data-testid': 'inline-confirm-action', 'onClick': () => emit('confirm') })]),
})

interface Parts { boardContent: (name: string) => Vue.Component | undefined; boardPanel: (name: string) => Vue.Component | undefined }
export interface BoardOptions {
  path?: string
  capabilities?: readonly string[]
  writable?: boolean
  demo?: boolean
  /** The user is vendor support, kept off the customer's approval settings. */
  support?: boolean
  /** Modules switched off. */
  off?: readonly string[]
  /** Modules switched off that stay readable. */
  retained?: readonly string[]
  /** Features held on top of the usual ones. */
  extra?: readonly string[]
  rules?: InboxRule[]
  /** An error, or true for a plain one, instead of the answer. */
  refuse?: (path: string, request: Request) => Refusal
  /** Changes what the server holds before the first request. */
  prepare?: (server: ReturnType<typeof serve>['server']) => void
  /** Stands in for the content and panel files, which are the real ones otherwise. */
  parts?: Parts
}

export async function mountBoard({ path = '/inbox/rules', capabilities = MANAGE, writable = true, demo = false, support = false, off = [], retained = [], extra = [], rules = [rule(1), rule(2), rule(3, 2)], refuse, prepare, parts }: BoardOptions = {}) {
  const features = [...FEATURES, ...extra].filter(feature => !off.includes(feature))
  me.value = { capabilities, company: { id: 1, name: 'Root' }, entitlements: Object.fromEntries(features.map(feature => [feature, !retained.includes(feature)])), platform: { readable_features: features, writable_features: writable ? features.filter(feature => !retained.includes(feature)) : [], is_demo: demo }, can_change_approval_settings: !support }
  const { server, requests } = serve(rules, refuse)
  prepare?.(server)

  const toast = vi.fn()
  // A composable of the board calls these as auto-imports, outside the compiled parts.
  vi.stubGlobal('useToast', () => ({ add: toast }))
  vi.stubGlobal('useHydrated', () => Vue.ref(true))
  const board: { props: Record<string, any>; emit: (name: string, ...values: unknown[]) => void } = { props: {}, emit: () => {} }
  const start = vi.fn()
  const SharedFlowBoard = Vue.defineComponent({
    props: ['nodes', 'edges', 'positions', 'label', 'readonly', 'selected', 'highlighted'],
    emits: ['update:selected', 'move', 'connect', 'add', 'arrange'],
    setup(props, { emit, slots, expose }) {
      expose({ start })
      board.emit = emit as never
      const open = (id: string) => emit('update:selected', id)
      const stop = (id: string) => ({ 'data-stop': id, 'onClick': () => open(id) })
      return () => {
        board.props = { ...props }
        return Vue.h('div', { 'data-testid': 'flow' }, [
          slots.toolbar?.(),
          props.nodes.map((node: { id: string }) => slots.node?.({ node, highlighted: false, stop, open })),
          props.selected ? Vue.h('aside', { 'data-testid': 'panel' }, slots.panel?.({ close: () => emit('update:selected', null) })) : null,
          slots.bar?.(),
        ])
      }
    },
  })

  const router = VueRouter.createRouter({ history: VueRouter.createMemoryHistory(), routes: [{ path: '/inbox/rules', component: { render: () => Vue.h(Vue.resolveComponent('Board')) } }] })
  const globals: Record<string, unknown> = {
    ...Object.fromEntries(['ref', 'reactive', 'computed', 'watch', 'nextTick', 'useTemplateRef', 'onMounted', 'onBeforeUnmount'].map(name => [name, Vue[name as 'ref']])),
    useI18n: () => ({ t, locale: Vue.ref('ar') }), useHydrated: () => Vue.ref(true), useToast: () => ({ add: toast }),
    useRoute: VueRouter.useRoute, useRouter: VueRouter.useRouter, useMe: () => ({ me }), navigateTo: (to: string) => router.push(to),
    useAccess: () => ({ can: (capability: string) => canReach(me.value, capability) }),
  }
  const loaded = new Map<string, Vue.Component>()
  function load(file: string): Vue.Component {
    const known = loaded.get(file)
    if (known) return known
    const code = ts.transpileModule(
      compileScript(parse(readFileSync(file, 'utf8'), { filename: file }).descriptor, { id: file, inlineTemplate: true }).content.replaceAll('import.meta.client', 'false'),
      { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } },
    ).outputText
    const exports: { default?: Vue.Component } = {}
    const require = (name: string) => {
      if (name === 'vue') return Vue
      if (name === 'vue-router') return VueRouter
      if (name === '@liwan/contracts') return contracts
      if (name.endsWith('/calendarDate')) return calendarDate
      if (name.endsWith('/boardParts')) return parts ?? realParts
      if (name.endsWith('/useNavigationFocus')) return { takeNavigationFocus: () => null }
      const marked = MARKED.find(component => name.endsWith(`/${component}.vue`))
      if (marked) return { __esModule: true, default: element(marked) }
      if (name.endsWith('.vue')) return { __esModule: true, default: load(resolve(APP, name.replace('@/', ''))) }
      const module = sources[`${HERE}${name.replace('@/', '')}.ts`]
      if (!module) throw new Error(`${file} imports ${name}`)
      return module
    }
    new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
    loaded.set(file, exports.default!)
    return exports.default!
  }
  const part = (folder: string) => (name: string) => {
    const file = resolve(APP, `components/inbox/board/${folder}/${name}.vue`)
    return existsSync(file) ? load(file) : undefined
  }
  const realParts: Parts = { boardContent: part('nodes'), boardPanel: part('panels') }

  const app = hostRenderer.createApp({ render: () => Vue.h(VueRouter.RouterView) })
  const errors: unknown[] = []
  app.config.errorHandler = (error) => { errors.push(error) }
  app.config.globalProperties.$t = t as never
  const UModal = Vue.defineComponent({ props: ['open'], setup: (props, { slots }) => () => (props.open ? Vue.h('div', { 'data-testid': 'question' }, slots.footer?.()) : null) })
  const components: Record<string, Vue.Component> = {
    ...DEFAULT_STUBS, SharedFlowBoard, UModal, SharedRecordSection: section, SharedPageState: pageStateStub, SharedInlineConfirm: confirm,
    ...Object.fromEntries(['UFormField', 'UInput', 'UInputTags', 'UTextarea', 'USelect', 'USelectMenu', 'USwitch', 'SharedDateField', 'SharedTimeSelect', 'SharedPersonPicker', 'UInputNumber', 'SharedSegmentedControl', 'SharedSubCard', 'SharedOptionCards', 'SharedPersonAvatar', 'SharedSettingRow'].map(name => [name, element(name)])),
    SharedUnsavedChanges: load(resolve(SHARED, 'form/UnsavedChanges.vue')),
    Board: load(resolve(APP, 'components/inbox/board/InboxBoard.vue')),
  }
  for (const [name, component] of Object.entries(components)) app.component(name, component)
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  app.use(router).use(VueQueryPlugin, { queryClient: queries })
  await router.push(path)
  const root = createHostNode()
  app.mount(root)
  apps.push(app as never)
  await settle()

  const byId = (id: string) => findNode(root, node => node.props['data-testid'] === id)
  const act = async (name: string, ...values: unknown[]) => { board.emit(name, ...values); await settle() }
  const click = async (id: string) => { await (byId(id)!.props.onClick as () => unknown)(); await settle() }
  /** What a control holds, and giving it another value as the reader would. */
  const valueOf = (id: string) => byId(id)!.props.modelValue ?? byId(id)!.props['model-value']
  const set = async (id: string, value: unknown) => { (byId(id)!.props['onUpdate:modelValue'] as (value: unknown) => void)(value); await settle() }
  /** Answers the open question: the first button keeps the draft, the second drops it. */
  const answer = async (drop: boolean) => {
    await (findNodes(byId('question')!, node => node.type === 'button')[drop ? 1 : 0]!.props.onClick as () => unknown)()
    await settle()
  }
  const writes = () => requests.filter(([method]) => method !== 'GET')
  const query = () => router.currentRoute.value.query
  return { root, queries, board, router, server, requests, toast, errors, start, byId, act, click, valueOf, set, answer, writes, query }
}
export type Screen = Awaited<ReturnType<typeof mountBoard>>
export const texts = (node: HostNode): string => (node.text ?? '') + node.children.map(texts).join('')
