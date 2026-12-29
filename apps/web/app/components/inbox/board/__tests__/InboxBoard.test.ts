import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import * as VueRouter from 'vue-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { InboxRule } from '@liwan/contracts'
import { DEFAULT_STUBS, pageStateStub } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'

// The board against the real queries, the real route guard and a router: what is stubbed is the server and the drawing.
vi.stubGlobal('computed', Vue.computed)
vi.stubGlobal('toValue', Vue.toValue)
// The guard listens for the browser closing the page.
vi.stubGlobal('window', { addEventListener: () => {}, removeEventListener: () => {} })
const $api = vi.fn()
vi.stubGlobal('useApi', () => ({ $api }))
const me = Vue.ref()
vi.stubGlobal('useMe', () => ({ me }))
vi.mock('@/modules/registry', () => import('../../../../modules/registry'))

const APP = resolve(import.meta.dirname, '../../../..')
const LOADED: Record<string, unknown> = {
  'vue': Vue, 'vue-router': VueRouter,
  '@/composables/inbox/inboxBoardNodes': await import('../../../../composables/inbox/inboxBoardNodes'),
  '@/composables/inbox/inboxBoardOrder': await import('../../../../composables/inbox/inboxBoardOrder'),
  '@/composables/inbox/inboxChannelKind': await import('../../../../composables/inbox/inboxChannelKind'),
  '@/composables/inbox/useInboxAutomation': await import('../../../../composables/inbox/useInboxAutomation'),
  '@/composables/inbox/useInboxBoardChannels': await import('../../../../composables/inbox/useInboxBoardChannels'),
  '@/composables/inbox/useInboxBoardLayout': await import('../../../../composables/inbox/useInboxBoardLayout'),
  '@/composables/inbox/useInboxSettings': await import('../../../../composables/inbox/useInboxSettings'),
  '@/modules/registry': await import('../../../../modules/registry'),
  '@/utils/accessPolicy': await import('../../../../utils/accessPolicy'),
  '@/utils/routeQuery': await import('../../../../utils/routeQuery'),
  '@/utils/routeParams': await import('../../../../utils/routeParams'),
  '../../../composables/useNavigationFocus': { takeNavigationFocus: () => null },
}

const FEATURES = ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.automation', 'inbox.campaigns']
const MANAGE = ['inbox.automation.manage', 'inbox.settings.manage', 'inbox.channels.manage']
const rule = (id: number, channel: number | null = null): InboxRule => ({
  id, company_id: 1, sequence: id * 10, channel: channel === null ? null : { id: channel, name: `channel ${channel}` }, flow: null, name: `rule ${id}`, active: true,
  match_kind: 'any', keywords: [], option_id: null, flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true,
  department: null, assignee: null, tags: [], priority: null,
})
const list = <T>(items: T[]) => ({ items, total: items.length })
interface Request { method?: string; body?: Record<string, unknown> }

const settle = async () => { for (let round = 0; round < 6; round += 1) { await new Promise(done => setTimeout(done)); await Vue.nextTick() } }
const apps: Vue.App[] = []
afterEach(() => {
  for (const app of apps.splice(0)) app.unmount()
  $api.mockReset()
})

interface MountOptions { path?: string; capabilities?: readonly string[]; writable?: boolean; rules?: InboxRule[]; refuse?: (path: string, request: Request) => boolean }

