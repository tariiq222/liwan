import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'

const file = resolve(import.meta.dirname, '../AiSidebar.vue')
const mounted: Vue.App[] = []
afterEach(() => { mounted.splice(0).forEach(app => app.unmount()) })

const messages: Record<string, string> = {
  'ai.title': 'ليوان AI',
  'ai.memory.title': 'ذاكرتي',
  'ai.history.views.archived': 'المؤرشفة',
  'nav.footerShortcuts': 'اختصارات التذييل',
  'nav.allApps': 'كل التطبيقات',
  'nav.allAppsCaption': 'التطبيقات',
}

const NuxtLink = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: [String, Object], default: '' } },
  setup: (props, { attrs, slots }) => () => Vue.h('a', { ...attrs, href: typeof props.to === 'string' ? props.to : '#' }, slots.default?.()),
})
const SharedBrandWordmark = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs }) => () => Vue.h('span', { ...attrs, 'data-wordmark': '' }),
})
const AiRunListStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { archived: { type: Boolean, default: false } },
  emits: ['new', 'update:archived'],
  setup: (props, { emit }) => () => Vue.h('div', {
    'data-testid': 'ai-run-list',
    'data-archived': String(props.archived),
    onNew: () => emit('new'),
  }),
})

interface Options {
  isDesktop?: boolean
  aiEnabled?: boolean
  canUse?: boolean
  lastNonAiPath?: string
  routePath?: string
  memoryTotal?: number
}

function buildOptions(options: Options = {}) {
  const isDesktop = Vue.ref(options.isDesktop ?? true)
  const lastNonAiPath = Vue.ref(options.lastNonAiPath ?? '/projects')
  const requestNew = vi.fn()
  const useMediaQuery = vi.fn(() => isDesktop)
  let memoryEnabledSource: Vue.ComputedRef<boolean> | null = null
  const useAiMemory = vi.fn((enabled: Vue.ComputedRef<boolean>) => {
    memoryEnabledSource = enabled
    return { data: Vue.ref(options.memoryTotal === undefined ? { items: [], total: 0 } : { items: [], total: options.memoryTotal }) }
  })
  const modules: Record<string, unknown> = {
    '@vueuse/core': { useMediaQuery },
    '@/components/ai/AiRunList.vue': { __esModule: true, default: AiRunListStub },
    '@/composables/ai/useAiMemory': { useAiMemory },
    '@/composables/useAiConversation': { useAiConversation: () => ({ requestNew }) },
    '@/composables/useAssistantSheet': { useAssistantSheet: () => ({ lastNonAiPath }) },
  }
  const globals = {
    useRoute: () => ({ path: options.routePath ?? '/ai' }),
    useRuntimeConfig: () => ({ public: { aiEnabled: options.aiEnabled ?? true } }),
    useAccess: () => ({ can: () => options.canUse ?? true }),
  }
  const stubs = { ...DEFAULT_STUBS, NuxtLink, SharedBrandWordmark }
  return {
    renderOptions: { messages, modules, globals, stubs },
    useMediaQuery,
    useAiMemory,
    requestNew,
    memoryEnabled: () => memoryEnabledSource?.value ?? false,
  }
}

const findNode = (root: HostNode, testId: string): HostNode | null =>
  root.props['data-testid'] === testId ? root : root.children.map(child => findNode(child, testId)).find(Boolean) ?? null

describe('AiSidebar', () => {
  it('renders the unified sidebar at >= 1100px and renders nothing below 1100px', async () => {
    const desktop = buildOptions({ isDesktop: true })
    const desktopHtml = await renderShared(file, {}, {}, desktop.renderOptions)
    expect(desktop.useMediaQuery).toHaveBeenCalledWith('(min-width: 1100px)', { ssrWidth: 1280 })
    expect(desktopHtml).toContain('data-testid="application-navigation"')
    expect(desktopHtml).toContain('data-mode="ai"')
    expect(desktopHtml).toContain('data-testid="ai-run-list"')

    const tablet = buildOptions({ isDesktop: false })
    const tabletHtml = await renderShared(file, {}, {}, tablet.renderOptions)
    expect(tabletHtml).not.toContain('data-testid="application-navigation"')
    expect(tabletHtml).not.toContain('data-testid="ai-run-list"')
    expect(tablet.memoryEnabled()).toBe(false)
  })

  it('omits AiRunList and disables useAiMemory when aiEnabled is false', async () => {
    const disabled = buildOptions({ aiEnabled: false })
    const html = await renderShared(file, {}, {}, disabled.renderOptions)
    expect(html).toContain('data-testid="application-navigation"')
    expect(html).not.toContain('data-testid="ai-run-list"')
    expect(disabled.memoryEnabled()).toBe(false)
  })

  it('renders the 3-tile footer with apps return link, memory badge, and active state on /ai/memory', async () => {
    const withNotes = buildOptions({ lastNonAiPath: '/tasks?view=board', routePath: '/ai/memory', memoryTotal: 4 })
    const html = await renderShared(file, {}, {}, withNotes.renderOptions)
    expect(html).toContain('data-testid="ai-sidebar-apps"')
    expect(html).toContain('href="/tasks?view=board"')
    expect(html).toContain('data-testid="ai-memory-link"')
    expect(html).toContain('href="/ai/memory"')
    expect(html).toContain('data-active="true"')
    expect(html).toContain('data-slot="badge"')
    expect(html).toContain('>4<')
    expect(html).toContain('data-testid="ai-view-archived"')

    const empty = buildOptions({ lastNonAiPath: '', memoryTotal: 0 })
    const emptyHtml = await renderShared(file, {}, {}, empty.renderOptions)
    expect(emptyHtml).toContain('href="/"')
    expect(emptyHtml).not.toContain('data-slot="badge"')
  })

  it('toggles archived state from the footer button and binds it to AiRunList', async () => {
    const setup = buildOptions({ isDesktop: true })
    const component = loadShared(file, setup.renderOptions)
    const root = createHostNode()
    const app = hostRenderer.createApp({ render: () => Vue.h(component) })
    for (const [name, stub] of Object.entries(setup.renderOptions.stubs)) app.component(name, stub)
    app.mount(root)
    mounted.push(app)

    const archivedButton = () => findNode(root, 'ai-view-archived')!
    const runList = () => findNode(root, 'ai-run-list')!
    expect(archivedButton().props['aria-pressed']).toBe(false)
    expect(runList().props['data-archived']).toBe('false')

    ;(archivedButton().props.onClick as () => void)()
    await Vue.nextTick()
    expect(archivedButton().props['aria-pressed']).toBe(true)
    expect(archivedButton().props['data-active']).toBe('true')
    expect(runList().props['data-archived']).toBe('true')

    ;(archivedButton().props.onClick as () => void)()
    await Vue.nextTick()
    expect(archivedButton().props['aria-pressed']).toBe(false)
    expect(runList().props['data-archived']).toBe('false')
  })
})
