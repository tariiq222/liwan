import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { MeSchema } from '@liwan/contracts'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import type { ShellFooterTool, ShellNavigationLink } from '@liwan/ui/app/types/shell'
import { canReachPath } from '../../../utils/accessPolicy'

const file = resolve(import.meta.dirname, '../AppSidebar.vue')
const settings = { id: 'settings', labelKey: 'nav.settings', icon: 'i-lucide-settings', to: '/settings' }
const project = { id: 'projects', labelKey: 'nav.projects', icon: 'i-lucide-folder', to: '/projects' }
const empty = Vue.defineComponent({ setup: () => () => null })
const ShellSidebar = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('aside', [slots.org?.(), slots.core?.(), slots.default?.(), slots.footer?.()]) })
const ShellFooterBar = Vue.defineComponent({
  props: { tools: { type: Array, default: () => [] } },
  setup: props => () => Vue.h('footer', (props.tools as ShellFooterTool[]).map(tool => Vue.h('a', { href: tool.to, 'data-tool': tool.id }, tool.label))),
})
const ShellNavSection = Vue.defineComponent({
  props: { items: { type: Array, default: () => [] } },
  setup: props => () => Vue.h('nav', (props.items as ShellNavigationLink[]).map(item => Vue.h('a', { href: item.to }, item.label))),
})

async function sidebar(surface: 'sidebar' | 'drawer', isDemo: boolean) {
  const me = MeSchema.parse({
    id: 7, name: 'Visitor', login: 'visitor@example.test', email: 'visitor@example.test', lang: 'ar_001', tz: 'UTC', role: 'admin',
    capabilities: ['settings.branding.manage', 'access.roles.manage', 'pmo.projects.read'], home_capabilities: [],
    company: { id: 1, name: 'Sample' }, companies: [{ id: 1, name: 'Sample' }], home_company_id: 1,
    platform: { schema_version: 1, policy_revision: 1, is_demo: isDemo, demo_expires_at: isDemo ? '2026-12-30T10:00:00Z' : null, state: 'active', valid_until: null, read_only: false, readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] },
  })
  return renderShared(file, { surface }, {}, {
    globals: { useMe: () => ({ me: Vue.ref(me) }), useBranding: () => ({ branding: Vue.ref({ name: 'Sample' }) }), useToast: () => ({ add: () => {} }) },
    modules: {
      '@/utils/accessPolicy': { canReachPath },
      '@/composables/useSwitchCompany': { useSwitchCompany: () => async () => {} },
      '@/utils/companySwitch': { companySwitching: Vue.ref(false) },
      '@/composables/useCoreApps': { useCoreApps: () => Vue.ref([]) },
      '@/composables/useAssistantSheet': { assistantSidebarView: () => null, useAssistantSheet: () => ({ onSurfacePage: Vue.ref(false), surface: Vue.ref(undefined) }) },
      '@/composables/useApplicationNavigation': { useApplicationNavigation: () => ({ item: Vue.ref(null), activeId: Vue.ref('home'), mode: Vue.ref('global') }) },
      '@/composables/useShellModel': { useShellModel: () => ({
        // A retained/injected shell projection may still contain the former privileged settings row.
        rail: Vue.ref({ utility: [settings], base: [], applications: [project] }), pinned: Vue.ref([project]), activeModule: Vue.ref('home'), homePath: Vue.ref('/'),
      }) },
      '@/components/settings/SettingsSearch.vue': { __esModule: true, default: empty },
    },
    stubs: { ...DEFAULT_STUBS, ShellSidebar, ShellFooterBar, ShellNavSection, ShellCoreApps: empty, ShellOrgCard: empty, ShellAppSwitcher: empty, ShellTip: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) }) },
  })
}

describe('AppSidebar settings destination', () => {
  it.each(['sidebar', 'drawer'] as const)('removes stale settings from the %s for a privileged demo profile', async surface => {
    const html = await sidebar(surface, true)
    expect(html).not.toContain('href="/settings"')
    expect(html).not.toContain('data-tool="settings"')
    expect(html).toContain('href="/help"')
    expect(html).toContain('href="/projects"')
  })
  it.each(['sidebar', 'drawer'] as const)('keeps authorized regular workspace settings in the %s', async surface => {
    expect(await sidebar(surface, false)).toContain('href="/settings"')
  })
})
