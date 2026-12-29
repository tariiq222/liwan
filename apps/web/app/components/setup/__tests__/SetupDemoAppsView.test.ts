import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as railPins from '../../../composables/nav/railPins'
import ar from '../../../../i18n/locales/ar/setup.json'
import en from '../../../../i18n/locales/en/setup.json'

const file = resolve(import.meta.dirname, '../SetupDemoAppsView.vue')
const applications = [
  { id: 'hr', labelKey: 'nav.hr', icon: 'i-lucide-users', to: '/hr' },
  { id: 'crm', labelKey: 'nav.crm', icon: 'i-lucide-contact', to: '/crm' },
]
const UCheckbox = Vue.defineComponent({
  props: { modelValue: Boolean, disabled: Boolean },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, type: 'checkbox', checked: props.modelValue, disabled: props.disabled, onChange: () => { if (!props.disabled) emit('update:modelValue', !props.modelValue) } }),
})
const stubs = {
  ...DEFAULT_STUBS, UCheckbox,
  SharedSubCard: Vue.defineComponent({ setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) }),
  SharedBrandWordmark: Vue.defineComponent({ setup: () => () => Vue.h('span', 'LiwanOS') }),
  ShellAppTile: Vue.defineComponent({ props: ['app', 'icon'], setup: props => () => Vue.h('span', { 'data-app': props.app, 'data-icon': props.icon }) }),
}
function options(translations = ar, hydrated = Vue.ref(true)) {
  return {
    messages: {
      ...Object.fromEntries(Object.entries(translations.setup.welcome).map(([key, value]) => [`setup.welcome.${key}`, value])),
      ...Object.fromEntries(Object.entries(translations.setup.demoApps).map(([key, value]) => [`setup.demoApps.${key}`, value])),
      'nav.hr': 'الموارد البشرية', 'nav.crm': 'إدارة العملاء',
    },
    stubs,
    globals: { useHydrated: () => hydrated },
    modules: { '@/composables/nav/railPins': railPins },
  }
}

describe('SetupDemoAppsView', () => {
  it.each([['Arabic', ar], ['English', en]] as const)('warns before app selection in %s without offering business setup', async (_locale, translations) => {
    const html = await renderShared(file, { applications, initialPins: [], timeRemaining: '23:45', canRequestQuote: true }, {}, options(translations))
    expect(html).toContain(translations.setup.demoApps.title)
    expect(html).toContain('23:45')
    expect(html).toContain('data-testid="setup-demo-quote"')
    expect(html).toContain('dir="ltr"')
    expect(html).toContain(translations.setup.welcome.demoTitle)
    expect(html).toContain(translations.setup.welcome.demoDescription)
    expect(html).toContain('role="alert"')
    expect(html.indexOf('setup-demo-notice')).toBeLessThan(html.indexOf('setup-demo-choices'))
    expect(html).toContain('data-icon="i-lucide-users"')
    expect(html).toContain('data-testid="setup-demo-all-apps"')
    expect(html).not.toContain('type="checkbox" checked')
    expect(html).not.toContain('setup.steps.company')
    expect(html).not.toContain('<ol')
  })

  it('keeps selection local until submit, saves only permitted ids, and emits skip independently', async () => {
    const hydrated = Vue.ref(false)
    const save = vi.fn()
    const skip = vi.fn()
    const comp = loadShared(file, options(ar, hydrated))
    const root = createHostNode()
    const app = hostRenderer.createApp({ render: () => Vue.h(comp, { applications, initialPins: ['crm', 'revoked'], onSave: save, onSkip: skip }) })
    for (const [tag, stub] of Object.entries(stubs)) app.component(tag, stub)
    app.mount(root)
    try {
      const choice = () => findNode(root, node => node.props['data-testid'] === 'setup-demo-app-hr')!
      expect(choice().props.disabled).toBe(true)
      hydrated.value = true
      await Vue.nextTick()
      expect(choice().props.disabled).toBe(false)
      ;(choice().props.onChange as () => void)()
      await Vue.nextTick()
      expect(save).not.toHaveBeenCalled()
      const form = findNode(root, node => node.type === 'form')!
      ;(form.props.onSubmit as (event: unknown) => void)({ preventDefault() {} })
      expect(save).toHaveBeenCalledWith(['crm', 'hr'])
      const skipButton = findNode(root, node => node.props['data-testid'] === 'setup-demo-skip')!
      ;(skipButton.props.onClick as () => void)()
      expect(skip).toHaveBeenCalledOnce()
    } finally {
      app.unmount()
    }
  })
})
