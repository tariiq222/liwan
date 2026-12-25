import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../composables/useApi'
import type { FinancePartnerDetail } from '../../../composables/finance/useFinancePartners'
import * as formFeedback from '../../../utils/formFeedback'

const filename = resolve(import.meta.dirname, '../PartnerForm.vue')
const query = () => ({ data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() })
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const nothing = Vue.defineComponent({ setup: () => () => null })
const Form = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('form', attrs, slots.default?.()) })
const Checkbox = Vue.defineComponent({
  inheritAttrs: false,
  emits: ['update:modelValue'],
  setup: (_, { attrs, emit }) => () => Vue.h('input', { ...attrs, choose: (value: boolean) => emit('update:modelValue', value) }),
})

const division = {
  id: 7, name: 'فرع الرياض', is_company: true, customer: true, vendor: false, vat: null, company_registry: null, street: null, city: null,
  country: null, state: null, fiscal_position_override: null, effective_fiscal_position: null, non_resident: false,
} as unknown as FinancePartnerDetail

describe('PartnerForm refusal of a company with documents', () => {
  it('shows the message of the server when "company" is unticked and the server refuses', async () => {
    const message = 'لهذا العميل مستندات مالية باسمه. أنشئ جهة اتصال جديدة تحت الشركة بدلًا من ذلك.'
    const update = vi.fn(async () => { throw new ApiError(422, 'customer_has_documents', message) })
    const options = {
      hydrated: true,
      globals: { useAccess: () => ({ can: () => true }) },
      modules: {
        '@/composables/useApi': { ApiError },
        '@/utils/formFeedback': formFeedback,
        '@/composables/finance/useFinancePartners': {
          useCreateFinancePartner: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
          useUpdateFinancePartner: () => ({ mutateAsync: update, isPending: Vue.ref(false) }),
          useFinanceCountries: query, useFinanceStates: query,
        },
        '@/composables/finance/useFiscalPositions': { useFiscalPositionOptions: query },
      },
      stubs: {
        ...DEFAULT_STUBS, SharedUnsavedChanges: nothing, SharedFormSection: passthrough, SharedFormActions: passthrough,
        UForm: Form, UFormField: passthrough, UInput: nothing, USelect: nothing, UCheckbox: Checkbox,
      },
    }
    const app = hostRenderer.createApp(loadShared(filename, options), { partner: division, backTo: '/finance/partners/7' })
    for (const [name, stub] of Object.entries(options.stubs)) app.component(name, stub)
    const host = createHostNode()
    app.mount(host)
    const alert = () => findNode(host, node => node.props.role === 'alert')

    ;(findNode(host, node => node.props.id === 'finance-partner-company')!.props.choose as (value: boolean) => void)(false)
    await Vue.nextTick()
    expect(alert()).toBeUndefined()
    await (findNode(host, node => node.type === 'form')!.props.onSubmit as () => Promise<void>)()
    await Vue.nextTick()
    expect(update).toHaveBeenCalledWith(expect.objectContaining({ id: 7, patch: expect.objectContaining({ is_company: false }) }))
    expect(alert()!.children.filter(child => child.type === 'p').map(child => child.text)).toEqual(['finance.partners.form.saveError', message])
  })
})
