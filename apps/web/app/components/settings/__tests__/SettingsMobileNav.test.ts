import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as routePath from '../../../utils/routePath'
import * as settingsSections from '../../../composables/nav/settingsSections'
import * as shellModules from '../../../composables/nav/shellModules'
import type { AccessIdentity } from '../../../utils/accessPolicy'

const mobileNavFile = resolve(import.meta.dirname, '../SettingsMobileNav.vue')

const NuxtLinkStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: [String, Object], required: true } },
  setup(props, { attrs, slots }) {
    const href = () => {
      if (typeof props.to === 'string') return props.to
      const target = props.to as { path?: string; hash?: string }
      return `${target.path ?? ''}${target.hash ?? ''}`
    }
    return () => Vue.h('a', { ...attrs, href: href() }, slots.default?.())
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
      stubs: { ...DEFAULT_STUBS, NuxtLink: NuxtLinkStub },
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
  it('renders core settings pills before app settings with active ink pill and zero horizontal overflow guards', async () => {
    const html = await renderMobileNav({ identity: adminIdentity, path: '/settings/company' })
    expect(html).toContain('data-testid="settings-mobile-nav"')
    expect(html).toContain('min-w-0 max-w-full')
    expect(html).toContain('overflow-x-auto')
    expect(html).toContain('whitespace-nowrap')
    expect(html).toContain('min-h-11')

    const order = [
      'settings-mobile-nav-company',
      'settings-mobile-nav-team',
      'settings-mobile-nav-system',
      'settings-mobile-nav-integrations',
      'settings-mobile-nav-projects',
      'settings-mobile-nav-hr',
    ].map(id => html.indexOf(`data-testid="${id}"`))
    expect(order.every(index => index >= 0)).toBe(true)
    expect(order).toEqual([...order].sort((a, b) => a - b))

    expect(html).toMatch(/aria-current="page"[^>]*data-testid="settings-mobile-nav-company"[^>]*bg-\(--liwan-ink\)[^>]*href="\/settings\/company"/)
    expect(html).toMatch(/data-testid="settings-mobile-nav-hr"[^>]*bg-default[^>]*ring-default[^>]*href="\/settings\/apps\/hr"/)
  })

  it('shows a second scrollable row of anchor chips for non-tabbed pages like Company', async () => {
    const html = await renderMobileNav({ identity: adminIdentity, path: '/settings/company', activePart: 'address' })
    expect(html).toContain('data-testid="settings-mobile-anchors"')
    expect(html).toContain('aria-label="app.sectionsNav"')
    for (const part of ['profile', 'address', 'contact', 'tax', 'branding']) {
      expect(html).toContain(`data-testid="settings-mobile-anchor-${part}"`)
      expect(html).toContain(`href="/settings/company#${part}"`)
    }
    expect(html).toMatch(/aria-current="location"[^>]*data-testid="settings-mobile-anchor-address"[^>]*href="\/settings\/company#address"/)
  })

  it('omits anchor chips on tabbed app settings pages (HR, Projects) and on nested sub-pages', async () => {
    const hrHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/apps/hr' })
    expect(hrHtml).toMatch(/aria-current="page"[^>]*data-testid="settings-mobile-nav-hr"[^>]*href="\/settings\/apps\/hr"/)
    expect(hrHtml).not.toContain('data-testid="settings-mobile-anchors"')

    const teamSubHtml = await renderMobileNav({ identity: adminIdentity, path: '/settings/team/users' })
    expect(teamSubHtml).toMatch(/aria-current="page"[^>]*data-testid="settings-mobile-nav-team"[^>]*href="\/settings\/team"/)
    expect(teamSubHtml).not.toContain('data-testid="settings-mobile-anchors"')
  })

  it('renders nothing when the identity has no visible settings pages', async () => {
    const html = await renderMobileNav({ identity: { role: 'employee', capabilities: ['pmo.tasks.read'] }, path: '/settings/company' })
    expect(html).not.toContain('data-testid="settings-mobile-nav"')
  })
})
