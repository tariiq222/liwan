import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as settingsSections from '../../../composables/nav/settingsSections'
import * as shellModules from '../../../composables/nav/shellModules'
import type { AccessIdentity } from '../../../utils/accessPolicy'

const mobileNavFile = resolve(import.meta.dirname, '../SettingsMobileNav.vue')

interface StubMenuItem {
  type?: string
  label?: string
  icon?: string
  to?: string | { path?: string; hash?: string; query?: Record<string, string> }
  active?: boolean
  'aria-current'?: string
  'data-testid'?: string
}

function formatTarget(to: StubMenuItem['to']): string | undefined {
  if (!to) return undefined
  if (typeof to === 'string') return to
  const query = to.query ? `?${new URLSearchParams(to.query).toString()}` : ''
  return `${to.path ?? ''}${query}${to.hash ?? ''}`
}

const UDropdownMenuStub = Vue.defineComponent({
  inheritAttrs: false,
  props: {
    items: { type: Array as Vue.PropType<StubMenuItem[][]>, default: () => [] },
    disabled: { type: Boolean, default: false },
  },
  setup(props, { slots }) {
    return () => Vue.h('div', { 'data-stub': 'dropdown-menu', 'data-disabled': props.disabled ? 'true' : undefined }, [
      slots.default?.(),
      Vue.h(
        'div',
        { role: 'menu' },
        props.items.map((group, groupIndex) =>
          Vue.h(
            'div',
            { role: 'group', 'data-group-index': String(groupIndex) },
            group.map((item) => {
              if (item.type === 'label') {
                return Vue.h('div', { 'data-menu-label': 'true' }, item.label)
              }
              return Vue.h(
                'a',
                {
                  href: formatTarget(item.to),
                  'data-testid': item['data-testid'],
                  'data-active': item.active ? 'true' : undefined,
                  'data-icon': item.icon,
                  'aria-current': item['aria-current'],
                },
                [
                  item.label,
                  slots['item-trailing']?.({ item, active: Boolean(item.active) }),
                ],
              )
            }),
          ),
        ),
      ),
    ])
  },
})

const SettingsSearchStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { identity: { type: Object, default: undefined } },
  emits: ['navigate'],
  setup(_, { attrs }) {
    return () => Vue.h('div', { ...attrs, 'data-testid': 'settings-search' }, 'search')
  },
})

function renderMobileNav(options: {
  identity: AccessIdentity
  path: string
  hydrated?: boolean
}) {
  return renderShared(
    mobileNavFile,
    { identity: options.identity },
    {},
    {
      hydrated: options.hydrated ?? true,
      stubs: { ...DEFAULT_STUBS, UDropdownMenu: UDropdownMenuStub },
      globals: {
        useRoute: () => ({ path: options.path, hash: '' }),
      },
      modules: {
        '@/composables/nav/settingsSections': settingsSections,
        '@/composables/nav/shellModules': shellModules,
        '@/components/settings/SettingsSearch.vue': { __esModule: true, default: SettingsSearchStub },
      },
    },
  )
}

const adminIdentity: AccessIdentity = {
  role: 'admin',
  is_root_company: true,
  capabilities: [
    'settings.company.read',
    'settings.branding.manage',
    'access.users.read',
    'settings.maintenance.manage',
    'integrations.read',
    'pmo.settings.manage',
    'hr.leave.config',
    'hr.payroll.read',
    'crm.settings.read',
    'sales.settings.manage',
  ],
}

