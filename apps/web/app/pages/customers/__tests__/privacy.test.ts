import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { pageStateStub, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as origin from '../../../utils/recordListOrigin'
import * as privacyErrors from '../../../composables/customers/customerPrivacyErrors'
import * as privacyView from '../../../composables/customers/customerPrivacyView'

const pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
const child = { __esModule: true, default: pass }
const renderPrivacy = (erased: boolean) => renderShared(resolve(import.meta.dirname, '../[id]/privacy.vue'), {}, {}, {
  globals: {
    useRoute: () => ({ params: { id: '7' }, query: {}, hash: '' }),
    useRecordListPaths: () => Vue.ref(['/customers']),
    useAccess: () => ({ can: () => true }),
  },
  modules: {
    '@/utils/recordListOrigin': origin,
    '@/composables/useApi': { ApiError },
    '@/components/customers/CustomerEraseConfirm.vue': child,
    '@/components/customers/CustomerErasePreview.vue': child,
    '@/components/customers/CustomerPrivacyExport.vue': child,
    '@/composables/customers/customerPrivacyErrors': privacyErrors,
    '@/composables/customers/customerPrivacyView': privacyView,
    '@/composables/customers/useCustomers': { useCustomer: () => ({ data: Vue.ref({ id: 7, name: 'Customer', erased }), error: Vue.ref(null), isLoading: Vue.ref(false) }) },
    '@/composables/customers/useCustomerPrivacy': {
      useCustomerErasePreview: () => ({ data: Vue.ref(undefined), isPending: Vue.ref(false) }),
      useEraseCustomer: () => ({ isPending: Vue.ref(false) }),
      useExportCustomerPrivacy: () => ({ isPending: Vue.ref(false) }),
    },
  },
  stubs: { SharedPageState: pageStateStub, SharedPageContainer: pass, SharedPageHeader: pass, SharedFormSection: pass, SharedFormActions: pass, SharedForbiddenState: pass },
})

describe('customer privacy page', () => {
  it('shows an already erased customer immediately without offering another erase review', async () => {
    const html = await renderPrivacy(true)
    expect(html).toContain('data-testid="customer-erase-already"')
    expect(html).not.toContain('data-testid="customer-erase-review"')
  })

  it('offers the initial review for a customer whose data has not been erased', async () => {
    expect(await renderPrivacy(false)).toContain('data-testid="customer-erase-review"')
  })
})