async function mount({ path = '/inbox/rules', capabilities = MANAGE, writable = true, rules = [rule(1), rule(2), rule(3, 2)], refuse }: MountOptions = {}) {
  me.value = {
    capabilities, company: { id: 1, name: 'Root' },
    platform: { readable_features: FEATURES, writable_features: writable ? FEATURES : [] },
  }
  const server = { channels: [{ id: 1, name: 'WhatsApp', kind: 'whatsapp', department: null }, { id: 2, name: 'TikTok', kind: 'tiktok', department: null }], rules, nodes: [{ key: 'hours', rule_id: null, x: 5, y: 7 }] as { key: string | null; rule_id: number | null; x: number; y: number }[] }
  const requests: [method: string, path: string, body?: unknown][] = []
  $api.mockImplementation(async (target: string, request: Request = {}) => {
    const method = request.method ?? 'GET'
    requests.push([method, target.replace('/api/v1/inbox', ''), ...(request.body ? [request.body] : [])] as never)
    await Promise.resolve()
    if (refuse?.(target, request)) throw new Error('the server said no')
    if (target.endsWith('/channels/work')) return list(server.channels)
    if (target.endsWith('/rules')) return list(server.rules)
    if (target.endsWith('/rules/reorder')) return list(server.rules = (request.body!.ids as number[]).map(id => server.rules.find(item => item.id === id)!))
    if (target.endsWith('/departments')) return list([{ id: 4, name: 'Reception', members: [], assignment_policy: null }])
    if (target.endsWith('/board/layout')) {
      if (method === 'DELETE') server.nodes = []
      for (const node of (request.body?.nodes ?? []) as typeof server.nodes) server.nodes = [...server.nodes.filter(item => item.key !== node.key || item.rule_id !== node.rule_id), node]
      return list(server.nodes)
    }
    throw new Error(`unexpected ${method} ${target}`)
  })

  const toast = vi.fn()
  const board: { props: Record<string, any>; emit: (name: string, ...values: unknown[]) => void } = { props: {}, emit: () => {} }
  const panel: { props: Record<string, any>; emit: (name: string, ...values: unknown[]) => void; mounts: number } = { props: {}, emit: () => {}, mounts: 0 }
  const fit = vi.fn()
  const SharedFlowBoard = Vue.defineComponent({
    props: ['nodes', 'edges', 'positions', 'label', 'readonly', 'selected'],
    emits: ['update:selected', 'move', 'connect', 'add', 'arrange'],
    setup(props, { emit, slots, expose }) {
      expose({ fit })
      board.emit = emit as never
      return () => {
        board.props = { ...props }
        return Vue.h('div', { 'data-testid': 'flow' }, [
          slots.toolbar?.(),
          props.nodes.map((node: { id: string }) => slots.node?.({ node, highlighted: false, stop: (id: string) => ({ 'data-stop': id }) })),
          props.selected ? Vue.h('aside', { 'data-testid': 'panel' }, slots.panel?.({ close: () => emit('update:selected', null) })) : null,
        ])
      }
    },
  })
  const Panel = Vue.defineComponent({
    props: ['stop', 'channelId', 'readonly'],
    emits: ['update:dirty', 'close'],
    setup(props, { emit }) {
      panel.emit = emit as never
      panel.mounts += 1
      return () => { panel.props = { ...props }; return Vue.h('form') }
    },
  })
  // Only the working hours and the rules have a panel here.
  const boardParts = { boardContent: () => undefined, boardPanel: (name: string) => (['Hours', 'AutoMessage', 'Rule'].includes(name) ? Panel : undefined) }

  const router = VueRouter.createRouter({ history: VueRouter.createMemoryHistory(), routes: [{ path: '/inbox/rules', component: { render: () => Vue.h(Vue.resolveComponent('Board')) } }] })
  const globals: Record<string, unknown> = {
    ...Object.fromEntries(['ref', 'computed', 'watch', 'nextTick', 'useTemplateRef', 'onMounted', 'onBeforeUnmount'].map(name => [name, Vue[name as 'ref']])),
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useToast: () => ({ add: toast }),
    useRoute: VueRouter.useRoute, useRouter: VueRouter.useRouter, useMe: () => ({ me }), navigateTo: (to: string) => router.push(to),
  }
  const load = (file: string): Vue.Component => {
    const code = ts.transpileModule(
      compileScript(parse(readFileSync(file, 'utf8'), { filename: file }).descriptor, { id: file, inlineTemplate: true }).content.replaceAll('import.meta.client', 'false'),
      { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } },
    ).outputText
    const exports: { default?: Vue.Component } = {}
    const require = (name: string) => {
      if (name.endsWith('/boardParts')) return boardParts
      if (name.endsWith('.vue')) return { __esModule: true, default: load(resolve(APP, name.replace('@/', ''))) }
      if (!(name in LOADED)) throw new Error(`${file} imports ${name}`)
      return LOADED[name]
    }
    new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
    return exports.default!
  }

  const app = hostRenderer.createApp({ render: () => Vue.h(VueRouter.RouterView) })
  const errors: unknown[] = []
  app.config.errorHandler = (error) => { errors.push(error) }
  app.config.globalProperties.$t = ((key: string) => key) as never
  const slots = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots: given }) => () => Vue.h('div', attrs, given.default?.()) })
  const UModal = Vue.defineComponent({ props: ['open'], setup: (props, { slots: given }) => () => (props.open ? Vue.h('div', { 'data-testid': 'question' }, given.footer?.()) : null) })
  const components: Record<string, Vue.Component> = {
    ...DEFAULT_STUBS, SharedFlowBoard, UModal, UFormField: slots, SharedPageState: pageStateStub,
    USelect: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('select', attrs) }),
    SharedUnsavedChanges: load(resolve(APP, '../../../packages/ui/app/components/shared/form/UnsavedChanges.vue')),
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
  /** Answers the open question: the first button keeps the draft, the second drops it. */
  const answer = async (drop: boolean) => {
    await (findNodes(byId('question')!, node => node.type === 'button')[drop ? 1 : 0]!.props.onClick as () => unknown)()
    await settle()
  }
  const makeDirty = async () => { panel.emit('update:dirty', true); await settle() }
  const pick = async (id: number) => { (byId('inbox-board-channel')!.props['onUpdate:modelValue'] as (value: number) => void)(id); await settle() }
  const writes = () => requests.filter(([method]) => method !== 'GET')
  const query = () => router.currentRoute.value.query
  return { root, queries, board, panel, router, server, requests, toast, errors, fit, byId, act, answer, makeDirty, pick, writes, query }
}
type Screen = Awaited<ReturnType<typeof mount>>
const nodeOf = (screen: Screen, id: string) => screen.board.props.nodes.find((node: { id: string }) => node.id === id)
const ruleOrder = (screen: Screen) => screen.board.props.nodes.map((node: { id: string }) => node.id).filter((id: string) => id.startsWith('rule-'))
const texts = (node: HostNode): string => (node.text ?? '') + node.children.map(texts).join('')

