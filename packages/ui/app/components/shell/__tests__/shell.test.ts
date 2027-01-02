import { resolve } from 'node:path'
import * as Vue from 'vue'
import * as VueUse from '@vueuse/core'
import { renderToString } from '@vue/server-renderer'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { SIDEBAR_DOCK_COLLAPSED, SIDEBAR_DRAWER, useSidebarCollapsed } from '../../../composables/useSidebarCollapsed'
import * as shellCount from '../../../utils/shellCount'
import { dropDuplicatedDescription } from '../../../utils/tooltipDescription'
import { loadShared, renderShared } from '../../../../test/helpers/renderShared'

const file = (name: string) => resolve(import.meta.dirname, `../${name}.vue`)
const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h(tag, attrs, slots.default?.()) } })
const slotOnly = Vue.defineComponent({ props: { label: String, disabled: Boolean }, setup(_, { slots }) { return () => slots.default?.() } })
const countModule = { modules: { '../../utils/shellCount': shellCount } }
const stubs = { ShellAppTile: passthrough('span'), ShellTip: slotOnly }
// The real ShellTip over a UTooltip stand-in that draws its tooltip text (role=tooltip) only while the tooltip is enabled.
const tooltipStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { text: String, disabled: Boolean, delayDuration: Number, content: Object },
  setup(props, { slots }) {
    return () => [slots.default?.(), props.disabled ? null : Vue.h('span', { role: 'tooltip', 'data-side': props.content?.side, 'data-delay': props.delayDuration }, props.text)]
  },
})
const tipOptions = (collapsed: boolean, dir = 'rtl') => ({ globals: { useSidebarCollapsed: () => Vue.ref(collapsed), useI18n: () => ({ localeProperties: Vue.ref({ dir }) }) } })
const tipStubs = (collapsed: boolean, dir = 'rtl') => ({ ...stubs, UTooltip: tooltipStub, ShellTip: loadShared(resolve(import.meta.dirname, '../ShellTip.vue'), tipOptions(collapsed, dir)) })
const row = (id: string, extra: Record<string, unknown> = {}) => ({ id, label: id, icon: 'i-lucide-circle', to: `/${id}`, active: false, testId: `row-${id}`, ...extra })

describe('ShellNavRow', () => {
  const render = (item: Record<string, unknown>) => renderShared(file('ShellNavRow'), { item, testId: 'hook' }, {}, { stubs, ...countModule })

  it('marks the open page with aria-current and the active flag', async () => {
    const html = await render(row('tasks', { active: true }))
    expect(html).toContain('aria-current="page"')
    expect(html).toContain('data-active="true"')
    expect(await render(row('tasks'))).not.toContain('aria-current')
  })

  it('names the link by its label and no longer relies on a native title', async () => {
    const html = await render(row('tasks', { label: 'مهامي' }))
    expect(html).toContain('aria-label="مهامي"')
    expect(html).not.toContain('title=')
    expect(html).toContain('data-testid="hook"')
  })

  describe('name tooltip of the icon-only strip', () => {
    const renderTip = (collapsed: boolean, dir?: string) => renderShared(file('ShellNavRow'), { item: row('tasks', { label: 'مهامي' }) }, {}, { stubs: tipStubs(collapsed, dir), ...countModule })

    it('shows the label as a tooltip when the sidebar is collapsed, 300ms after hover, on the inline-end side', async () => {
      const html = await renderTip(true)
      expect(html).toContain('role="tooltip"')
      expect(html).toContain('>مهامي</span>')
      expect(html).toContain('data-delay="300"')
      expect(html).toContain('data-side="left"')
      expect(await renderTip(true, 'ltr')).toContain('data-side="right"')
    })

    it('leaves no aria-describedby on the labelled row, and the helper drops Reka\'s link only from labelled triggers', async () => {
      expect(await renderTip(true)).not.toContain('aria-describedby')
      const el = (attrs: Record<string, string>) => {
        const store = { ...attrs }
        return { store, getAttribute: (n: string) => store[n] ?? null, removeAttribute: (n: string) => { delete store[n] } } as unknown as Element & { store: Record<string, string> }
      }
      const labelled = el({ 'aria-describedby': 'tip', 'aria-label': 'مهامي' })
      const unlabelled = el({ 'aria-describedby': 'tip' })
      const tip = { getAttribute: (n: string) => (n === 'role' ? 'tooltip' : null) } as unknown as Element
      dropDuplicatedDescription({ querySelectorAll: () => [labelled], getElementById: () => tip })
      expect(labelled.store['aria-describedby']).toBeUndefined()
      dropDuplicatedDescription({ querySelectorAll: () => [unlabelled], getElementById: () => ({ getAttribute: () => 'note' } as unknown as Element) })
      expect(unlabelled.store['aria-describedby']).toBe('tip')
    })

    it('draws no tooltip when the sidebar is expanded, so the label is never shown twice', async () => {
      expect(await renderTip(false)).not.toContain('role="tooltip"')
    })
  })

  it('draws a bare icon unless the row belongs to an application', async () => {
    expect(await render(row('home'))).toContain('liwan-shell-icon')
    expect(await render(row('crm', { app: 'crm' }))).not.toContain('liwan-shell-icon')
  })

  it('caps the count at 99+', async () => {
    expect(await render(row('inbox', { count: 4 }))).toContain('>4<')
    expect(await render(row('inbox', { count: 250 }))).toContain('>99+<')
  })

  it('draws no count for zero, and still draws a positive one', async () => {
    expect(await render(row('tasks', { count: 0 }))).not.toContain('data-slot="count"')
    expect(await render(row('tasks', { count: 1 }))).toContain('data-slot="count"')
    expect(await render(row('tasks', { count: 100 }))).toContain('>99+<')
  })
})

