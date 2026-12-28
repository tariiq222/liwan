import { resolve } from 'node:path'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import { describe, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { HEALTHCARE_SETTINGS_SECTIONS } from '../../../../../components/healthcare/settingsFields'
import manifest from '../../../../../modules/healthcare/manifest'
import { useVisitedSettingsParts } from '../../../../../composables/settings/useVisitedSettingsParts'
import { isRootCompanySession } from '../../../../../utils/customerCapabilities'

const stub = (name: string, keys: string[] = []) => Vue.defineComponent({
  inheritAttrs: false,
  props: keys,
  setup: (props: Record<string, unknown>, { slots }) => () => Vue.h('div', { 'data-stub': [name, ...keys.map(key => `${key}=${props[key]}`)].join(' ') }, slots.default?.()),
})

async function render(options: { manages: boolean; tab: string }) {
  const parts = manifest.settings!.parts.filter(part => options.manages || part.id !== 'branch-access')
  const inTab = (id: string) => manifest.settings!.groups!.find(group => group.id === options.tab)!.parts.includes(id)
  const component = loadShared(resolve(import.meta.dirname, '../index.vue'), {
    globals: {
      useI18n: () => ({ t: String }),
      useAccess: () => ({ can: (capability: string) => options.manages || capability !== 'healthcare.settings.manage' }),
      useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 3 }, is_root_company: false }) }),
      useSettingsDomain: () => ({ title: Vue.ref(''), description: Vue.ref(''), icon: Vue.ref('') }),
      useSettingsPage: () => ({ parts: Vue.ref(parts), tabItems: Vue.ref([]), inTab, shows: (id: string) => parts.some(part => part.id === id) }),
    },
    modules: {
      '@/components/access/branches/BranchStrictCard.vue': { __esModule: true, default: stub('switch', ['scope', 'path', 'canEdit']) },
      '@/components/healthcare/SettingsForm.vue': { __esModule: true, default: stub('form', ['section', 'canEdit', 'inRootCompany']) },
      '@/components/healthcare/settingsFields': { HEALTHCARE_SETTINGS_SECTIONS },
      '@/composables/healthcare/useHealthcareSettings': { useHealthcareSettings: () => ({ data: Vue.ref({}), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) },
      '@/composables/settings/useVisitedSettingsParts': { useVisitedSettingsParts },
      '@/utils/customerCapabilities': { isRootCompanySession },
    },
  })
  const app = Vue.createSSRApp(component)
  for (const name of ['SharedSettingsPage', 'SharedPageHeader', 'SharedForbiddenState', 'SharedRouteTabs', 'SharedPageState']) app.component(name, stub(name))
  return renderToString(app)
}

describe('healthcare settings page', () => {
  it('mounts the cards of the open tab, telling each whether it may edit and whether this is the root company', async () => {
    const html = await render({ manages: false, tab: 'file' })
    expect(html).toContain('form section=patient-file canEdit=false inRootCompany=false')
    expect(html).toContain('form section=confidentiality')
    expect(html).not.toContain('section=encounters')
    expect(html).not.toContain('switch ')
  })

  it('puts both branch switches on their own routes for the settings manager', async () => {
    const html = await render({ manages: true, tab: 'settings' })
    expect(html).toContain('switch scope=healthcare path=/api/v1/healthcare/branch-strictness canEdit=true')
    expect(html).toContain('switch scope=healthcare_records path=/api/v1/healthcare/records/branch-strictness canEdit=true')
  })
})
