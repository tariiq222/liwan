import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { Customer } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import ar from '../../../../i18n/locales/ar/customers.json'
import * as formFeedback from '../../../utils/formFeedback'
import * as customerErrors from '../../../composables/customers/customerErrors'
import * as customerFormState from '../../../composables/customers/customerFormState'
import * as customerPartyKind from '../../../composables/customers/customerPartyKind'
import * as customerPayload from '../../../composables/customers/customerPayload'
import { customers, settings } from '../../../../stories/customers/customerFixtures'

const filename = resolve(import.meta.dirname, '../CustomerForm.vue')
const nothing = Vue.defineComponent({ setup: () => () => null })
const query = () => ({ data: Vue.ref({ items: [], total: 0 }), isFetching: Vue.ref(false), isError: Vue.ref(false) })
const mutation = () => ({ mutateAsync: async () => customers[0], isPending: Vue.ref(false) })
// The section titles are the message keys: the company section is the one that offers the identity inputs.
const Section = Vue.defineComponent({ inheritAttrs: false, props: { title: String }, setup: (props, { slots }) => () => Vue.h('section', { 'data-title': props.title }, slots.default?.()) })
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })

const options = {
  hydrated: true,
  globals: { useAccess: () => ({ can: () => true }) },
  modules: {
    '@/composables/useApi': { ApiError: class extends Error {} },
    '@/utils/formFeedback': formFeedback,
    '@/composables/customers/customerErrors': customerErrors,
    '@/composables/customers/customerFormState': customerFormState,
    '@/composables/customers/customerPartyKind': customerPartyKind,
    '@/composables/customers/customerPayload': customerPayload,
    '@/composables/customers/useCustomerCompanies': { useCustomerCompanies: query },
    '@/composables/customers/useCustomerCountries': { useCustomerCountries: query },
    '@/composables/customers/useCustomers': { useCreateCustomer: mutation, useUpdateCustomer: mutation },
    '@/components/shared/form/ImageUploadField.vue': { __esModule: true, default: nothing },
    './CustomerConflictStep.vue': { __esModule: true, default: nothing },
  },
  stubs: {
    SharedFormSection: Section, SharedUnsavedChanges: nothing, SharedFormActions: passthrough, SharedCustomFieldRows: nothing,
    UForm: passthrough, UFormField: passthrough, UInput: nothing, SharedPersonPicker: nothing, UButton: nothing, USelectMenu: nothing, URadioGroup: nothing,
  },
}

const render = (customer: Customer) => renderShared(filename, { customer, settings, backTo: '/customers' }, {}, options)

describe('CustomerForm company identity section', () => {
  const holder = customers[1]!
  const contact = customers[2]!
  // A contact reads its company's identity, so it holds values here although the API refuses every identity key on it.
  const syncedContact: Customer = { ...contact, tax_number: holder.tax_number, address: holder.address }

  it('offers the section for a commercial party that holds identity values', async () => {
    expect(await render(holder)).toContain('data-title="customers.form.company"')
  })

  it('never offers it for a contact that has a parent, whatever it reads from the company', async () => {
    expect(await render(syncedContact)).not.toContain('data-title="customers.form.company"')
  })
})

// A control that hands its `update:modelValue` to the test, as the user's choice would.
const Control = Vue.defineComponent({
  inheritAttrs: false,
  emits: ['update:modelValue'],
  setup: (_, { attrs, emit }) => () => Vue.h('control', { ...attrs, choose: (value: unknown) => emit('update:modelValue', value) }),
})

// The form element, so the test can submit it.
const Form = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('form', attrs, slots.default?.()),
})