describe('ShellNavSection', () => {
  const branch = row('planning', { label: 'التخطيط', children: [row('all', { label: 'الكل' }), row('mine', { label: 'مهامي', active: true })] })
  const popoverStub = Vue.defineComponent({
    inheritAttrs: false,
    props: { content: Object, ui: Object },
    setup(props, { slots }) {
      return () => Vue.h('div', { 'data-popover': 'true', 'data-side': props.content?.side, 'data-align': props.content?.align }, [
        slots.default?.({ open: false }),
        slots.content?.({ close: () => {} }),
      ])
    },
  })
  const render = (items: unknown[], extra: Record<string, unknown> = {}, options: { collapsed?: boolean; dir?: string } = {}) =>
    renderShared(file('ShellNavSection'), { label: 'المشاريع', items, ...extra }, {}, {
      stubs: { ...stubs, ShellNavRow: passthrough('a'), UPopover: popoverStub },
      globals: { useSidebarCollapsed: () => Vue.ref(options.collapsed ?? false), useI18n: () => ({ localeProperties: Vue.ref({ dir: options.dir ?? 'rtl' }) }) },
    })

  it('lists flat rows under a heading with an optional edit link', async () => {
    const html = await render([row('a'), row('b')], { title: 'تطبيقاتي', action: { label: 'تعديل', to: '/apps' } })
    expect(html).toContain('role="group"')
    expect(html).toContain('<h3>تطبيقاتي</h3>')
    expect(html).toContain('>تعديل<')
    expect(html).toContain('data-testid="side-section-action"')
  })

  it('opens the branch that holds the current page and shows its children', async () => {
    const html = await render([branch])
    expect(html).toContain('aria-expanded="true"')
    expect(html).toContain('liwan-side-branch')
    expect(html).toContain('data-testid="submenu-planning"')
    expect(html).not.toContain('data-popover="true"')
  })

  it('draws the flyout arrow only on the icon strip, never on an inline branch', async () => {
    expect(await render([branch])).not.toContain('liwan-side-marker')
    expect(await render([branch], {}, { collapsed: true })).toContain('liwan-side-marker')
  })

  it('keeps a branch closed when the current page is elsewhere', async () => {
    const closed = row('planning', { children: [row('all'), row('mine')] })
    const html = await render([closed])
    expect(html).toContain('aria-expanded="false"')
    expect(html).not.toContain('liwan-side-branch')
  })

  it('disables a branch button until hydration', async () => {
    expect(await render([branch], { hydrated: false })).toMatch(/<button[^>]*disabled/)
  })

  it('enables a branch button when hydrated is omitted', async () => {
    expect(await render([branch])).not.toMatch(/<button[^>]*disabled/)
  })

  it('renders expandable branches inside a side UPopover when the sidebar is collapsed (768–1099px)', async () => {
    const rtl = await render([branch], {}, { collapsed: true, dir: 'rtl' })
    expect(rtl).toContain('data-popover="true"')
    expect(rtl).toContain('data-side="left"')
    expect(rtl).toContain('liwan-side-branch-menu')
    expect(rtl).toContain('<p class="liwan-side-branch-title">التخطيط</p>')
    expect(rtl).toContain('data-testid="submenu-planning"')
    expect(rtl).not.toContain('class="liwan-side-branch"')
    // The trigger says on its icon that a flyout opens beside it: the arrow rides the icon's corner, mirrored in RTL.
    expect(rtl).toMatch(/data-slot="icon"[^>]*>.*?liwan-side-marker[^>]*>.*?rtl:rotate-180/)

    const ltr = await render([branch], {}, { collapsed: true, dir: 'ltr' })
    expect(ltr).toContain('data-side="right"')
  })
})

