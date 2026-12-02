import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNodes, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as aiSuggestions from '../../../utils/aiSuggestions'

const file = resolve(import.meta.dirname, '../HomeAssistantBanner.vue')
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, label: { type: String, default: '' } },
  setup: (props, { attrs }) => () => props.to ? Vue.h('a', { ...attrs, href: props.to }, props.label) : Vue.h('button', { type: 'button', ...attrs }, props.label),
})
const messages = {
  'ai.home.title': 'اقتراحات المساعد اليوم', 'ai.home.ask': 'اسأل المساعد',
  'home.banner.idle': 'اسأل عن عملائك ومهامك واجتماعاتك', 'home.banner.title': '{n} أشياء تستحق وقتك اليوم',
  'home.banner.followUpPrompt': 'ساعدني في متابعة: {title}',
  'home.banner.followUpDetailPrompt': 'ساعدني في متابعة «{title}» ({detail})',
  'ai.starters.overdue': 'ما مهامي المتأخرة؟', 'ai.starters.projects': 'كيف حال مشاريعي النشطة؟', 'ai.starters.week': 'ماذا عندي هذا الأسبوع؟',
}

interface Row { id: string; label: string; to: string; tone: 'urgent' | 'normal'; module: string; suggestion?: string }
const row = (id: string, suggestion?: string): Row => ({ id, label: `بند ${id}`, to: `/${id}`, tone: 'normal', module: 'tasks', ...(suggestion ? { suggestion } : {}) })

async function render({ rows = [] as Row[], surface = true, allowed = true } = {}) {
  const useAttention = vi.fn(() => ({ rows: Vue.computed(() => rows) }))
  const openWithPrompt = vi.fn()
  const html = await renderShared(file, {}, {}, {
    messages, stubs: { ...DEFAULT_STUBS, UButton },
    globals: { useMe: () => ({ me: Vue.ref({}) }) },
    modules: {
      '@/composables/useAssistantSheet': { useAssistantSheet: () => ({ openWithPrompt }) },
      '@/composables/useAttention': { useAttention },
      '@/composables/nav/attentionModel': { WORK_ROWS_LIMIT: 100 },
      '@/modules/surfaces': { assistantSurface: () => (surface ? { capability: 'ai.use', labelKey: 'nav.ai', to: '/ai', load: async () => ({}) } : undefined) },
      '@/utils/aiSuggestions': aiSuggestions,
      '@/utils/accessPolicy': { canReach: () => allowed },
    },
  })
  return { html, useAttention, openWithPrompt }
}

describe('HomeAssistantBanner', () => {
  it('formats contextual buttons as user-to-assistant follow-up requests without duplicating focus record links', async () => {
    const { html } = await render({ rows: [row('a', 'راجع المهام المتأخرة أولًا'), row('b')] })
    expect(html).toContain('اقتراحات المساعد اليوم')
    expect(html.match(/data-testid="home-assistant-row"/g)).toHaveLength(3)
    expect(html).toContain('ساعدني في متابعة: بند a')
    expect(html).toContain('ساعدني في متابعة: بند b')
    expect(html).toContain('ما مهامي المتأخرة؟')
    expect(html).not.toContain('href="/a"')
    expect(html).not.toContain('href="/b"')
    expect(html).toContain('<h2 class="text-base font-semibold leading-snug">')
    expect(html).not.toContain('font-display')
    expect(html).toContain('ring-1 ring-default')
  })

  it('sends an explicit user-to-assistant prompt carrying item title and contextual detail on click', () => {
    const openWithPrompt = vi.fn()
    const Banner = loadShared(file, {
      messages,
      stubs: { ...DEFAULT_STUBS, UButton },
      globals: { useMe: () => ({ me: Vue.ref({}) }) },
      modules: {
        '@/composables/useAssistantSheet': { useAssistantSheet: () => ({ openWithPrompt }) },
        '@/composables/useAttention': { useAttention: () => ({ rows: Vue.computed(() => [row('a', 'راجع المهام المتأخرة أولًا'), row('b')]) }) },
        '@/composables/nav/attentionModel': { WORK_ROWS_LIMIT: 100 },
        '@/modules/surfaces': { assistantSurface: () => ({ capability: 'ai.use', labelKey: 'nav.ai', to: '/ai', load: async () => ({}) }) },
        '@/utils/aiSuggestions': aiSuggestions,
        '@/utils/accessPolicy': { canReach: () => true },
      },
    })
    const app = hostRenderer.createApp(Vue.defineComponent({ render: () => Vue.h(Banner) }))
    for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, UButton })) app.component(name, stub)
    const host = createHostNode()
    app.mount(host)
    try {
      const buttons = findNodes(host, node => node.props['data-testid'] === 'home-assistant-prompt')
      expect(buttons).toHaveLength(3)
      ;(buttons[0]!.props.onClick as (event: { currentTarget: null }) => void)({ currentTarget: null })
      expect(openWithPrompt).toHaveBeenCalledWith('ساعدني في متابعة «بند a» (راجع المهام المتأخرة أولًا)', null)
      ;(buttons[1]!.props.onClick as (event: { currentTarget: null }) => void)({ currentTarget: null })
      expect(openWithPrompt).toHaveBeenCalledWith('ساعدني في متابعة: بند b', null)
    } finally {
      app.unmount()
    }
  })

  it('has the ask button to the assistant surface', async () => {
    expect((await render({ rows: [row('a')] })).html).toMatch(/data-testid="home-assistant-ask"[^>]*href="\/ai"|href="\/ai"[^>]*data-testid="home-assistant-ask"/)
  })

  it('still offers starter suggestions and invites a question when there is nothing urgent', async () => {
    const { html } = await render({ rows: [] })
    expect(html).toContain('اسأل عن عملائك ومهامك واجتماعاتك')
    expect(html.match(/data-testid="home-assistant-row"/g)).toHaveLength(3)
    expect(html).toContain('ما مهامي المتأخرة؟')
    expect(html).toContain('home-assistant-ask')
  })

  it('is absent when the assistant surface does not exist or the user may not use it', async () => {
    expect((await render({ rows: [row('a')], surface: false })).html).not.toContain('home-assistant-banner')
    expect((await render({ rows: [row('a')], allowed: false })).html).not.toContain('home-assistant-banner')
  })

  it('scopes attention to null when there is no assistant surface for the user', async () => {
    const asked = await render({ rows: [row('a')] })
    expect((asked.useAttention.mock.calls[0] as unknown as [() => string | null])[0]()).toBe('all')
    const none = await render({ rows: [row('a')], allowed: false })
    expect((none.useAttention.mock.calls[0] as unknown as [() => string | null])[0]()).toBeNull()
  })
})