describe('the auto-reply board', () => {
  it('draws the first channel with its stored positions', async () => {
    const screen = await mount()
    expect(screen.errors).toEqual([])
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id)).toEqual(['start', 'hours', 'rule-1', 'rule-2', 'distribution', 'general', 'alert', 'autoclose', 'survey'])
    expect(screen.board.props.positions).toEqual({ hours: { x: 5, y: 7 } })
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(1)
  })

  it('a drop writes the position at once and rolls back on error', async () => {
    let refused = false
    const screen = await mount({ refuse: (path, request) => refused && path.endsWith('/layout') && request.method === 'PATCH' })
    screen.board.emit('move', 'rule-2', { x: 40, y: 90 })
    await settle()
    expect(screen.writes()).toEqual([['PATCH', '/board/layout', { nodes: [{ key: null, rule_id: 2, x: 40, y: 90 }] }]])
    expect(screen.board.props.positions).toEqual({ 'hours': { x: 5, y: 7 }, 'rule-2': { x: 40, y: 90 } })

    refused = true
    const seen: unknown[] = []
    screen.board.emit('move', 'hours', { x: 300, y: 99999 })
    for (let tick = 0; tick < 12; tick += 1) { await Vue.nextTick(); seen.push(screen.board.props.positions.hours) }
    await settle()
    // Shown before the answer, inside the bounds the server stores, and taken back with it.
    expect(seen).toContainEqual({ x: 300, y: 20000 })
    expect(screen.board.props.positions).toEqual({ 'hours': { x: 5, y: 7 }, 'rule-2': { x: 40, y: 90 } })
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.moveFailed', description: 'the server said no', color: 'error' })
  })

  it('keeps the newer of two quick drags while the first is still being saved', async () => {
    const screen = await mount()
    const seen: unknown[] = []
    screen.board.emit('move', 'hours', { x: 1, y: 1 })
    screen.board.emit('move', 'general', { x: 2, y: 2 })
    for (let tick = 0; tick < 40; tick += 1) { await Vue.nextTick(); seen.push(screen.board.props.positions.general) }
    await settle()
    const shown = seen.slice(seen.findIndex(Boolean))
    expect(shown.length).toBeGreaterThan(0)
    expect(shown.every(Boolean)).toBe(true)
    expect(screen.board.props.positions).toEqual({ hours: { x: 1, y: 1 }, general: { x: 2, y: 2 } })
  })

  it('arrange clears the stored places and frames the board again', async () => {
    const screen = await mount()
    await screen.act('arrange')
    expect(screen.writes()).toEqual([['DELETE', '/board/layout']])
    expect(screen.board.props.positions).toEqual({})
    expect(screen.fit).toHaveBeenCalledOnce()
  })

  it('a port drop sends every rule id, hidden ones included', async () => {
    const screen = await mount()
    expect(ruleOrder(screen)).toEqual(['rule-1', 'rule-2'])
    await screen.act('connect', 'rule-1', 'distribution')
    expect(screen.writes()).toEqual([['POST', '/rules/reorder', { ids: [2, 3, 1] }]])
    expect(ruleOrder(screen)).toEqual(['rule-2', 'rule-1'])
    await screen.act('connect', 'hours', 'rule-1')
    expect(screen.writes().at(-1)).toEqual(['POST', '/rules/reorder', { ids: [1, 2, 3] }])
    // The order it already has.
    await screen.act('connect', 'rule-1', 'rule-2')
    expect(screen.writes()).toHaveLength(2)
  })

  it('a refused reorder refetches the rules and shows the error', async () => {
    const screen = await mount({ refuse: path => path.endsWith('/reorder') })
    // Somebody else deleted a rule while the board was open.
    screen.server.rules = [rule(2), rule(3, 2)]
    await screen.act('connect', 'rule-1', 'distribution')
    expect(screen.requests.filter(([method, path]) => method === 'GET' && path === '/rules')).toHaveLength(2)
    expect(ruleOrder(screen)).toEqual(['rule-2'])
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.reorderFailed', description: 'the server said no', color: 'error' })
  })

  it.each([
    ['a missing rule', '/inbox/rules?node=rule-999.when&q=kept', { q: 'kept' }],
    ['a rule of another channel', '/inbox/rules?channel=1&node=rule-3.when', { channel: '1' }],
    ['a missing team', '/inbox/rules?node=department-9', {}],
    ['an unknown channel', '/inbox/rules?channel=99&node=hours', { node: 'hours' }],
  ])('a link to %s opens no panel for it and cleans the query', async (_name, path, query) => {
    const screen = await mount({ path })
    expect(screen.errors).toEqual([])
    expect(screen.query()).toEqual(query)
    expect(Boolean(screen.byId('panel'))).toBe('node' in query)
    expect(screen.toast).not.toHaveBeenCalled()
  })

  it('a link opens its step, a click opens another, and Back returns', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    expect(screen.panel.props).toEqual({ stop: 'hours', channelId: 1, readonly: false })
    await screen.act('update:selected', 'rule-2.then')
    expect(screen.query()).toEqual({ node: 'rule-2.then' })
    screen.router.back()
    await settle()
    expect(screen.panel.props.stop).toBe('hours')
    await screen.act('update:selected', null)
    expect(screen.query()).toEqual({})
  })

  it('the plus opens one new rule at its place', async () => {
    const screen = await mount()
    await screen.act('add', { from: 'rule-1', to: 'rule-2' })
    expect(screen.query()).toEqual({ node: 'new', after: '1' })
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id).slice(2, 5)).toEqual(['rule-1', 'new', 'rule-2'])
    await screen.act('add', { from: 'hours', to: 'rule-1' })
    expect(screen.query()).toEqual({ node: 'new' })
  })

  it('with a dirty panel a drag, a port drop, arrange and a channel change ask first', async () => {
    const changes: [string, (screen: Screen) => Promise<void>][] = [
      ['PATCH', screen => screen.act('move', 'general', { x: 1, y: 1 })],
      ['POST', screen => screen.act('connect', 'rule-1', 'distribution')],
      ['DELETE', screen => screen.act('arrange')],
      ['', screen => screen.pick(2)],
    ]
    for (const [method, change] of changes) {
      const screen = await mount({ path: '/inbox/rules?node=hours' })
      await screen.makeDirty()
      await change(screen)
      expect(screen.byId('question'), method).toBeTruthy()
      expect(screen.writes()).toEqual([])
      await screen.answer(false)
      expect(screen.writes()).toEqual([])
      expect(screen.query()).toEqual({ node: 'hours' })
      expect(screen.panel.mounts).toBe(1)

      await change(screen)
      await screen.answer(true)
      // Asked once: the answer also stands for the route guard, and the panel starts again from the saved values.
      expect(screen.byId('question')).toBeFalsy()
      expect(screen.panel.mounts).toBeGreaterThan(1)
      expect(screen.writes().map(([sent]) => sent)).toEqual(method ? [method] : [])
      expect(screen.query()).toEqual(method ? { node: 'hours' } : { node: 'hours', channel: '2' })
    }
  })

  it('a dirty panel asks before another step, and the parts of one rule share the draft', async () => {
    const screen = await mount({ path: '/inbox/rules?node=rule-1.when' })
    await screen.makeDirty()
    await screen.act('update:selected', 'rule-1.then')
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.panel.props.stop).toBe('rule-1.then')
    expect(screen.panel.mounts).toBe(1)

    await screen.act('update:selected', 'hours')
    expect(screen.byId('question')).toBeTruthy()
    expect(screen.panel.props.stop).toBe('rule-1.then')
    await screen.answer(true)
    expect(screen.panel.props.stop).toBe('hours')
    // The draft went with the panel, so nothing asks now.
    await screen.act('update:selected', 'welcome')
    expect(screen.byId('question')).toBeFalsy()

    // Two messages are two drafts, though one step draws them.
    await screen.makeDirty()
    await screen.act('update:selected', 'away')
    expect(screen.byId('question')).toBeTruthy()
  })

  it('a panel that saves and closes in one go is not asked about', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.makeDirty()
    screen.panel.emit('update:dirty', false)
    screen.panel.emit('close')
    await settle()
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.query()).toEqual({})
  })

  it('says so when the step of an unsaved draft is deleted by somebody else', async () => {
    const screen = await mount({ path: '/inbox/rules?node=rule-1.when' })
    await screen.makeDirty()
    screen.server.rules = [rule(2)]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'rules'] })
    await settle()
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.stepGone', color: 'warning' })
    expect(screen.query()).toEqual({})
    expect(screen.byId('question')).toBeFalsy()
  })

  it('a readonly unit is not draggable', async () => {
    const reader = await mount({ writable: false, path: '/inbox/rules?node=hours' })
    expect(reader.board.props.readonly).toBe(true)
    expect(reader.board.props.nodes.every((node: { fixed: boolean }) => node.fixed)).toBe(true)
    expect(reader.panel.props.readonly).toBe(true)

    const settings = await mount({ capabilities: ['inbox.automation.manage'] })
    expect(nodeOf(settings, 'start')).toMatchObject({ state: 'readonly', fixed: true })
    expect(nodeOf(settings, 'hours')).toMatchObject({ state: 'open', fixed: false })
  })

  it('only the rule group of another company stays in place', async () => {
    const screen = await mount({ rules: [rule(1), { ...rule(2), company_id: 2 }] })
    expect(nodeOf(screen, 'rule-1').fixed).toBe(false)
    expect(nodeOf(screen, 'rule-2').fixed).toBe(true)
  })

  it('keeps the shown channel and the draft when the list comes back in another order', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.makeDirty()
    screen.server.channels = [{ id: 7, name: 'New', kind: 'whatsapp', department: null }, ...screen.server.channels]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'channels'] })
    await settle()
    expect(screen.byId('inbox-board-channel')!.props.items).toHaveLength(3)
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(1)
    expect(screen.panel.mounts).toBe(1)
    expect(screen.toast).not.toHaveBeenCalled()
    // The draft is still guarded.
    await screen.act('update:selected', 'welcome')
    expect(screen.byId('question')).toBeTruthy()
  })

  it.each(['/inbox/rules?node=hours', '/inbox/rules?channel=1&node=hours'])('says so when the shown channel goes with an unsaved draft (%s)', async (path) => {
    const screen = await mount({ path })
    await screen.makeDirty()
    screen.server.channels = screen.server.channels.slice(1)
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'channels'] })
    await settle()
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.stepGone', color: 'warning' })
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(2)
    expect(screen.query()).toEqual({ node: 'hours' })
    expect(screen.byId('question')).toBeFalsy()
  })

  it('agreeing to drop a draft for another step is not reported as a loss', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.makeDirty()
    await screen.act('update:selected', 'welcome')
    await screen.answer(true)
    expect(screen.panel.props.stop).toBe('welcome')
    expect(screen.toast).not.toHaveBeenCalled()
  })

  it('a refused move of a rule reads the rules again, so a deleted one goes', async () => {
    const screen = await mount({ refuse: (path, request) => path.endsWith('/layout') && request.method === 'PATCH' })
    screen.server.rules = [rule(2)]
    await screen.act('move', 'hours', { x: 1, y: 1 })
    expect(ruleOrder(screen)).toEqual(['rule-1', 'rule-2'])
    await screen.act('move', 'rule-1', { x: 1, y: 1 })
    expect(ruleOrder(screen)).toEqual(['rule-2'])
  })

  it('a locked step says why and opens nothing', async () => {
    const screen = await mount({ capabilities: ['inbox.settings.manage'] })
    expect(texts(screen.byId('inbox-board-start')!)).toContain('inboxBoard.locked')
    expect(texts(screen.root)).toContain('inboxBoard.noChannel')
    await screen.act('update:selected', 'start')
    expect(screen.query()).toEqual({})
    // It reads neither the rules nor a channel list, which would answer 403.
    expect(screen.requests.map(([, path]) => path).sort()).toEqual(['/board/layout', '/departments'])
  })

  it('shows the error of a source it cannot do without, and tries again', async () => {
    let down = true
    const screen = await mount({ refuse: path => down && path.endsWith('/layout') })
    expect(screen.byId('page-state-error')).toBeTruthy()
    down = false
    ;(screen.byId('page-state-error')!.props.onRetry as () => void)()
    await settle()
    expect(screen.byId('flow')).toBeTruthy()
  })
})