describe('ShellPanelRow', () => {
  const render = (props: Record<string, unknown>) => renderShared(file('ShellPanelRow'), { title: 'إشعار جديد', ...props }, {}, { stubs })

  it('renders a visual unread indicator dot on unread rows and omits it on read rows', async () => {
    const unread = await render({ unread: true })
    expect(unread).toContain('data-unread="true"')
    expect(unread).toContain('data-slot="unread"')

    const read = await render({ unread: false })
    expect(read).not.toContain('data-unread="true"')
    expect(read).not.toContain('data-slot="unread"')
  })
})

describe('ShellCoreApps', () => {
  const items = [row('home', { label: 'يومي', active: true }), row('tasks', { label: 'مهامي', count: 4 }), row('chat', { label: 'المحادثات', count: 250 })]
  const render = (props: Record<string, unknown> = {}, stubOptions: Record<string, unknown> = { stubs: { ...stubs, NuxtLink: passthrough('a') }, ...countModule }) =>
    renderShared(file('ShellCoreApps'), { label: 'التطبيقات الأساسية', items, ...props }, {}, stubOptions)

  it('is a named group with one link per core application to its own page, in the order given', async () => {
    const html = await render()
    expect(html).toContain('role="group"')
    expect(html).toContain('aria-label="التطبيقات الأساسية"')
    expect(html).toContain('data-testid="core-apps"')
    expect([...html.matchAll(/data-testid="core-app-(\w+)"/g)].map(match => match[1])).toEqual(['home', 'tasks', 'chat'])
    expect(html).toContain('to="/tasks"')
  })

  it('names each tile by its label, with the count in the name, and draws the label as a caption under the icon', async () => {
    const html = await render()
    expect(html).toContain('aria-label="يومي"')
    expect(html).toContain('aria-label="مهامي (4)"')
    expect(html).toContain('aria-label="المحادثات (99+)"')
    expect([...html.matchAll(/data-slot="caption"[^>]*>([^<]+)</g)].map(match => match[1])).toEqual(['يومي', 'مهامي', 'المحادثات'])
  })

  it('marks the open application with aria-current and the active flag, and no other', async () => {
    const html = await render()
    expect(html.match(/aria-current="page"/g)).toHaveLength(1)
    expect(html).toMatch(/data-active="true"[^>]*data-testid="core-app-home"|data-testid="core-app-home"[^>]*data-active="true"/)
  })

  it('draws the badge only for an item with a count, capped at 99+', async () => {
    const html = await render()
    expect(html.match(/data-slot="badge"/g)).toHaveLength(2)
    expect(html).toContain('>4</bdi>')
    expect(html).toContain('>99+</bdi>')
  })

  it('puts the badge outside the glyph on the tile, before the caption', async () => {
    const html = await render({ items: [row('chat', { label: 'المحادثات', count: 1 })] })
    expect(html).toMatch(/data-slot="glyph"[^>]*>.*?<\/span><span data-slot="badge"[^>]*><bdi dir="ltr">1<\/bdi>.*?data-slot="caption"/)
  })

  it('draws no badge and no (0) in the name for a zero count, and still draws a positive one', async () => {
    const zero = await render({ items: [row('tasks', { label: 'مهامي', count: 0 })] })
    expect(zero).not.toContain('data-slot="badge"')
    expect(zero).not.toContain('(0)')
    expect(zero).toContain('aria-label="مهامي"')
    const one = await render({ items: [row('tasks', { label: 'مهامي', count: 1 })] })
    expect(one).toContain('data-slot="badge"')
    expect(one).toContain('aria-label="مهامي (1)"')
    expect(await render({ items: [row('tasks', { label: 'مهامي', count: 100 })] })).toContain('aria-label="مهامي (99+)"')
  })

  it('prefixes the test ids for the drawer copy and draws nothing for an empty row', async () => {
    expect(await render({ testIdPrefix: 'mobile-' })).toContain('data-testid="mobile-core-app-tasks"')
    expect(await render({ items: [] })).not.toContain('liwan-side-core')
  })

  it('shows the name tooltip only in the icon strip, on the inline-end side, because the expanded row has captions', async () => {
    const withTips = (collapsed: boolean) => ({ stubs: { ...stubs, NuxtLink: passthrough('a'), UTooltip: tooltipStub, ShellTip: loadShared(resolve(import.meta.dirname, '../ShellTip.vue'), tipOptions(collapsed)) }, ...countModule }) as never
    expect(await render({}, withTips(false))).not.toContain('role="tooltip"')
    const strip = await render({}, withTips(true))
    expect(strip).toContain('role="tooltip"')
    expect(strip).toContain('data-side="left"')
  })
})

