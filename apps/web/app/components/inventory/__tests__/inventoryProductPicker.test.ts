import { resolve } from 'node:path'
import { expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as lines from '../../../composables/inventory/inventoryLines'
import * as contracts from '@liwan/contracts'

const picker = (kind: string) => Vue.defineComponent({ props: ['exclude', 'disabled'], setup: props => () => Vue.h('button', { 'data-picker': kind, disabled: props.disabled, 'data-exclude': JSON.stringify(props.exclude) }) })
const field = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })

it('uses the variant picker for transfer/count lines and keeps duplicate and full-list guards', async () => {
  const html = await renderShared(resolve(import.meta.dirname, '../InventoryLinesEditor.vue'), {
    lines: [{ productId: 97, name: 'Blue variant', quantity: 1 }], initial: 1, allowZero: false, quantityLabel: 'Quantity', maxLines: 1,
  }, {}, {
    stubs: { InventoryProductPicker: picker('variant'), SharedProductPicker: picker('template'), UFormField: field, UInputNumber: field },
    modules: { '@liwan/contracts': contracts, '@/composables/inventory/inventoryLines': lines },
  })
  expect(html).toContain('data-picker="variant"')
  expect(html).toContain('disabled data-exclude="[97]"')
  expect(html).not.toContain('data-picker="template"')
})

const pickList = Vue.defineComponent({
  props: ['items', 'disabled', 'createTo'],
  setup: (props, { slots }) => () => Vue.h('section', [
    props.createTo ? Vue.h('a', { href: props.createTo as string }, 'create') : null,
    ...(props.items as { id: number }[]).map(item => Vue.h('button', { disabled: props.disabled, 'data-variant': item.id }, slots.row?.({ item }))),
  ]),
})
const pickRows = [{ id: 97, name: '[BLUE] Bolt (Blue)' }, { id: 98, name: '[RED] Bolt (Red)' }]

const renderPicker = (hydrated = true, disabled = false, canCreate = false) => renderShared(resolve(import.meta.dirname, '../InventoryProductPicker.vue'), { modelValue: null, exclude: [98], disabled }, {}, {
  hydrated,
  globals: { useAccess: () => ({ can: () => canCreate }) },
  modules: { '@/composables/inventory/useInventoryProductPick': { useInventoryProductPick: () => ({ data: Vue.ref({ items: pickRows, total: 2 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => {} }) } },
  stubs: { SharedPickList: pickList },
})

it('shows the requested variant name, excludes existing variant ids and retains catalog creation for product managers', async () => {
  const html = await renderPicker(true, false, true)
  expect(html).toContain('data-variant="97"')
  expect(html).not.toContain('data-variant="98"')
  expect(html).toContain('[BLUE] Bolt (Blue)')
  expect(html).toContain('href="/products/new"')
  expect(await renderPicker()).not.toContain('href="/products/new"')
})

it('keeps stock choices disabled before hydration and while the form is locked', async () => {
  expect(await renderPicker(false)).toContain('<button disabled data-variant="97"')
  expect(await renderPicker(true, true)).toContain('<button disabled data-variant="97"')
  expect(await renderPicker(true)).not.toContain('<button disabled')
})

it('adds the picked variant id to a draft and never substitutes a template id', async () => {
  const { setupSfc } = await import('../../access/__tests__/sfcSetup')
  const { state, emit } = setupSfc(resolve(import.meta.dirname, '../InventoryLinesEditor.vue'), {
    lines: [], initial: 1, allowZero: false, quantityLabel: 'Quantity', maxLines: 100,
  }, { ...lines, ...contracts })
  state.onPick({ id: 97, name: 'Bolt (Blue)' })
  expect(emit).toHaveBeenCalledWith('update:lines', [{ productId: 97, name: 'Bolt (Blue)', quantity: 1 }])
})

it('starts no picker request until hydrated and stops requests when disabled', async () => {
  const { setupSfc } = await import('../../access/__tests__/sfcSetup')
  const hydrated = Vue.ref(false)
  const props = Vue.reactive({ modelValue: null, disabled: false })
  let requestEnabled: Vue.Ref<boolean> | undefined
  setupSfc(resolve(import.meta.dirname, '../InventoryProductPicker.vue'), props, {
    useHydrated: () => hydrated,
    useAccess: () => ({ can: () => false }),
    useInventoryProductPick: (_q: Vue.Ref<string>, enabled: Vue.Ref<boolean>) => {
      requestEnabled = enabled
      return { data: Vue.ref({ items: pickRows }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => {} }
    },
  })
  expect(requestEnabled?.value).toBe(false)
  hydrated.value = true
  expect(requestEnabled?.value).toBe(true)
  props.disabled = true
  expect(requestEnabled?.value).toBe(false)
})

it('uses the variant picker for scrap and saves its selected variant id', async () => {
  const { setupSfc } = await import('../../access/__tests__/sfcSetup')
  const draft = await import('../../../composables/inventory/inventoryAdjustmentDraft')
  const table = await import('../../../composables/inventory/inventoryTable')
  const savedBodies: unknown[] = []
  const inventory = {
    useInventoryLocationChoices: () => ({ data: Vue.ref({ items: [] }), isPending: Vue.ref(false) }),
    useCreateInventoryScrap: () => ({ mutateAsync: async (body: unknown) => { savedBodies.push(body); return {} }, isPending: Vue.ref(false) }),
  }
  const html = await renderShared(resolve(import.meta.dirname, '../InventoryScrapForm.vue'), { backTo: '/inventory/scraps' }, {}, {
    modules: { '@liwan/contracts': contracts, '@/composables/inventory/inventoryAdjustmentDraft': draft, '@/composables/inventory/inventoryTable': table, '@/composables/inventory/useInventory': inventory },
    stubs: {
      InventoryProductPicker: picker('variant'), SharedProductPicker: picker('template'), UForm: field, UFormField: field,
      SharedFormSection: field, SharedFormActions: field, SharedUnsavedChanges: field, InventoryRefusal: field, USelect: field, UInputNumber: field, UTextarea: field,
    },
  })
  expect(html).toContain('data-picker="variant"')
  expect(html).not.toContain('data-picker="template"')
  const { state } = setupSfc(resolve(import.meta.dirname, '../InventoryScrapForm.vue'), { backTo: '/inventory/scraps' }, { ...contracts, ...draft, ...table, ...inventory })
  const form = Vue.proxyRefs(state)
  form.productId = 97
  form.locationId = 4
  form.quantity = 2
  await form.submit()
  expect(savedBodies).toEqual([{ product_id: 97, location_id: 4, quantity: 2 }])
})
