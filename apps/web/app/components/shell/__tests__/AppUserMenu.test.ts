import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const file = resolve(import.meta.dirname, '../AppUserMenu.vue')

const messages: Record<string, string> = {
  'nav.userMenu.accountServices': 'حسابي وخدماتي',
  'nav.userMenu.security': 'الأمان وكلمة المرور',
  'nav.userMenu.feedback': 'طلب دعم فني',
  'nav.logout': 'تسجيل الخروج',
}

type Item = { label?: string; to?: string; icon?: string }

/** Mounts the menu with a stand-in dropdown that keeps the items it was given, and returns them. */
function menuItems(configured: boolean, demo = false): Item[] {
  let received: Item[][] = []
  const UDropdownMenu = Vue.defineComponent({
    inheritAttrs: false,
    props: { items: { type: Array, default: () => [] } },
    setup: (props, { slots }) => () => {
      received = props.items as Item[][]
      return Vue.h('div', slots.default?.())
    },
  })
  const stubs = { ...DEFAULT_STUBS, UDropdownMenu, SharedSegmentedControl: Vue.defineComponent({ setup: () => () => Vue.h('i') }) }
  const unused = () => ({})
  const modules = {
    '@tanstack/vue-query': { useQuery: () => ({ data: Vue.ref(undefined) }) },
    '@/composables/useAppearance': { useAppearance: () => ({ mode: Vue.ref('light'), fontSize: Vue.ref('medium'), setMode: unused, setFontSize: unused }) },
    '@/utils/appearance': {},
    '@/composables/useLocaleChoice': { useLocaleChoice: () => ({ languages: [], choose: unused }) },
    '@/composables/useSignOut': { useSignOut: () => async () => true },
    '@/composables/nav/personalModel': { personalEntries: () => [], personalAction: () => null },
    '@/composables/useHelpdeskRequest': { useHelpdeskRequest: () => ({ configured: Vue.ref(configured) }) },
  }
  const globals = {
    useMe: () => ({ me: Vue.ref({ name: 'سارة', capabilities: ['settings.branding.manage', 'access.roles.manage'], platform: { is_demo: demo }, roles: [], company: { id: 1 }, id: 2 }) }),
    useApi: () => ({ $api: unused }),
    useBus: () => ({ connected: Vue.ref(true) }),
    useToast: () => ({ add: unused }),
  }
  const Component = loadShared(file, { messages, stubs, modules, globals })
  const app = hostRenderer.createApp(Component)
  for (const [name, component] of Object.entries(stubs)) app.component(name, component)
  app.mount(createHostNode())
  return received.flat()
}

describe('AppUserMenu feedback row', () => {
  it('leaves identity administration out of the demo menu and keeps account and logout', () => {
    const items = menuItems(false, true)
    expect(items.some(item => item.to === '/account/settings')).toBe(false)
    expect(items.some(item => item.to === '/account')).toBe(true)
    expect(items.some(item => item.label === 'تسجيل الخروج')).toBe(true)
  })

  it('offers the feedback page right after security while the product has a desk', () => {
    const items = menuItems(true)
    const labels = items.map(item => item.label)
    expect(items.find(item => item.to === '/account/feedback')).toMatchObject({ label: 'طلب دعم فني', icon: 'i-lucide-message-square-text' })
    expect(labels.indexOf('طلب دعم فني')).toBe(labels.indexOf('الأمان وكلمة المرور') + 1)
  })

  it('leaves the row out when no desk is configured, and keeps the rest', () => {
    const items = menuItems(false)
    expect(items.some(item => item.to === '/account/feedback')).toBe(false)
    expect(items.map(item => item.to)).toEqual(expect.arrayContaining(['/account', '/account/settings']))
  })
})