describe('ShellFooterBar', () => {
  const tools = [
    { id: 'apps', label: 'التطبيقات', tip: 'كل التطبيقات', icon: 'i-lucide-layout-grid', to: '/apps', active: false },
    { id: 'settings', label: 'الإعدادات', icon: 'i-lucide-settings', to: '/settings', active: true },
    { id: 'help', label: 'المساعدة', tip: 'مركز المساعدة', icon: 'i-lucide-circle-help', to: '/help', active: false },
  ]
  const render = (props: Record<string, unknown> = {}) =>
    renderShared(file('ShellFooterBar'), { label: 'اختصارات عامة', tools, ...props }, {}, { stubs: { ...stubs, NuxtLink: passthrough('a') } })

  it('is a named group of the tools in the order given, each with its name as a caption under the icon', async () => {
    const html = await render()
    expect(html).toContain('aria-label="اختصارات عامة"')
    expect([...html.matchAll(/data-testid="footer-(tool-\w+)"/g)].map(match => match[1])).toEqual(['tool-apps', 'tool-settings', 'tool-help'])
    expect(html).toContain('aria-label="كل التطبيقات"')
    expect([...html.matchAll(/data-slot="caption"[^>]*>([^<]+)</g)].map(match => match[1])).toEqual(['التطبيقات', 'الإعدادات', 'المساعدة'])
  })

  it('makes every tool a link, the open page marked', async () => {
    const html = await render()
    expect(html).toContain('to="/settings"')
    expect(html).toContain('to="/help"')
    expect(html).not.toContain('<button')
    expect(html.match(/aria-current="page"/g)).toHaveLength(1)
  })

  it('names a link by its tip, and shows the tooltips only in the icon strip', async () => {
    const withTips = (collapsed: boolean) => ({ stubs: { ...stubs, NuxtLink: passthrough('a'), UTooltip: tooltipStub, ShellTip: loadShared(resolve(import.meta.dirname, '../ShellTip.vue'), tipOptions(collapsed)) } }) as never
    const renderTips = (collapsed: boolean) => renderShared(file('ShellFooterBar'), { label: 'اختصارات عامة', tools }, {}, withTips(collapsed))
    expect(await renderTips(false)).not.toContain('role="tooltip"')
    const strip = await renderTips(true)
    expect(strip.match(/role="tooltip"/g)).toHaveLength(3)
    expect(strip).toContain('>مركز المساعدة</span>')
  })

  it('has no expand button and no vertical list, and prefixes the test ids for the drawer copy', async () => {
    const html = await render({ testIdPrefix: 'mobile-' })
    expect(html).toContain('data-testid="mobile-footer-tool-apps"')
    expect(html).not.toContain('footer-toggle')
    expect(html).not.toContain('footer-list')
    expect(html).not.toContain('aria-expanded')
  })
})

