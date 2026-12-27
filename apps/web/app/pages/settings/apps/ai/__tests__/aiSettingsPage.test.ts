import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../../../composables/useApi'
import { visibleSettingsPages } from '../../../../../composables/nav/shellModules'
import manifest from '../../../../../modules/ai/manifest'

const file = resolve(import.meta.dirname, '../index.vue')
const box = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, [slots.actions?.(), slots.default?.()]) })
const card = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup: () => () => Vue.h('div', { 'data-card': name }) })
const RouteTabs = Vue.defineComponent({
  inheritAttrs: false,
  props: { items: { type: Array, required: true }, ariaLabel: { type: String, default: '' } },
  setup: (props) => () => Vue.h('nav', {
    'data-testid': 'ai-tabs',
    'data-aria-label': props.ariaLabel,
    'data-tabs': (props.items as Array<{ key: string; active: boolean }>).map(item => `${item.key}:${item.active}`).join(','),
  }),
})

const GROUPS = manifest.settings?.groups ?? []

function render({ activeTab = 'agents', tenantForbidden = false, canUse = true, aiEnabled = true } = {}) {
  const settingsData = tenantForbidden ? null : { revision: 1 }
  const settingsError = tenantForbidden ? new ApiError(403, 'forbidden', 'branch') : null
  const tabItems = GROUPS.map(group => ({ key: `settings-tab-${group.id}`, label: group.labelKey, to: { query: { tab: group.id } }, active: group.id === activeTab }))
  const inTab = (partId: string) => {
    const group = GROUPS.find(candidate => candidate.parts.includes(partId))
    return !group || group.id === activeTab
  }
  const modules: Record<string, unknown> = {
    '@/components/ai/settings/AiAgentCard.vue': { __esModule: true, default: card('agent') },
    '@/components/ai/settings/AiCompanyMemoryCard.vue': { __esModule: true, default: card('memory') },
    '@/components/ai/settings/AiKnowledgeCard.vue': { __esModule: true, default: card('knowledge') },
    '@/components/ai/settings/AiKeyCard.vue': { __esModule: true, default: card('key') },
    '@/components/ai/settings/AiPolicyCard.vue': { __esModule: true, default: card('policy') },
    '@/components/ai/settings/AiProviderCard.vue': { __esModule: true, default: card('provider') },
    '@/components/ai/settings/AiConsentCard.vue': { __esModule: true, default: card('consent') },
    '@/components/ai/settings/AiRetentionCard.vue': { __esModule: true, default: card('retention') },
    '@/components/ai/settings/AiUsageCard.vue': { __esModule: true, default: card('usage') },
    '@/composables/ai/useAiSettings': {
      useAiSettings: () => ({ data: Vue.ref(settingsData), isLoading: Vue.ref(false), error: Vue.ref(settingsError), refetch: vi.fn() }),
      useAiTenantConfig: () => ({ data: Vue.ref({}), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useAiMonitoring: () => ({ data: Vue.ref({}) }),
      useAiAgentSettings: () => ({ data: Vue.ref({ items: [{ key: 'pmo' }] }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
    },
    '@/composables/useAdminRoles': {
      useAdminRoles: () => ({ data: Vue.ref({ items: [] }) }),
    },
    '@/composables/useApi': { ApiError },
  }
  return renderShared(file, {}, {}, {
    stubs: {
      ...DEFAULT_STUBS,
      SharedSettingsPage: box('main'),
      SharedPageHeader: box('header'),
      SharedPageState: box('div'),
      SharedEmptyState: box('div'),
      SharedForbiddenState: Vue.defineComponent({ inheritAttrs: false, setup: () => () => Vue.h('div', { 'data-testid': 'forbidden-state' }) }),
      SharedRouteTabs: RouteTabs,
      UButton: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('a', attrs) }),
    },
    globals: {
      useAccess: () => ({ can: (key: string) => key !== 'ai.use' || canUse }),
      useRuntimeConfig: () => ({ public: { aiEnabled } }),
      useSettingsDomain: () => ({
        title: Vue.computed(() => 'settings.domains.ai.title'),
        description: Vue.computed(() => 'settings.domains.ai.description'),
      }),
      useSettingsPage: () => ({
        parts: Vue.ref(manifest.settings!.parts),
        shows: () => true,
        tabItems: Vue.ref(tabItems),
        inTab,
      }),
    },
    modules,
  })
}

describe('the AI settings manifest and page', () => {
  it('preserves opensReadOnly, all seven part IDs and defines three calm groups ending in settings', () => {
    expect(manifest.settings?.opensReadOnly).toBe(true)
    expect(manifest.settings?.parts.map(part => part.id)).toEqual(['provider', 'consent', 'retention', 'agents', 'knowledge', 'memory', 'usage'])
    expect(manifest.settings?.groups).toEqual([
      { id: 'agents', labelKey: 'settings.domains.ai.tabs.agents', parts: ['agents', 'knowledge', 'memory'] },
      { id: 'usage', labelKey: 'settings.domains.ai.tabs.usage', parts: ['usage'] },
      { id: 'settings', labelKey: 'settings.domains.ai.tabs.settings', parts: ['provider', 'consent', 'retention'] },
    ])
  })

  it('renders the three v-show tab panels and keeps setup and help header actions', async () => {
    const html = await render({ activeTab: 'agents' })
    expect(html).toContain('data-testid="ai-setup-open"')
    expect(html).toContain('data-testid="ai-help-open"')
    expect(html).toContain('data-tabs="settings-tab-agents:true,settings-tab-usage:false,settings-tab-settings:false"')
    expect(html).toContain('data-testid="settings-panel-agents">')
    expect(html).toContain('data-testid="settings-panel-usage" style="display:none;"')
    expect(html).toContain('data-testid="settings-panel-settings" style="display:none;"')
    for (const name of ['policy', 'agent', 'knowledge', 'memory', 'usage', 'provider', 'key', 'consent', 'retention']) {
      expect(html).toContain(`data-card="${name}"`)
    }
  })

  it.each([{ canUse: false }, { aiEnabled: false }])('hides assistant setup and help actions when unavailable: %j', async (options) => {
    const html = await render(options)
    expect(html).not.toContain('data-testid="ai-setup-open"')
    expect(html).not.toContain('data-testid="ai-help-open"')
  })

  it('switches visible tab cleanly to settings while keeping earlier panels mounted', async () => {
    const html = await render({ activeTab: 'settings' })
    expect(html).toContain('data-testid="settings-panel-agents" style="display:none;"')
    expect(html).toContain('data-testid="settings-panel-usage" style="display:none;"')
    expect(html).toContain('data-testid="settings-panel-settings">')
  })

  it('keeps company memory visible to a branch manager when tenant-wide settings return 403', async () => {
    const html = await render({ activeTab: 'agents', tenantForbidden: true })
    expect(html).toContain('data-card="memory"')
    expect(html).not.toContain('data-card="provider"')
    expect(html).not.toContain('data-card="policy"')
    expect(html).toContain('data-testid="forbidden-state"')
  })
})


it('offers knowledge settings only while the tenant can read ai.knowledge', () => {
  const identity = { capabilities: ['ai.settings.manage'], modules: ['liwan_ai'], platform: { readable_features: ['ai.enabled'], writable_features: ['ai.enabled'] } }
  const parts = () => visibleSettingsPages(identity).find(entry => entry.page.id === 'ai')?.parts.map(part => part.id)
  expect(parts()).not.toContain('knowledge')
  identity.platform.readable_features.push('ai.knowledge')
  expect(parts()).toContain('knowledge')
})
