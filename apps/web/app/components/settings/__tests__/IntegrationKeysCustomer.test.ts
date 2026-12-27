import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as integrationKeys from '../../../utils/integrationKeys'
import * as integrationLabels from '../../../utils/integrationLabels'
import { keyCustomerOptions, keyScopes, ticketKey } from '../../../../stories/settings/integrationFixtures'

const hiddenKey = { ...ticketKey, customer: { id: 52, name: null } }
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
const mutation = () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined })
const pickList = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.notice?.()) } })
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
      useIntegrationKeys: () => ({ data: Vue.ref({ items: [ticketKey, { ...hiddenKey, id: 5 }], total: 2 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: async () => undefined }),
      useUpdateIntegrationKey: mutation, useRotateIntegrationKey: mutation, useDeleteIntegrationKey: mutation,
    },
  },
}

describe('Integration keys customer binding', () => {
  it('names the customer on the key list, and falls back to the id of one the reader may not read', async () => {
    const html = await renderShared(resolve(import.meta.dirname, '../IntegrationKeysCard.vue'), {}, {}, options)
    expect(html).toMatch(/data-testid="integration-key-customer-4"[^>]*>[^<]*integrations.keys.form.customer[^<]*<bdi[^>]*>شركة الأفق<\/bdi>/)
    expect(html).toMatch(/data-testid="integration-key-customer-5"[^>]*>[^<]*integrations.keys.form.customer[^<]*<bdi[^>]*>52<\/bdi>/)
  })

  it('names the customer on the key details, and falls back to the id of one the reader may not read', async () => {
    for (const [keyRecord, shown] of [[ticketKey, 'شركة الأفق'], [hiddenKey, '52']] as const) {
      const html = await renderShared(resolve(import.meta.dirname, '../IntegrationKeyDetails.vue'), { keyRecord, canManage: false }, {}, options)
      expect(html).toMatch(new RegExp(`data-testid="integration-key-customer"[^>]*>${shown}</bdi>`))
    }
  })
})

describe('Integration key scoped customer picker', () => {
  it('loads only the selected scope customer options and keeps the picked name while a search hides its row', async () => {
    let selectedScope: unknown
    let search: unknown
    const listed = Vue.ref(keyCustomerOptions)
    const component = loadShared(resolve(import.meta.dirname, '../IntegrationKeyForm.vue'), {
      ...options,
      modules: { ...options.modules, '@/composables/useIntegrationKeys': {
        useCreateIntegrationKey: mutation,
        useIntegrationKeyBindingOptions: () => ({ data: Vue.ref({ items: [] }), isLoading: Vue.ref(false) }),
        useIntegrationKeyCustomerOptions: (scope: unknown, q: unknown) => {
          selectedScope = scope
          search = q
          return { data: listed, isLoading: Vue.ref(false), error: Vue.ref(null), refetch: async () => undefined }
        },
      } },
    })
    const app = hostRenderer.createApp(component, { scopes: keyScopes.items, backTo: '/settings/apps/integrations' })
    for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, ...options.stubs, ...Object.fromEntries(['UForm', 'SharedFormSection', 'SharedFormActions', 'UCheckboxGroup', 'USelect'].map(name => [name, passthrough])), SharedPickList: pickList })) app.component(name, stub)
    const root = createHostNode()
    app.mount(root)
    const node = (id: string) => findNode(root, candidate => candidate.props['data-testid'] === id)
    const picker = () => findNode(root, candidate => candidate.props['test-id'] === 'integration-key-customer-picker')!
    expect(Vue.unref(selectedScope)).toBeNull()
    ;(node('integration-key-scopes')!.props['onUpdate:modelValue'] as (value: string[]) => void)(['helpdesk.tickets.create'])
    await Vue.nextTick()
    expect(Vue.unref(selectedScope)).toBe('helpdesk.tickets.create')
    expect(picker().props.items).toEqual(keyCustomerOptions.items)
    ;(picker().props.onResolve as (item: unknown) => void)(keyCustomerOptions.items[0])
    await Vue.nextTick()
    expect(picker().props['model-value']).toBe(52)
    expect(node('integration-key-customer-selected')).toBeFalsy()
    ;(picker().props['onUpdate:search'] as (value: string) => void)('نخيل')
    expect(Vue.unref(search)).toBe('نخيل')
    listed.value = { items: [keyCustomerOptions.items[1]!], total: 1 }
    await Vue.nextTick()
    expect(picker().props['model-value']).toBe(52)
    expect(node('integration-key-customer-selected')).toBeTruthy()
    app.unmount()
  })
})