describe('ShellTabBar', () => {
  const items = [
    { id: 'home', label: 'يومي', icon: 'i-lucide-house', to: '/', active: true },
    { id: 'more', label: 'المزيد', icon: 'i-lucide-layout-grid', active: false, testId: 'mobile-navigation-trigger' },
  ]
  const render = (extra: Record<string, unknown> = {}) => renderShared(file('ShellTabBar'), { items, label: 'التنقل السريع', ...extra })

  it('renders link tabs and a button tab, the open one with aria-current', async () => {
    const html = await render()
    expect(html).toContain('aria-label="التنقل السريع"')
    expect(html).toContain('aria-current="page"')
    expect(html).toContain('<button')
    expect(html).toContain('data-testid="mobile-navigation-trigger"')
  })

  it('disables the button tab until hydration', async () => {
    expect(await render({ disabled: true })).toMatch(/<button[^>]*disabled/)
  })
})

describe('ShellSlideOver', () => {
  const render = (extra: Record<string, unknown> = {}) => renderShared(file('ShellSlideOver'), { open: true, id: 'slide-over-tasks', title: 'مهامي', closeLabel: 'إغلاق', ...extra }, { default: () => Vue.h('p', 'جسم') }, { modules: { '../../composables/useEscapeBack': { overlayOwnsEscape: () => false } } })
  afterEach(() => vi.unstubAllGlobals())

  it('is a non-modal dialog named by its title, with the body and a close button', async () => {
    const html = await render()
    expect(html).toContain('role="dialog"')
    expect(html).toContain('aria-modal="false"')
    expect(html).toContain('aria-label="مهامي"')
    expect(html).toContain('<h2 class="liwan-slideover-title">مهامي</h2>')
    expect(html).toMatch(/\bdata-dismissable-layer(?:="")?(?=[\s>])/)
    expect(html).toContain('جسم')
    expect(html).toContain('aria-label="إغلاق"')
  })

  it('links to the full page only when it has one', async () => {
    expect(await render({ allTo: '/my-tasks', allLabel: 'افتح الكل' })).toContain('افتح الكل')
    expect(await render()).not.toContain('liwan-slideover-all')
  })

  it('is hidden, not removed, while closed', async () => {
    expect(await render({ open: false })).toContain('display:none')
  })

  it('renders a docked panel with compact header actions and without data-dismissable-layer', async () => {
    const html = await render({ docked: true, id: 'slide-over-assistant', title: 'مساعد ليوان', allTo: '/ai', allLabel: 'افتح الصفحة الكاملة' })
    expect(html).toContain('class="liwan-dock-panel liwan-print-hide"')
    expect(html).toContain('data-docked="true"')
    expect(html).not.toContain('data-dismissable-layer')
    expect(html).toContain('class="liwan-dock-head"')
    expect(html).toContain('<h2 class="liwan-dock-title">مساعد ليوان</h2>')
    expect(html).toContain('class="liwan-dock-action"')
    expect(html).toContain('data-testid="slide-over-assistant-all"')
    expect(html).toContain('aria-label="افتح الصفحة الكاملة"')
    expect(html).toContain('i-lucide-maximize-2')
    expect(html).toContain('data-testid="slide-over-assistant-close"')
    expect(html).toContain('class="liwan-dock-body"')
    expect(html).not.toContain('liwan-slideover-head')
    expect(html).not.toContain('liwan-slideover-all')
  })

  it('closes a docked panel on Escape keydown', async () => {
    vi.stubGlobal('document', {})
    let onKeydown: ((event: KeyboardEvent) => void) | undefined
    const onClose = vi.fn()
    const SlideOver = loadShared(file('ShellSlideOver'), {
      modules: {
        '@vueuse/core': {
          onClickOutside: () => {},
          useEventListener: (_target: unknown, event: string, handler: (event: KeyboardEvent) => void) => {
            if (event === 'keydown') onKeydown = handler
          },
        },
        '../../composables/useEscapeBack': { overlayOwnsEscape: () => false },
      },
    })
    const app = Vue.createSSRApp({ render: () => Vue.h(SlideOver, { open: true, docked: true, id: 'slide-over-assistant', title: 'مساعد ليوان', closeLabel: 'إغلاق', onClose }) })
    app.component('UIcon', passthrough('span'))
    app.component('NuxtLink', passthrough('a'))
    await renderToString(app)
    expect(onKeydown).toBeTypeOf('function')
    const stopPropagation = vi.fn()
    onKeydown!({ key: 'Escape', defaultPrevented: false, isComposing: false, keyCode: 27, stopPropagation } as unknown as KeyboardEvent)
    expect(onClose).toHaveBeenCalledOnce()
    expect(stopPropagation).toHaveBeenCalledOnce()
  })
})

