import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as integrationKeys from '../../../utils/integrationKeys'
import * as integrationLabels from '../../../utils/integrationLabels'
import { keyScopes, secretKey } from '../../../../stories/settings/integrationFixtures'

const customerKey = { ...secretKey, scopes: ['helpdesk.tickets.create'], customer_id: 52, bound_record: { model: 'liwan.helpdesk.intake', id: 4 } }
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
const mutation = () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined })
const options = {
  hydrated: false,
  globals: { reactive: Vue.reactive, useAccess: () => ({ can: () => false }), useToast: () => ({ add: () => undefined }) },
  stubs: Object.fromEntries(['SharedRecordSection', 'SharedPageState', 'SharedSettingRow', 'SharedUnsavedChanges', 'SharedStatusBadge', 'SharedInlineConfirm', 'UFormField', 'UInput', 'UTextarea'].map(name => [name, passthrough])),
  modules: {
    '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => value },
    '@/utils/integrationKeys': integrationKeys,
    '@/utils/integrationLabels': integrationLabels,
    '@/composables/useApi': { ApiError },
    './IntegrationKeyValueReveal.vue': { default: passthrough },
    '@/composables/useIntegrationKeys': {
      useIntegrationKeys: () => ({ data: Vue.ref({ items: [customerKey], total: 1 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: async () => undefined }),
      useUpdateIntegrationKey: mutation, useRotateIntegrationKey: mutation, useDeleteIntegrationKey: mutation,
    },
  },
}

describe('Integration keys customer binding', () => {
  it('shows the already-authorized customer id on the key list', async () => {
    const html = await renderShared(resolve(import.meta.dirname, '../IntegrationKeysCard.vue'), {}, {}, options)
    expect(html).toMatch(/data-testid="integration-key-customer-1"[^>]*>[^<]*integrations.keys.form.customer[^<]*<bdi[^>]*>52<\/bdi>/)
  })

  it('shows the already-authorized customer id on the key details', async () => {
    const html = await renderShared(resolve(import.meta.dirname, '../IntegrationKeyDetails.vue'), { keyRecord: customerKey, canManage: false }, {}, options)
    expect(html).toMatch(/data-testid="integration-key-customer"[^>]*>52<\/bdi>/)
  })
})


describe('Integration key scoped customer picker', () => {
  it('loads only the selected scope customer options and offers their authorized ids', async () => {
    let selectedScope: unknown
    const mutation = () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined })
    const component = loadShared(resolve(import.meta.dirname, '../IntegrationKeyForm.vue'), {
      ...options,
      modules: { ...options.modules, '@/composables/useIntegrationKeys': {
        useCreateIntegrationKey: mutation,
        useIntegrationKeyBindingOptions: () => ({ data: Vue.ref({ items: [] }), isLoading: Vue.ref(false) }),
        useIntegrationKeyCustomerOptions: (scope: unknown) => {
          selectedScope = scope
          return { data: Vue.ref({ items: [{ id: 52, name: 'Selected shared party' }] }), isLoading: Vue.ref(false), error: Vue.ref(null) }
        },
      } },
    })
    const app = hostRenderer.createApp(component, { scopes: keyScopes.items, backTo: '/settings/apps/integrations' })
    for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, ...options.stubs, ...Object.fromEntries(['UForm', 'SharedFormSection', 'SharedFormActions', 'UCheckboxGroup', 'USelect', 'USelectMenu'].map(name => [name, passthrough])) })) app.component(name, stub)
    const root = createHostNode()
    app.mount(root)
    const node = (id: string) => findNode(root, candidate => candidate.props['data-testid'] === id)!
    expect(Vue.unref(selectedScope)).toBeNull()
    ;(node('integration-key-scopes').props['onUpdate:modelValue'] as (value: string[]) => void)(['helpdesk.tickets.create'])
    await Vue.nextTick()
    expect(Vue.unref(selectedScope)).toBe('helpdesk.tickets.create')
    expect(node('integration-key-customer-picker').props.items).toEqual([{ label: 'Selected shared party', value: 52 }])
    app.unmount()
  })
})
