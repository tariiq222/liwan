import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const label = 'بحث في ليوان'

const UKbd = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('kbd', slots.default?.()) })
// Only the trigger (the default slot) is drawn; the palette stays closed.
const UModal = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => slots.default?.() })

// The palette's own collaborators; the closed trigger reads none of their results.
const modules = {
  '@/composables/nav/shellModules': {},
  '@/composables/useShellModel': { useShellModel: () => ({ identity: Vue.ref(null), rail: Vue.ref([]), pinned: Vue.ref([]), contextLinks: Vue.ref([]) }) },
  '@/composables/useApplicationNavigation': { useApplicationNavigation: () => ({ item: Vue.ref(null) }) },
  '@/composables/nav/paletteModel': {},
  '@/composables/nav/settingsScroll': {},
  '@/composables/useSettingsScrollSpy': { useSettingsActivePart: () => Vue.ref(null) },
  '@liwan/ui/app/composables/shortcuts/keymap': {},
  '@/composables/useAppSearch': { useAppSearch: () => [] },
  '@/composables/nav/paletteSearch': {},
  '@/composables/usePalette': { usePalette: () => ({ open: Vue.ref(false), view: Vue.ref('main'), term: Vue.ref('') }) },
  '@liwan/ui/app/composables/useNavigationFocus': {},
}

const globals = {
  useAppConfig: () => ({}),
  useAccess: () => ({ can: () => false }),
  useApi: () => ({ $api: () => undefined }),
  useRouter: () => ({ afterEach: () => () => {} }),
}

async function renderTrigger() {
  const html = await renderShared(resolve(import.meta.dirname, '../GlobalSearch.vue'), {}, {}, {
    modules, globals, messages: { 'nav.searchLiwan': label }, stubs: { ...DEFAULT_STUBS, UKbd, UModal },
  })
  return html.replace(/<!--.*?-->/g, '')
}

describe('GlobalSearch trigger', () => {
  it('takes its accessible name from one copy of the visible text', async () => {
    const html = await renderTrigger()
    expect(html).not.toContain('aria-label')
    expect(html.split(label)).toHaveLength(2)
  })

  it('hides the shortcut hint from assistive tech', async () => {
    expect(await renderTrigger()).toMatch(/<kbd[^>]*aria-hidden="true"[^>]*>⌘K<\/kbd>/)
  })
})
