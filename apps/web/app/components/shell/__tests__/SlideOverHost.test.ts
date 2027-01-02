import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { ASSISTANT_PANEL, NOTIFICATIONS_PANEL, slideOverId } from '../../../composables/useSlideOver'

const file = resolve(import.meta.dirname, '../SlideOverHost.vue')
const NotificationsBody = Vue.defineComponent({ setup: () => () => Vue.h('div', 'notifications-body') })
const AssistantBody = Vue.defineComponent({ setup: () => () => Vue.h('div', 'assistant-body') })
const mounted: Vue.App[] = []
afterEach(() => { mounted.splice(0).forEach(app => app.unmount()) })

interface MountedPanelCall {
  id: string
  open: boolean
  docked: boolean
  onClose?: () => void
}

async function mountBothHosts(initialOpen: string | null = null) {
  const open = Vue.ref<string | null>(initialOpen)
  const closeCalls: Array<{ restoreFocus?: boolean } | undefined> = []
  const route = Vue.reactive({ path: '/projects', fullPath: '/projects' })
  const surface = Vue.ref({ capability: 'ai.use', labelKey: 'nav.ai', to: '/ai', load: async () => ({ default: AssistantBody }) })
  const showButton = Vue.computed(() => route.path !== '/ai' && Boolean(surface.value))
  const bodyLoaded = Vue.ref(false)
  const close = vi.fn((options?: { restoreFocus?: boolean }) => {
    closeCalls.push(options)
    open.value = null
  })
  const slideOver = { open, close, show: (id: string) => { open.value = id }, toggle: (id: string) => { open.value = open.value === id ? null : id } }
  const panels = new Map<string, MountedPanelCall>()

  const ShellSlideOver = Vue.defineComponent({
    inheritAttrs: false,
    props: { id: String, open: Boolean, docked: Boolean, title: String, closeLabel: String, allTo: [String, Object], allLabel: String, flush: Boolean },
    emits: ['close'],
    setup(props, { emit, slots }) {
      return () => {
        if (props.id) panels.set(props.id, { id: props.id, open: Boolean(props.open), docked: Boolean(props.docked), onClose: () => emit('close') })
        return Vue.h('aside', { id: props.id, 'data-open': String(props.open), 'data-docked': String(props.docked) }, [slots.lead?.(), slots.default?.()])
      }
    },
  })
  const ShellAppTile = Vue.defineComponent({ setup: () => () => Vue.h('span') })

  const Host = loadShared(file, {
    globals: { useRoute: () => route },
    modules: {
      '@/components/notifications/NotificationsPanel.vue': { __esModule: true, default: NotificationsBody },
      '@/composables/useAssistantSheet': {
        assistantBodyView: () => AssistantBody,
        useAssistantSheet: () => ({ surface, showButton, bodyLoaded, fullPageTo: () => ({ path: '/ai' }) }),
      },
      '@/composables/useShellModel': { useShellModel: () => ({ activeModule: Vue.ref('projects') }) },
      '@/composables/useSlideOver': { ASSISTANT_PANEL, NOTIFICATIONS_PANEL, slideOverId, useSlideOver: () => slideOver },
    },
  })

  const root = createHostNode()
  const app = hostRenderer.createApp({
    render: () => Vue.h('div', [Vue.h(Host, { mode: 'overlay' }), Vue.h(Host, { mode: 'dock' })]),
  })
  app.component('ShellSlideOver', ShellSlideOver)
  app.component('ShellAppTile', ShellAppTile)
  app.mount(root)
  mounted.push(app)
  await Vue.nextTick()
  return { root, open, close, closeCalls, route, panels }
}

describe('SlideOverHost mode isolation', () => {
  it('mounts notifications only in overlay mode and closes it on route change without restoring focus', async () => {
    const ctx = await mountBothHosts(NOTIFICATIONS_PANEL)
    expect(ctx.panels.get('slide-over-notifications')).toMatchObject({ open: true, docked: false })
    expect(ctx.panels.has('slide-over-assistant')).toBe(false)

    ctx.route.path = '/finance'
    ctx.route.fullPath = '/finance'
    await Vue.nextTick()
    expect(ctx.close).toHaveBeenCalledWith({ restoreFocus: false })
    expect(ctx.open.value).toBeNull()
  })

  it('keeps the docked assistant open across non-AI routes and closes it only on /ai or explicit close', async () => {
    const ctx = await mountBothHosts(ASSISTANT_PANEL)
    expect(ctx.panels.get('slide-over-assistant')).toMatchObject({ open: true, docked: true })
    expect(ctx.panels.has('slide-over-notifications')).toBe(false)

    // Navigating to another workspace page leaves the docked panel open.
    ctx.route.path = '/finance/invoices'
    ctx.route.fullPath = '/finance/invoices?status=open'
    await Vue.nextTick()
    expect(ctx.close).not.toHaveBeenCalled()
    expect(ctx.open.value).toBe(ASSISTANT_PANEL)

    // Navigating to /ai removes the assistant from dock hosting and closes it without pulling focus back.
    ctx.route.path = '/ai'
    ctx.route.fullPath = '/ai'
    await Vue.nextTick()
    expect(ctx.close).toHaveBeenCalledWith({ restoreFocus: false })
    expect(ctx.open.value).toBeNull()
  })

  it('emits regular close (restoring focus) only for the currently open panel', async () => {
    const ctx = await mountBothHosts(ASSISTANT_PANEL)
    ctx.panels.get('slide-over-assistant')!.onClose?.()
    expect(ctx.close).toHaveBeenCalledWith()
    expect(ctx.open.value).toBeNull()

    // A stale close callback while another panel is open does not close the active panel.
    ctx.open.value = NOTIFICATIONS_PANEL
    ctx.close.mockClear()
    ctx.panels.get('slide-over-assistant')!.onClose?.()
    expect(ctx.close).not.toHaveBeenCalled()
    expect(ctx.open.value).toBe(NOTIFICATIONS_PANEL)
  })
})
