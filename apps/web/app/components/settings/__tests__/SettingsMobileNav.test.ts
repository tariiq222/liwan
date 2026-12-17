import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as routePath from '../../../utils/routePath'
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

function renderMobileNav(options: {
  identity: AccessIdentity
  path: string
  hash?: string
  activePart?: string | null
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
        useRoute: () => ({ path: options.path, hash: options.hash ?? '' }),
        useSettingsActivePart: () => Vue.ref(options.activePart ?? null),
      },
      modules: {
        '@/utils/routePath': routePath,
        '@/composables/nav/settingsSections': settingsSections,
        '@/composables/nav/shellModules': shellModules,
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
  ],
}

describe('SettingsMobileNav', () => {
  it('renders a compact single-row bar with grouped core and app settings dropdown items', async () => {
    const html = await renderMobileNav({ identity: adminIdentity, path: '/settings/company' })
    expect(html).toContain('data-testid="settings-mobile-nav"')
    expect(html).toContain('flex min-w-0 max-w-full items-center gap-2')
    expect(html).not.toContain('overflow-x-auto')

    // Primary trigger shows the active page icon, label, trailing chevron, and true 44px touch target.
    expect(html).toMatch(/<button[^>]*color="neutral"[^>]*variant="outline"[^>]*icon="i-lucide-building-2"[^>]*label="settings\.sections\.company\.title"[^>]*trailing-icon="i-lucide-chevron-down"[^>]*data-testid="settings-mobile-page-trigger"[^>]*min-h-\[44px\] w-full justify-between/)

    // Group 0 holds core platform settings without a group label.
    const group0Match = html.match(/data-group-index="0">([\s\S]*?)<\/div><div role="group" data-group-index="1">/)
    expect(group0Match).toBeTruthy()
    const group0 = group0Match![1]!
    expect(group0).not.toContain('data-menu-label="true"')
    const coreOrder = [
      'settings-mobile-nav-company',
      'settings-mobile-nav-team',
      'settings-mobile-nav-system',
      'settings-mobile-nav-integrations',
    ].map(id => group0.indexOf(`data-testid="${id}"`))
    expect(coreOrder.every(index => index >= 0)).toBe(true)
    expect(coreOrder).toEqual([...coreOrder].sort((a, b) => a - b))
    expect(group0).not.toContain('settings-mobile-nav-projects')
    expect(group0).not.toContain('settings-mobile-nav-hr')

    // Group 1 starts with the apps section label and lists per-application settings pages.
    const group1Match = html.match(/data-group-index="1">([\s\S]*?)<\/div><\/div><\/div><\/div>/)
    expect(group1Match).toBeTruthy()
    const group1 = group1Match![1]!
    expect(group1).toContain('<div data-menu-label="true">settings.sections.apps.title</div>')
    expect(group1).toContain('data-testid="settings-mobile-nav-projects"')
    expect(group1).toContain('href="/settings/apps/projects"')
    expect(group1).toContain('data-testid="settings-mobile-nav-hr"')
    expect(group1).toContain('href="/settings/apps/hr"')

    // Active page is marked active with aria-current="page" and a check icon; inactive pages are not.
    expect(group0).toMatch(/href="\/settings\/company"[^>]*data-testid="settings-mobile-nav-company"[^>]*data-active="true"[^>]*aria-current="page"[^>]*>settings\.sections\.company\.title(<!--\[-->)?<span name="i-lucide-check"/)
    expect(group0.match(/name="i-lucide-check"/g)).toHaveLength(1)
    expect(group1).not.toContain('name="i-lucide-check"')
    expect(group1).not.toContain('data-active="true"')
  })

  it('shows the in-page sections dropdown on the same row when the open page has two or more anchors', async () => {
    const html = await renderMobileNav({ identity: adminIdentity, path: '/settings/company', activePart: 'address' })
    expect(html).toMatch(/<button[^>]*color="neutral"[^>]*variant="outline"[^>]*icon="i-lucide-list"[^>]*label="settings\.sections\.company\.address"[^>]*trailing-icon="i-lucide-chevron-down"[^>]*data-testid="settings-mobile-anchors"[^>]*min-h-\[44px\][^>]*max-w-\[48%\] justify-between/)

    for (const part of ['profile', 'address', 'contact', 'tax', 'branding']) {
      expect(html).toContain(`data-testid="settings-mobile-anchor-${part}"`)
      expect(html).toContain(`href="/settings/company#${part}"`)
    }
    expect(html).toMatch(/href="\/settings\/company#address"[^>]*data-testid="settings-mobile-anchor-address"[^>]*data-active="true"[^>]*aria-current="location"[^>]*>settings\.sections\.company\.address(<!--\[-->)?<span name="i-lucide-check"/)
    expect(html).not.toMatch(/data-testid="settings-mobile-anchor-profile"[^>]*data-active="true"/)
    // Exactly two check icons across the whole bar: one on the active page, one on the active anchor.
    expect(html.match(/name="i-lucide-check"/g)).toHaveLength(2)
  })

  it('hides the in-page sections dropdown on tabbed app settings pages and nested sub-pages', async () => {
    const hrHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/apps/hr' })
    expect(hrHtml).toMatch(/label="nav\.hr"[^>]*trailing-icon="i-lucide-chevron-down"[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(hrHtml).toMatch(/href="\/settings\/apps\/hr"[^>]*data-testid="settings-mobile-nav-hr"[^>]*data-active="true"[^>]*aria-current="page"/)
    expect(hrHtml).not.toContain('data-testid="settings-mobile-anchors"')

    const teamSubHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/team/users' })
    expect(teamSubHtml).toMatch(/label="settings\.sections\.team\.title"[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(teamSubHtml).toMatch(/href="\/settings\/team"[^>]*data-testid="settings-mobile-nav-team"[^>]*data-active="true"[^>]*aria-current="page"/)
    expect(teamSubHtml).not.toContain('data-testid="settings-mobile-anchors"')
  })

  it('omits empty groups when an identity only sees core settings or only sees app settings', async () => {
    const coreOnlyHtml = await renderMobileNav({
      identity: { role: 'manager', capabilities: ['settings.company.read'] },
      path: '/settings/company',
    })
    expect(coreOnlyHtml).toContain('data-testid="settings-mobile-nav-company"')
    expect(coreOnlyHtml).not.toContain('settings.sections.apps.title')

    const appOnlyHtml = await renderMobileNav({
      identity: { role: 'manager', capabilities: ['hr.leave.config'] },
      path: '/settings/apps/hr',
    })
    expect(appOnlyHtml).toContain('<div data-menu-label="true">settings.sections.apps.title</div>')
    expect(appOnlyHtml).toContain('data-testid="settings-mobile-nav-hr"')
    expect(appOnlyHtml).not.toContain('data-group-index="1"')
  })

  it('disables dropdown triggers before hydration and renders nothing without visible settings pages', async () => {
    const ssrHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/company', hydrated: false })
    expect(ssrHtml).toMatch(/data-testid="settings-mobile-page-trigger"/)
    expect(ssrHtml).toMatch(/disabled[^>]*data-testid="settings-mobile-page-trigger"/)
    expect(ssrHtml).toMatch(/disabled[^>]*data-testid="settings-mobile-anchors"/)

    const emptyHtml = await renderMobileNav({ identity: { role: 'employee', capabilities: ['pmo.tasks.read'] }, path: '/settings/company' })
    expect(emptyHtml).not.toContain('data-testid="settings-mobile-nav"')
  })
})
