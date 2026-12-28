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

const Select = Vue.defineComponent({
  inheritAttrs: false,
  emits: ['update:modelValue'],
  setup: (_, { attrs, emit }) => () => Vue.h('select', { ...attrs, choose: (value: string) => emit('update:modelValue', value) }),
})

const Input = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue'],
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', { ...attrs, value: props.modelValue, type_: (value: string) => emit('update:modelValue', value) }),
})

const division = {
  id: 7, name: 'فرع الرياض', is_company: true, customer: true, vendor: false, vat: null, company_registry: null, street: null, city: null,
  country: null, state: null, fiscal_position_override: null, effective_fiscal_position: null, non_resident: false,
} as unknown as FinancePartnerDetail

/** Mounts the form over a partner that a test can refetch; no partner opens it for a new one. */
function mountForm(initial: FinancePartnerDetail | null = division) {
  const create = vi.fn(async () => division)
  const update = vi.fn(async () => division)
  const saved = vi.fn()
  const denied = Vue.ref<string[]>([])
  const options = {
    hydrated: true,
    globals: { useAccess: () => ({ can: (capability: string) => !denied.value.includes(capability) }) },
    modules: {
      '@/composables/useApi': { ApiError },
      '@/utils/formFeedback': formFeedback,
      '@/composables/finance/useFinancePartners': {
        useCreateFinancePartner: () => ({ mutateAsync: create, isPending: Vue.ref(false) }),
        useUpdateFinancePartner: () => ({ mutateAsync: update, isPending: Vue.ref(false) }),
        useFinanceCountries: query, useFinanceStates: query,
      },
      '@/composables/finance/useFiscalPositions': { useFiscalPositionOptions: query },
    },
    stubs: {
      ...DEFAULT_STUBS, SharedUnsavedChanges: nothing, SharedFormSection: passthrough, SharedFormActions: passthrough,
      UForm: Form, UFormField: passthrough, UInput: Input, USelect: Select, UCheckbox: Checkbox,
    },
  }
  const PartnerForm = loadShared(filename, options)
  const partner = Vue.shallowRef(initial)
  const app = hostRenderer.createApp({ render: () => Vue.h(PartnerForm, { partner: partner.value, backTo: '/finance/partners/7', onSaved: saved }) })
  for (const [name, stub] of Object.entries(options.stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const field = (id: string) => findNode(host, node => node.props.id === id)!.props
  const type = async (value: string) => {
    ;(field('finance-partner-name').type_ as (value: string) => void)(value)
    await Vue.nextTick()
  }
  const choose = async (id: string, value: string | boolean) => {
    ;(field(id).choose as (value: string | boolean) => void)(value)
    await Vue.nextTick()
  }
  const refetch = async (next: FinancePartnerDetail) => {
    partner.value = next
    await Vue.nextTick()
  }
  const save = () => (findNode(host, node => node.type === 'form')!.props.onSubmit as () => Promise<void>)()
  return { host, create, update, saved, denied, field, type, choose, refetch, save }
}

describe('PartnerForm refusal of a company with documents', () => {
  it('shows the message of the server when "company" is unticked and the server refuses', async () => {
    const message = 'لهذا العميل مستندات مالية باسمه. أنشئ جهة اتصال جديدة تحت الشركة بدلًا من ذلك.'
    const { host, update, choose, save } = mountForm()
    update.mockRejectedValue(new ApiError(422, 'customer_has_documents', message))
    const alert = () => findNode(host, node => node.props.role === 'alert')

    await choose('finance-partner-company', false)
    expect(alert()).toBeUndefined()
    await save()
    await Vue.nextTick()

    expect(update).toHaveBeenCalledWith(expect.objectContaining({ id: 7, patch: expect.objectContaining({ is_company: false }) }))
    expect(alert()!.children.filter(child => child.type === 'p').map(child => child.text)).toEqual(['finance.partners.form.saveError', message])
  })
})

/** The form over `division` with a name already being typed. */
async function mountDirtyForm() {
  const form = mountForm()
  await form.type('اسم قيد الكتابة')
  return form
}

describe('PartnerForm draft protection', () => {
  it('keeps what was typed over a refetch of the same partner and fills again for another one', async () => {
    const { field, refetch } = await mountDirtyForm()

    await refetch({ ...division, name: 'اسم من الخادم' })
    expect(field('finance-partner-name').value).toBe('اسم قيد الكتابة')

    await refetch({ ...division, id: 8, name: 'جهة أخرى' })
    expect(field('finance-partner-name').value).toBe('جهة أخرى')
  })

  it.each([
    ['the residence flag', { non_resident: true }],
    ['the fiscal position override', { fiscal_position_override: { id: 9, name: 'تصدير' } }],
    ['the VAT number', { vat: '310000000000003' }],
  ])('saves only what was typed when a refetch brought a new %s', async (_, change: Partial<FinancePartnerDetail>) => {
    const { update, refetch, save } = await mountDirtyForm()

    await refetch({ ...division, ...change })
    await save()

    expect(update).toHaveBeenCalledWith({ id: 7, patch: { name: 'اسم قيد الكتابة' } })
  })
})

describe('PartnerForm edit', () => {
  const inSaudiArabia = { ...division, country: { id: 1, name: 'السعودية' } }

  it('sends no request when nothing changed and still reports the partner as saved', async () => {
    const { update, saved, save } = mountForm()

    await save()

    expect(update).not.toHaveBeenCalled()
    expect(saved).toHaveBeenCalledWith(division)
  })

  it('sends the state with a changed country', async () => {
    const { update, choose, save } = mountForm(inSaudiArabia)

    await choose('finance-partner-country', '2')
    await save()

    expect(update).toHaveBeenCalledWith({ id: 7, patch: { country_id: 2, state_id: null } })
  })

  it('sends the country with a changed state', async () => {
    const { update, choose, save } = mountForm(inSaudiArabia)

    await choose('finance-partner-state', '5')
    await save()

    expect(update).toHaveBeenCalledWith({ id: 7, patch: { country_id: 1, state_id: 5 } })
  })

  it('drops the fiscal position once the user may not manage taxes', async () => {
    const { update, denied, choose, save } = await mountDirtyForm()

    await choose('finance-partner-fiscal-position', '9')
    denied.value = ['finance.taxes.manage']
    await save()

    expect(update).toHaveBeenCalledWith({ id: 7, patch: { name: 'اسم قيد الكتابة' } })
  })
})

describe('PartnerForm creation', () => {
  const untouched = {
    name: 'جهة جديدة', is_company: true, customer: false, vendor: false, vat: '', company_registry: '', street: '', city: '', state_id: null,
  }

  async function mountNewPartner() {
    const form = mountForm(null)
    await form.type('  جهة جديدة  ')
    return form
  }

  it('leaves out the country, the residence flag and the fiscal position that were not set', async () => {
    const { create, save } = await mountNewPartner()

    await save()

    expect(create).toHaveBeenCalledWith(untouched)
  })

  it('sends the country, the residence flag and the fiscal position that were set', async () => {
    const { create, choose, save } = await mountNewPartner()

    await choose('finance-partner-country', '2')
    await choose('finance-partner-non-resident', true)
    await choose('finance-partner-fiscal-position', '9')
    await save()

    expect(create).toHaveBeenCalledWith({ ...untouched, country_id: 2, non_resident: true, fiscal_position_id: 9 })
  })

  it('leaves out the fiscal position once the user may not manage taxes', async () => {
    const { create, denied, choose, save } = await mountNewPartner()

    await choose('finance-partner-fiscal-position', '9')
    denied.value = ['finance.taxes.manage']
    await save()

    expect(create).toHaveBeenCalledWith(untouched)
  })
})
