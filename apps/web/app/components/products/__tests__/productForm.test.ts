import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { PRODUCT_LIMITS, type Product } from '@liwan/contracts'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as formFeedback from '../../../utils/formFeedback'
import * as productErrors from '../../../composables/products/productErrors'
import * as productInvoicePolicy from '../../../composables/products/productInvoicePolicy'
import * as productPayload from '../../../composables/products/productPayload'

interface HostNode { parent: HostNode | null; children: HostNode[] }
const makeNode = (): HostNode => ({ parent: null, children: [] })
const { createApp: createHeadlessApp } = Vue.createRenderer<HostNode, HostNode>({
  patchProp: () => {},
  insert: (child, parent, anchor) => {
    if (child.parent) {
      const prev = child.parent.children.indexOf(child)
      if (prev !== -1) child.parent.children.splice(prev, 1)
    }
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    if (index === -1) parent.children.push(child)
    else parent.children.splice(index, 0, child)
  },
  remove: (child) => {
    if (!child.parent) return
    const index = child.parent.children.indexOf(child)
    if (index !== -1) child.parent.children.splice(index, 1)
    child.parent = null
  },
  createElement: makeNode,
  createText: makeNode,
  createComment: makeNode,
  setText: () => {},
  setElementText: () => {},
  parentNode: node => node.parent,
  nextSibling: (node) => {
    const siblings = node.parent?.children
    if (!siblings) return null
    const index = siblings.indexOf(node)
    return index === -1 ? null : (siblings[index + 1] ?? null)
  },
})

const formFile = resolve(import.meta.dirname, '../ProductForm.vue')

const baseProduct: Product = {
  id: 7,
  name: 'باقة أساسية',
  code: null,
  type: 'service',
  list_price: 50,
  price: { unit_price: 50, amount_untaxed: 50, amount_tax: 0, amount_total: 50, currency: { id: 1, name: 'SAR', symbol: 'ر.س' } },
  description: '',
  active: true,
  has_image: false,
  company: { id: 1, name: 'ليوان' },
  taxes: [],
}

function mountProductForm(options: { product?: Product; updateImpl?: () => Promise<Product> } = {}) {
  const productRef = Vue.ref<Product | null | undefined>(options.product)
  const moneyProps: { modelValue?: string; error?: string | boolean; submitted?: boolean } = {}
  let dirty = false
  let setPriceInput: ((value: string) => void) | undefined
  let setName: ((value: string) => void) | undefined
  let setCode: ((value: string) => void) | undefined
  let triggerSubmit: (() => void) | undefined

  const updateMutate = vi.fn(options.updateImpl ?? (async () => baseProduct))
  const createMutate = vi.fn(async () => baseProduct)

  const Form = loadShared(formFile, {
    globals: {
      useAccess: () => ({ can: () => true }),
    },
    modules: {
      '@liwan/contracts': { PRODUCT_LIMITS },
      '@/utils/formFeedback': formFeedback,
      '@/composables/products/productErrors': productErrors,
      '@/composables/products/productPayload': productPayload,
      '@/composables/products/productInvoicePolicy': productInvoicePolicy,
      '@/composables/products/productInventory': { useProductInventoryOffered: () => Vue.ref(false) },
      '@/composables/products/productManagement': {
        useNewProductManagedElsewhere: () => Vue.ref(null),
        useProductManagedElsewhere: () => Vue.ref(null),
      },
      '@/composables/products/useProducts': {
        useCreateProduct: () => ({ mutateAsync: createMutate, isPending: Vue.ref(false) }),
        useUpdateProduct: () => ({ mutateAsync: updateMutate, isPending: Vue.ref(false) }),
      },
      '@/composables/products/useProductTaxChoices': {
        useProductTaxChoices: () => ({ data: Vue.ref({ items: [] }) }),
      },
      '@/components/shared/form/ImageUploadField.vue': { __esModule: true, default: Vue.defineComponent({ setup: () => () => null }) },
      './ProductTaxField.vue': { __esModule: true, default: Vue.defineComponent({ setup: () => () => null }) },
    },
  })

  const passthrough = Vue.defineComponent({
    inheritAttrs: false,
    setup: (_, { slots }) => () => Vue.h('div', slots.default?.()),
  })

  const app = createHeadlessApp({
    setup: () => () => Vue.h(Form, { product: productRef.value, backTo: '/products' }),
  })

  app.component('UForm', Vue.defineComponent({
    inheritAttrs: false,
    emits: ['submit'],
    setup(_, { emit, slots }) {
      triggerSubmit = () => emit('submit')
      return () => Vue.h('form', slots.default?.())
    },
  }))
  app.component('SharedUnsavedChanges', Vue.defineComponent({
    props: { dirty: Boolean },
    setup(props) {
      return () => {
        dirty = props.dirty
        return null
      }
    },
  }))
  app.component('SharedMoneyField', Vue.defineComponent({
    inheritAttrs: false,
    props: { modelValue: String, error: [String, Boolean], submitted: Boolean },
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      setPriceInput = value => emit('update:modelValue', value)
      return () => {
        moneyProps.modelValue = props.modelValue
        moneyProps.error = props.error
        moneyProps.submitted = props.submitted
        return null
      }
    },
  }))
  app.component('UInput', Vue.defineComponent({
    inheritAttrs: false,
    props: { id: String, modelValue: String },
    emits: ['update:modelValue'],
    setup(props, { emit }) {
      if (props.id === 'product-name') setName = value => emit('update:modelValue', value)
      if (props.id === 'product-code') setCode = value => emit('update:modelValue', value)
      return () => null
    },
  }))
  app.component('UFormField', passthrough)
  app.component('SharedFormSection', passthrough)
  app.component('SharedFormActions', passthrough)
  app.component('USelect', passthrough)
  app.component('USwitch', passthrough)
  app.component('UTextarea', passthrough)
  app.component('UAlert', passthrough)
  app.component('UButton', passthrough)

  app.mount(makeNode())
  return {
    productRef,
    moneyProps,
    getDirty: () => dirty,
    setPriceInput: (value: string) => setPriceInput?.(value),
    setName: (value: string) => setName?.(value),
    setCode: (value: string) => setCode?.(value),
    submit: () => triggerSubmit?.(),
    updateMutate,
    createMutate,
    unmount: () => app.unmount(),
  }
}