describe('useSidebarCollapsed', () => {
  afterEach(() => vi.unstubAllGlobals())

  async function mountCollapsed(options: { width: number; hydrated: Vue.Ref<boolean>; dockOpen?: Vue.Ref<boolean>; drawer?: boolean }) {
    vi.stubGlobal('useHydrated', () => options.hydrated)
    let collapsed: Vue.ComputedRef<boolean> | null = null
    const Child = Vue.defineComponent({ setup() { collapsed = useSidebarCollapsed(); return () => Vue.h('span') } })
    const Parent = Vue.defineComponent({
      setup() {
        if (options.drawer) Vue.provide(SIDEBAR_DRAWER, true)
        if (options.dockOpen) Vue.provide(SIDEBAR_DOCK_COLLAPSED, Vue.computed(() => options.dockOpen!.value))
        return () => Vue.h(Child)
      },
    })
    const app = Vue.createSSRApp(Parent)
    VueUse.provideSSRWidth(options.width, app)
    await renderToString(app)
    return collapsed!
  }

  it('collapses on desktop when SIDEBAR_DOCK_COLLAPSED is true only after hydration', async () => {
    const hydrated = Vue.ref(false)
    const dockOpen = Vue.ref(true)
    const collapsed = await mountCollapsed({ width: 1280, hydrated, dockOpen })
    expect(collapsed.value).toBe(false)
    hydrated.value = true
    expect(collapsed.value).toBe(true)
    dockOpen.value = false
    expect(collapsed.value).toBe(false)
  })

  it('stays expanded inside a drawer even when SIDEBAR_DOCK_COLLAPSED is true', async () => {
    const collapsed = await mountCollapsed({ width: 1280, hydrated: Vue.ref(true), dockOpen: Vue.ref(true), drawer: true })
    expect(collapsed.value).toBe(false)
  })
})

describe('ShellToolButton', () => {
  const render = (props: Record<string, unknown>) => renderShared(file('ShellToolButton'), { icon: 'i-lucide-bell', label: 'الإشعارات', ...props }, {}, countModule)

  it('puts the count in the badge and in the accessible name', async () => {
    const html = await render({ badge: 3 })
    expect(html).toContain('aria-label="الإشعارات (3)"')
    expect(html).toContain('>3<')
  })

  it('draws a dot without a number, and nothing for zero', async () => {
    expect(await render({ badge: 'dot' })).toContain('data-dot="true"')
    expect(await render({ badge: 0 })).not.toContain('liwan-tool-badge')
  })

  it('reports the open panel through aria-expanded and aria-controls', async () => {
    const html = await render({ controls: 'slide-over-notifications', open: true })
    expect(html).toContain('aria-expanded="true"')
    expect(html).toContain('aria-controls="slide-over-notifications"')
  })
})