describe('SettingsMobileNav', () => {
  it('renders a compact 44px domain switcher with Platform and Apps groups plus a mobile search toggle', async () => {
    const html = await renderMobileNav({ identity: adminIdentity, path: '/settings/company' })
    expect(html).toContain('data-testid="settings-mobile-nav"')
    expect(html).not.toContain('overflow-x-auto')

    // Primary domain trigger and search toggle both carry true 44px touch targets.
    expect(html).toMatch(/<button[^>]*color="neutral"[^>]*variant="outline"[^>]*icon="i-lucide-building-2"[^>]*label="settings\.domains\.company\.title"[^>]*trailing-icon="i-lucide-chevron-down"[^>]*data-testid="settings-mobile-page-trigger"[^>]*min-h-\[44px\] w-full justify-between/)
    expect(html).toMatch(/<button[^>]*icon="i-lucide-search"[^>]*data-testid="settings-mobile-search-trigger"[^>]*min-h-\[44px\] min-w-\[44px\]/)

    // Group 0 holds platform domains in order under the Platform group label.
    const group0Match = html.match(/data-group-index="0">([\s\S]*?)<\/div><div role="group" data-group-index="1">/)
    expect(group0Match).toBeTruthy()
    const group0 = group0Match![1]!
    expect(group0).toContain('<div data-menu-label="true">settings.domains.groups.platform</div>')
    const platformOrder = [
      'settings-mobile-nav-company',
      'settings-mobile-nav-team',
      'settings-mobile-nav-messaging',
      'settings-mobile-nav-integrations',
      'settings-mobile-nav-system',
    ].map(id => group0.indexOf(`data-testid="${id}"`))
    expect(platformOrder.every(index => index >= 0)).toBe(true)
    expect(platformOrder).toEqual([...platformOrder].sort((a, b) => a - b))
    expect(group0).not.toContain('settings-mobile-nav-billing')

    // Group 1 holds app domains under the Apps group label.
    const group1Match = html.match(/data-group-index="1">([\s\S]*?)<\/div><\/div><\/div><\/div>/)
    expect(group1Match).toBeTruthy()
    const group1 = group1Match![1]!
    expect(group1).toContain('<div data-menu-label="true">settings.domains.groups.apps</div>')
    expect(group1).toContain('data-testid="settings-mobile-nav-hr"')
    expect(group1).toContain('data-testid="settings-mobile-nav-sales-customers"')
    expect(group1).toContain('data-testid="settings-mobile-nav-work-projects"')

    // Active domain is marked active with aria-current="page" and a check icon; inactive domains are not.
    expect(group0).toMatch(/href="\/settings\/company"[^>]*data-testid="settings-mobile-nav-company"[^>]*data-active="true"[^>]*aria-current="page"[^>]*>settings\.domains\.company\.title(<!--\[-->)?<span name="i-lucide-check"/)
    expect(html.match(/name="i-lucide-check"/g)).toHaveLength(1)
  })

  it('tracks active domain across moved and paired sub-routes and uses dynamic single-app titles', async () => {
    // Communications resolves to the messaging domain, not integrations.
    const commHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/integrations/communications' })
    expect(commHtml).toMatch(/label="settings\.domains\.messaging\.title"[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(commHtml).toMatch(/data-testid="settings-mobile-nav-messaging"[^>]*data-active="true"[^>]*aria-current="page"/)
    expect(commHtml).not.toMatch(/data-testid="settings-mobile-nav-integrations"[^>]*data-active="true"/)

    // /settings/apps/sales lights sales-customers when both crm and sales are visible.
    const pairedHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/apps/sales' })
    expect(pairedHtml).toMatch(/label="settings\.domains\.sales-customers\.title"[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(pairedHtml).toMatch(/data-testid="settings-mobile-nav-sales-customers"[^>]*data-active="true"[^>]*aria-current="page"/)

    // When only one app of a paired domain is visible, its label uses that app's own title.
    const salesOnlyHtml = await renderMobileNav({
      identity: { role: 'manager', capabilities: ['sales.settings.manage'] },
      path: '/settings/apps/sales',
    })
    expect(salesOnlyHtml).toMatch(/label="sales\.title"[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(salesOnlyHtml).toMatch(/href="\/settings\/apps\/sales"[^>]*data-testid="settings-mobile-nav-sales-customers"[^>]*data-active="true"/)
    expect(salesOnlyHtml).not.toContain('settings.domains.groups.platform')
  })

  it('shows billing in Platform group only in SaaS builds and hides empty groups', async () => {
    const coreOnlyHtml = await renderMobileNav({
      identity: { role: 'manager', capabilities: ['settings.branding.manage'] },
      path: '/settings/company',
    })
    expect(coreOnlyHtml).toContain('data-testid="settings-mobile-nav-company"')
    expect(coreOnlyHtml).not.toContain('settings.domains.groups.apps')
    expect(coreOnlyHtml).not.toContain('settings-mobile-nav-billing')

    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const saasHtml = await renderMobileNav({
        identity: { role: 'admin', is_root_company: true, capabilities: ['settings.branding.manage'] },
        path: '/subscription/invoices',
      })
      expect(saasHtml).toContain('data-testid="settings-mobile-nav-billing"')
      expect(saasHtml).toMatch(/label="settings\.domains\.billing\.title"[^>]*data-testid="settings-mobile-page-trigger"/)
      expect(saasHtml).toMatch(/data-testid="settings-mobile-nav-billing"[^>]*data-active="true"/)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('disables triggers before hydration, toggles SettingsSearch on click, and renders nothing without visible domains', async () => {
    const ssrHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/company', hydrated: false })
    expect(ssrHtml).toMatch(/disabled[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(ssrHtml).toMatch(/disabled[^>]*data-testid="settings-mobile-search-trigger"/)

    const emptyHtml = await renderMobileNav({ identity: { role: 'employee', capabilities: ['pmo.tasks.read'] }, path: '/settings/company' })
    expect(emptyHtml).not.toContain('data-testid="settings-mobile-nav"')

    // Verify clicking the mobile search trigger reveals SettingsSearch.
    const component = loadShared(mobileNavFile, {
      hydrated: true,
      globals: { useRoute: () => ({ path: '/settings/company', hash: '' }) },
      modules: {
        '@/composables/nav/settingsSections': settingsSections,
        '@/composables/nav/shellModules': shellModules,
        '@/components/settings/SettingsSearch.vue': { __esModule: true, default: SettingsSearchStub },
      },
    })
    interface Node { tag: string; props: Record<string, unknown>; children: Node[]; parent: Node | null }
    const makeNode = (tag = 'root'): Node => ({ tag, props: {}, children: [], parent: null })
    const renderer = Vue.createRenderer<Node, Node>({
      createElement: tag => makeNode(tag),
      createText: text => makeNode(`#text:${text}`),
      createComment: () => makeNode('#comment'),
      setText: () => undefined,
      setElementText: (el, text) => { el.children = [makeNode(`#text:${text}`)] },
      patchProp: (el, key, _prev, next) => { el.props[key] = next },
      insert: (child, parent, anchor) => {
        if (child.parent) {
          const idx = child.parent.children.indexOf(child)
          if (idx >= 0) child.parent.children.splice(idx, 1)
        }
        child.parent = parent
        const idx = anchor ? parent.children.indexOf(anchor) : -1
        if (idx >= 0) parent.children.splice(idx, 0, child)
        else parent.children.push(child)
      },
      remove: (child) => {
        if (!child.parent) return
        const idx = child.parent.children.indexOf(child)
        if (idx >= 0) child.parent.children.splice(idx, 1)
        child.parent = null
      },
      parentNode: node => node.parent,
      nextSibling: (node) => {
        if (!node.parent) return null
        const idx = node.parent.children.indexOf(node)
        return idx >= 0 ? node.parent.children[idx + 1] ?? null : null
      },
    })
    const app = renderer.createApp({ render: () => Vue.h(component, { identity: adminIdentity }) })
    for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, UDropdownMenu: UDropdownMenuStub })) app.component(name, stub)
    const root = makeNode()
    app.mount(root)
    const find = (testId: string, node: Node = root): Node | undefined =>
      node.props['data-testid'] === testId ? node : node.children.map(child => find(testId, child)).find(Boolean)
    expect(find('settings-search')).toBeUndefined()
    const trigger = find('settings-mobile-search-trigger')!
    expect(trigger).toBeDefined()
    ;(trigger.props.onClick as () => void)()
    await Vue.nextTick()
    expect(find('settings-search')).toBeDefined()
    app.unmount()
  })
})
