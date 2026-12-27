import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as statusBadge from '@liwan/ui/app/utils/statusBadge'
import * as providers from '../../../composables/paymentProviders'
import * as formFeedback from '../../../utils/formFeedback'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { ApiError } from '../../../composables/useApi'

const provider = { id: 3, code: 'moyasar', name: 'Moyasar', state: 'disabled', configured: false, account_country: null, account_country_options: [], credentials: [], methods: [] }
const nothing = Vue.defineComponent({ inheritAttrs: false, render: () => null })
const card = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.actions?.(), slots.default?.()]) })
const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', String(attrs.label)) })

function render(canEdit: boolean) {
  const mutation = () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) })
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  return renderShared(resolve(import.meta.dirname, '../ProviderCard.vue'), { provider, canEdit, reloadProvider: async () => provider }, {}, {
    hydrated: true,
    globals: { useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('ar') }), useToast: () => ({ add: vi.fn() }), useId: () => 'provider', ref: Vue.ref, computed: Vue.computed, watch: Vue.watch },
    modules: {
      '@liwan/ui/app/utils/statusBadge': statusBadge,
      '@/composables/paymentProviders': providers,
      '@/composables/usePaymentProviders': { useSyncPaymentProvider: mutation, useUpdatePaymentProvider: mutation },
      '@/composables/settings/useSettingsForm': { useSettingsForm },
      '@/composables/useApi': { ApiError },
      '@/utils/formFeedback': formFeedback,
    },
    stubs: { SharedSettingsCard: card, SharedSettingRow: card, SharedStatusBadge: nothing, SharedSegmentedControl: nothing, UButton: button },
  })
}

describe('ProviderCard', () => {
  it('offers the connection test and says what it needs to the holder of the gateway', async () => {
    const html = await render(true)
    expect(html).toContain('payments.sync.action')
    expect(html).toContain('payments.sync.saveFirst')
  })

  it('shows neither the connection test nor its hint when the card takes no change', async () => {
    const html = await render(false)
    expect(html).not.toContain('payments.sync.action')
    expect(html).not.toContain('payments.sync.saveFirst')
  })
})