describe('ShellSidebar motion', () => {
  const render = (props: Record<string, unknown>, slots: Record<string, () => unknown>) => renderShared(file('ShellSidebar'), { label: 'التنقل', homeTo: '/', brandName: 'ليوان', ...props }, { default: () => Vue.h('p', 'صفوف'), ...slots }, {
    stubs: { NuxtLink: passthrough('a'), ShellTip: slotOnly },
    modules: {
      '../shared/layout/BrandWordmark.vue': { __esModule: true, default: passthrough('span') },
      '../../composables/useSidebarCollapsed': { SIDEBAR_DRAWER: Symbol('drawer') },
    },
  })

  it('keys the body on the mode so switching it swaps the body and never the sidebar', async () => {
    const global = await render({ mode: 'global' }, {})
    const app = await render({ mode: 'app' }, {})
    expect(global).toContain('class="liwan-side-swap" data-mode="global"')
    expect(app).toContain('class="liwan-side-swap" data-mode="app"')
    expect(global).toContain('صفوف')
  })

  it('draws the core icon row in both modes, between the organisation and the body', async () => {
    for (const mode of ['global', 'app']) {
      const html = await render({ mode }, { org: () => Vue.h('div', 'المنشأة'), core: () => Vue.h('div', { class: 'row' }, 'الأيقونات') })
      expect(html.indexOf('المنشأة')).toBeLessThan(html.indexOf('الأيقونات'))
      expect(html.indexOf('الأيقونات')).toBeLessThan(html.indexOf('liwan-side-body'))
    }
    expect(await render({}, {})).not.toContain('الأيقونات')
  })

  it('leaves the brand and the core row out of the phone drawer, which carries the tab bar instead, and keeps the organisation and the footer', async () => {
    const slots = { org: () => Vue.h('div', 'المنشأة'), core: () => Vue.h('div', 'الأيقونات'), footer: () => Vue.h('div', 'التذييل') }
    const drawer = await render({ surface: 'drawer' }, slots)
    expect(drawer).not.toContain('liwan-side-brand')
    expect(drawer).not.toContain('الأيقونات')
    expect(drawer).toContain('المنشأة')
    expect(drawer).toContain('liwan-side-footer')
    const column = await render({ surface: 'sidebar' }, slots)
    expect(column).toContain('liwan-side-brand')
    expect(column).toContain('الأيقونات')
  })

  it('wraps the list in the scroller that carries the edge cue, with no cue while nothing is hidden', async () => {
    const html = await render({}, {})
    expect(html).toContain('liwan-side-scroll')
    expect(html).not.toContain('liwan-side-more')
    expect(html).not.toContain('data-hidden-')
  })

  it('keeps the brand and the organisation card at the top in either mode, never swapped with the body', async () => {
    for (const mode of ['global', 'app']) {
      const html = await render({ mode }, { org: () => Vue.h('div', 'المنشأة') })
      expect(html.indexOf('liwan-side-brand')).toBeLessThan(html.indexOf('المنشأة'))
      expect(html.indexOf('المنشأة')).toBeLessThan(html.indexOf('liwan-side-swap'))
    }
  })
})

describe('ShellPanelStatus', () => {
  const render = (props: Record<string, unknown>) => renderShared(file('ShellPanelStatus'), { message: 'جارٍ التحميل', ...props })

  it('loads as placeholder rows shaped like panel rows, keeping the message for assistive technology', async () => {
    const html = await render({ kind: 'loading' })
    expect(html).toContain('liwan-panel-loading')
    expect(html.match(/data-slot="sadu-loader"/g)).toHaveLength(1)
    expect(html.match(/role="status"/g)).toHaveLength(1)
    expect(html.match(/liwan-panel-loading-row/g)).toHaveLength(4)
    expect(html).toContain('aria-busy="true"')
    expect(html).toContain('<span class="sr-only">جارٍ التحميل</span>')
  })

  it('keeps empty and error as one centred line', async () => {
    expect(await render({ kind: 'empty', message: 'لا شيء' })).toContain('liwan-panel-empty')
    expect(await render({ kind: 'error', message: 'تعذر', retryLabel: 'أعد' })).toContain('role="alert"')
  })
})
