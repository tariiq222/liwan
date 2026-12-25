import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../index.vue')
const box = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
const card = (name: string) => Vue.defineComponent({ inheritAttrs: false, setup: () => () => Vue.h('div', { 'data-card': name }) })
const RouteTabs = Vue.defineComponent({
  inheritAttrs: false,
  props: { items: { type: Array, required: true }, ariaLabel: { type: String, default: '' } },
  setup: (props) => () => Vue.h('nav', {
    'data-testid': 'domain-tabs',
    'data-aria-label': props.ariaLabel,
    'data-tabs': (props.items as Array<{ key: string; active: boolean }>).map(item => `${item.key}:${item.active}`).join(','),
  }),
})

function render({
  query = {} as Record<string, string>,
  hash = '',
  pages = ['telephony', 'appointments'],
} = {}) {
  return renderShared(file, {}, {}, {
    stubs: {
      ...DEFAULT_STUBS,
      SharedSettingsPage: box('main'),
      SharedPageHeader: Vue.defineComponent({
        inheritAttrs: false,
        props: { title: String, description: String },
        setup: (props) => () => Vue.h('header', { 'data-title': props.title, 'data-description': props.description ?? 'none' }),
      }),
      SharedPageState: box('div'),
      SharedForbiddenState: box('div'),
      SharedRouteTabs: RouteTabs,
    },
    globals: {
      useRoute: () => ({ path: '/settings/apps/appointments', query, hash }),
      useHydrated: () => Vue.ref(true),
      useAccess: () => ({ can: () => true }),
      useSettingsDomain: () => ({
        title: Vue.computed(() => pages.length > 1 ? 'settings.domains.telephony-appointments.title' : 'appointments.title'),
        description: Vue.computed(() => 'settings.domains.telephony-appointments.description'),
        hasPage: (id: string) => pages.includes(id),
        pageTarget: (id: string) => `/settings/apps/${id}`,
        buildTabs: (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
          const visible = defs.filter(def => def.visible)
          return visible.length < 2 ? [] : visible.map(def => ({ key: `settings-domain-tab-${def.id}`, label: def.labelKey, to: def.to, active: def.active }))
        },
      }),
      useSettingsPage: () => ({ parts: Vue.ref([{ id: 'preset' }, { id: 'booking' }, { id: 'requester' }, { id: 'cancellation' }, { id: 'cancel-reasons' }]), shows: () => true }),
    },
    modules: {
      '@/components/appointments/settings/AppointmentBookingCard.vue': { __esModule: true, default: card('booking') },
      '@/components/appointments/settings/AppointmentCancelPolicyCard.vue': { __esModule: true, default: card('cancellation') },
      '@/components/appointments/settings/AppointmentCancelReasonsCard.vue': { __esModule: true, default: card('cancel-reasons') },
      '@/components/appointments/settings/AppointmentPresetCard.vue': { __esModule: true, default: card('preset') },
      '@/components/appointments/settings/AppointmentRequesterCard.vue': { __esModule: true, default: card('requester') },
      '@/composables/appointments/useAppointmentReasons': {
        mergeReasonRows: () => [],
        useAppointmentReasons: () => ({ data: Vue.ref({ items: [] }), dataUpdatedAt: Vue.ref(0), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      },
      '@/composables/appointments/useAppointmentSettings': {
        useAppointmentSettings: () => ({ data: Vue.ref({}), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      },
    },
  })
}

describe('the appointments settings page', () => {
  it('renders three domain tabs when paired with telephony and keeps all five cards mounted across v-show panels', async () => {
    const html = await render()
    expect(html).toContain('data-tabs="settings-domain-tab-telephony:false,settings-domain-tab-appointments:true,settings-domain-tab-settings:false"')
    expect(html).toContain('data-testid="settings-panel-appointments">')
    expect(html).toContain('data-card="booking"')
    expect(html).toContain('data-card="requester"')
    expect(html).toContain('data-testid="settings-panel-settings" style="display:none;"')
    expect(html).toContain('data-card="preset"')
    expect(html).toContain('data-card="cancellation"')
    expect(html).toContain('data-card="cancel-reasons"')
  })

  it('activates the settings tab on ?tab=settings and on #preset, #cancellation, or #cancel-reasons hash', async () => {
    for (const opts of [{ query: { tab: 'settings' } }, { hash: '#preset' }, { hash: '#cancellation' }, { hash: '#cancel-reasons' }]) {
      const html = await render(opts)
      expect(html).toContain('data-tabs="settings-domain-tab-telephony:false,settings-domain-tab-appointments:false,settings-domain-tab-settings:true"')
      expect(html).toContain('data-testid="settings-panel-appointments" style="display:none;"')
      expect(html).toContain('data-testid="settings-panel-settings">')
    }
  })

  it('drops the telephony tab when the user only sees appointments', async () => {
    const html = await render({ pages: ['appointments'] })
    expect(html).toContain('data-tabs="settings-domain-tab-appointments:true,settings-domain-tab-settings:false"')
    expect(html).toContain('data-title="appointments.title"')
    expect(html).toContain('data-description="none"')
  })
})