function mount(customer: Customer | null, update = vi.fn(async () => customers[0]!)) {
  const opts = {
    ...options,
    modules: {
      ...options.modules,
      '@/composables/customers/useCustomers': { useCreateCustomer: mutation, useUpdateCustomer: () => ({ mutateAsync: update, isPending: Vue.ref(false) }) },
    },
    messages: { 'customers.form.formerParentKeepsHistory': ar.customers.form.formerParentKeepsHistory },
    stubs: { ...DEFAULT_STUBS, ...options.stubs, UForm: Form, UInput: Control, USelectMenu: Control, URadioGroup: Control, SharedPersonPicker: Control },
  }
  const app = hostRenderer.createApp(loadShared(filename, opts), { customer, settings, backTo: '/customers' })
  for (const [name, stub] of Object.entries(opts.stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const byId = (id: string) => findNode(host, node => node.props['data-testid'] === id)
  return {
    update,
    value: (id: string) => byId(id)!.props.modelValue,
    async submit() {
      await (findNode(host, node => node.type === 'form')!.props.onSubmit as () => Promise<void>)()
    },
    async choose(id: string, value: unknown) {
      ;(byId(id)!.props.choose as (value: unknown) => void)(value)
      await Vue.nextTick()
    },
    alert() {
      const alert = findNode(host, node => node.props.role === 'alert')
      return alert?.children.filter(child => child.type === 'p').map(child => child.text)
    },
    notice() {
      const alert = byId('customer-former-parent-history')
      return alert && findNode(alert, node => node.type === 'p')?.text
    },
  }
}

describe('CustomerForm former company notice', () => {
  const contact = customers[2]!
  const original = String(contact.parent!.id)
  const message = `فواتير وطلبات البيع السابقة تبقى عند ${contact.parent!.name}.`

  it('names the former company when another one is chosen, until the original is chosen again', async () => {
    const form = mount(contact)
    expect(form.notice()).toBeUndefined()
    await form.choose('customer-parent', '99')
    expect(form.notice()).toBe(message)
    await form.choose('customer-parent', original)
    expect(form.notice()).toBeUndefined()
  })

  it('shows it when the company is removed', async () => {
    const form = mount(contact)
    await form.choose('customer-parent', 'none')
    expect(form.notice()).toBe(message)
    await form.choose('customer-parent', original)
    expect(form.notice()).toBeUndefined()
  })

  it('shows it when the contact is made a company, which lets go of the parent', async () => {
    const form = mount(contact)
    await form.choose('customer-kind', true)
    expect(form.notice()).toBe(message)
  })

  it('stays away for other edits of a contact', async () => {
    const form = mount(contact)
    await form.choose('customer-name', 'سارة')
    expect(form.notice()).toBeUndefined()
  })

  it('stays away for a new customer and for a customer that becomes a contact', async () => {
    for (const customer of [null, customers[0]!]) {
      const form = mount(customer)
      await form.choose('customer-parent', original)
      expect(form.notice()).toBeUndefined()
    }
  })
})

describe('CustomerForm detached contact identity', () => {
  const holder = customers[1]!
  const contact: Customer = { ...customers[2]!, legal_name: holder.legal_name, tax_number: holder.tax_number, commercial_registration: holder.commercial_registration }
  const original = String(contact.parent!.id)

  it('leaves the company numbers empty, keeps the rest, and sends them as cleared', async () => {
    const form = mount(contact)
    await form.choose('customer-parent', 'none')
    expect(form.value('customer-tax-number')).toBe('')
    expect(form.value('customer-commercial-registration')).toBe('')
    expect(form.value('customer-legal-name')).toBe(contact.legal_name)
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: contact.id, patch: { parent_id: null, tax_number: null, commercial_registration: null } })
  })

  it('does the same when the contact is made a company', async () => {
    const form = mount(contact)
    await form.choose('customer-kind', true)
    expect(form.value('customer-tax-number')).toBe('')
    expect(form.value('customer-commercial-registration')).toBe('')
  })

  it('sends a number typed after detaching', async () => {
    const form = mount(contact)
    await form.choose('customer-parent', 'none')
    await form.choose('customer-tax-number', '311111111111113')
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: contact.id, patch: { parent_id: null, tax_number: '311111111111113', commercial_registration: null } })
  })

  it('restores the draft with the original company, leaving nothing to save', async () => {
    const form = mount(contact)
    await form.choose('customer-parent', 'none')
    await form.choose('customer-parent', original)
    await form.submit()
    expect(form.update).not.toHaveBeenCalled()
    await form.choose('customer-parent', 'none')
    await form.choose('customer-parent', '99')
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: contact.id, patch: { parent_id: 99 } })
  })
})

describe('CustomerForm refusal of a customer with documents', () => {
  const message = 'لهذا العميل مستندات مالية باسمه. أنشئ جهة اتصال جديدة تحت الشركة بدلًا من ذلك.'
  const refusal = Object.assign(new Error(message), { status: 422, code: 'customer_has_documents' })

  it('shows the message of the server when a company is chosen and the server refuses', async () => {
    const person: Customer = { ...customers[2]!, parent: null }
    const form = mount(person, vi.fn(async (): Promise<Customer> => { throw refusal }))
    await form.choose('customer-parent', '99')
    expect(form.alert()).toBeUndefined()
    await form.submit()
    await Vue.nextTick()
    expect(form.update).toHaveBeenCalledWith({ id: person.id, patch: { parent_id: 99 } })
    expect(form.alert()).toEqual(['customers.form.saveError', message])
  })
})

describe('CustomerForm responsible employee', () => {
  const owned = customers[0]!

  it('is not sent with another edit', async () => {
    const form = mount(owned)
    await form.choose('customer-name', 'منى')
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: owned.id, patch: { name: 'منى' } })
  })

  it('is sent when changed', async () => {
    const form = mount(owned)
    await form.choose('customer-owner', 6)
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: owned.id, patch: { owner_id: 6 } })
  })

  it('is sent as null when cleared', async () => {
    const form = mount(owned)
    await form.choose('customer-owner', null)
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: owned.id, patch: { owner_id: null } })
  })

  it('shows the refusal of the server at its field, not at the top of the form', async () => {
    const refusal = Object.assign(new Error('x'), { status: 422, code: 'invalid', field: 'owner_id' })
    const form = mount(owned, vi.fn(async (): Promise<Customer> => { throw refusal }))
    await form.choose('customer-owner', 6)
    await form.submit()
    await Vue.nextTick()
    expect(form.alert()).toBeUndefined()
  })
})

describe('CustomerForm responsible employee under a company', () => {
  const ownerless: Customer = { ...customers[0]!, owner: null }

  it('sends nothing for the untouched field of a contact moved under a company', async () => {
    const form = mount(ownerless)
    await form.choose('customer-parent', '99')
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: ownerless.id, patch: { parent_id: 99 } })
  })

  it('sends null once the untouched field is cleared', async () => {
    const form = mount(ownerless)
    await form.choose('customer-parent', '99')
    await form.choose('customer-owner', null)
    await form.submit()
    expect(form.update).toHaveBeenCalledWith({ id: ownerless.id, patch: { parent_id: 99, owner_id: null } })
  })

  it('sends nothing for an employee changed and then chosen back', async () => {
    const form = mount(customers[0]!)
    await form.choose('customer-owner', 6)
    await form.choose('customer-owner', 5)
    await form.submit()
    expect(form.update).not.toHaveBeenCalled()
  })
})
