import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import type { Customer } from '@liwan/contracts'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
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

const render = (customer: Customer) => renderShared(filename, { customer, settings, backTo: '/customers' }, {}, {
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
    UForm: passthrough, UFormField: passthrough, UInput: nothing, USelectMenu: nothing, URadioGroup: nothing,
  },
})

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
