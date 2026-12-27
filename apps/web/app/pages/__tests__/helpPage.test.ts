import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'

const file = resolve(import.meta.dirname, '../help/index.vue')

const messages = {
  'help.title': 'مركز المساعدة', 'help.soon': 'قريبًا', 'help.knowledgeBase.title': 'قاعدة المعرفة',
  'help.assistant.title': 'اسأل الذكاء', 'help.support.title': 'فتح طلب دعم فني',
}
const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })

function mountPage({ configured = true, demo = false, assistant = true, hydrated = true } = {}) {
  const openWithPrompt = vi.fn()
  const globals = {
    computed: Vue.computed,
    useMe: () => ({ me: Vue.ref({ platform: { is_demo: demo } }) }),
    useHydrated: () => Vue.ref(hydrated),
  }
  const options = { messages, globals }
  const stubs = {
    ...DEFAULT_STUBS,
    NuxtLink: passthrough('a'),
    SharedPageContainer: passthrough('main'),
    SharedPageHeader: Vue.defineComponent({ props: { title: { type: String, default: '' } }, setup: props => () => Vue.h('h1', props.title) }),
    SharedSettingsNavList: loadShared('SettingsNavList', options),
    SharedSettingsNavRow: loadShared('SettingsNavRow', options),
    SharedStatusBadge: Vue.defineComponent({ props: { label: { type: String, default: '' } }, setup: props => () => Vue.h('span', { 'data-badge': props.label }) }),
  }
  const Page = loadShared(file, {
    ...options,
    modules: {
      '@/composables/useAssistantSheet': { useAssistantSheet: () => ({ showButton: Vue.ref(assistant), openWithPrompt }) },
      '@/composables/useHelpdeskRequest': { useHelpdeskRequest: () => ({ configured: Vue.ref(configured) }) },
    },
  })
  const app = hostRenderer.createApp(Page)
  for (const [name, component] of Object.entries(stubs)) app.component(name, component)
  const root = createHostNode()
  app.mount(root)
  const entry = (id: string) => findNode(root, node => node.props['data-testid'] === id)
  return { entry, openWithPrompt }
}
const click = (node: HostNode) => (node.props.onClick as (event: unknown) => void)({})

describe('help page', () => {
  it('shows the knowledge base as coming soon, with no link and no action', () => {
    const { entry } = mountPage()
    const row = entry('help-knowledge-base')!
    expect(row.type).toBe('div')
    expect(row.props.to).toBeUndefined()
    expect(row.props.onClick).toBeUndefined()
    expect(findNode(row, node => node.props['data-badge'] === 'قريبًا')).toBeDefined()
  })

  it('opens the assistant panel from its entry', () => {
    const { entry, openWithPrompt } = mountPage()
    click(entry('help-ask-assistant')!)
    expect(openWithPrompt).toHaveBeenCalledOnce()
  })

  it('keeps the assistant entry disabled until hydration, and leaves it out for a user without the assistant', () => {
    expect(mountPage({ hydrated: false }).entry('help-ask-assistant')!.props.disabled).toBe(true)
    expect(mountPage({ assistant: false }).entry('help-ask-assistant')).toBeUndefined()
  })

  it('links the support request to the feedback page', () => {
    expect(mountPage().entry('help-support-request')!.props.to).toBe('/account/feedback')
  })

  it('leaves the support request out without a desk and in a demo', () => {
    expect(mountPage({ configured: false }).entry('help-support-request')).toBeUndefined()
    expect(mountPage({ demo: true }).entry('help-support-request')).toBeUndefined()
  })
})