describe('ProductForm money field validation and dirty tracking', () => {
  it('refuses a cleared saved price instead of silently keeping the old price', async () => {
    const harness = mountProductForm({ product: baseProduct })
    harness.setPriceInput('')
    await Vue.nextTick()
    harness.submit()
    await Vue.nextTick()
    expect(harness.moneyProps.error).toBe('products.form.errors.list_price')
    expect(harness.updateMutate).not.toHaveBeenCalled()
    expect(harness.getDirty()).toBe(true)
    harness.unmount()
  })

  it('marks dirty on invalid priceInput, survives same-id refetch, and passes submitted=true on submit without blur', async () => {
    const harness = mountProductForm({ product: baseProduct })
    await Vue.nextTick()

    expect(harness.getDirty()).toBe(false)
    expect(harness.moneyProps.modelValue).toBe('50')
    expect(harness.moneyProps.submitted).toBe(false)

    // Typing invalid price text over a valid stored price must mark the form dirty.
    harness.setPriceInput('not-a-number')
    await Vue.nextTick()
    expect(harness.getDirty()).toBe(true)
    expect(harness.moneyProps.modelValue).toBe('not-a-number')

    // A background refetch returning the same product id must NOT wipe the typed invalid text.
    harness.productRef.value = { ...baseProduct }
    await Vue.nextTick()
    expect(harness.moneyProps.modelValue).toBe('not-a-number')
    expect(harness.getDirty()).toBe(true)

    // Submitting without blurring flips submitted=true so SharedMoneyField reveals the error.
    harness.submit()
    await Vue.nextTick()
    expect(harness.moneyProps.submitted).toBe(true)
    expect(harness.moneyProps.error).toBe('products.form.errors.list_price')
    expect(harness.updateMutate).not.toHaveBeenCalled()

    harness.unmount()
  })

  it('reveals a server 422 list_price error on SharedMoneyField via submitted=true', async () => {
    const harness = mountProductForm({
      product: baseProduct,
      updateImpl: async () => {
        throw { status: 422, code: 'invalid', field: 'list_price', message: 'invalid price' }
      },
    })
    await Vue.nextTick()

    harness.setPriceInput('75')
    await Vue.nextTick()
    harness.submit()
    await new Promise(resolve => setTimeout(resolve, 0))
    await Vue.nextTick()

    expect(harness.updateMutate).toHaveBeenCalledTimes(1)
    expect(harness.moneyProps.submitted).toBe(true)
    expect(harness.moneyProps.error).toBe('products.form.errors.list_price')

    harness.unmount()
  })
})

describe('ProductForm code', () => {
  it('sends the typed code in the edit, trimmed', async () => {
    const harness = mountProductForm({ product: { ...baseProduct, description: null } })
    await Vue.nextTick()
    harness.setCode(' PKG-7 ')
    await Vue.nextTick()
    expect(harness.getDirty()).toBe(true)
    harness.submit()
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(harness.updateMutate).toHaveBeenCalledWith({ id: 7, patch: { code: 'PKG-7' } })
    harness.unmount()
  })

  it('sends nothing for a code that did not change', async () => {
    const harness = mountProductForm({ product: { ...baseProduct, code: 'PKG-7', description: null } })
    await Vue.nextTick()
    harness.submit()
    await new Promise(resolve => setTimeout(resolve, 0))
    expect(harness.updateMutate).not.toHaveBeenCalled()
    harness.unmount()
  })
})
