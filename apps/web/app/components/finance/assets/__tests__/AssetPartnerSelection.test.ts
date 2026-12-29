import { resolve } from 'node:path'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { expect, it, vi } from 'vitest'
import { createRenderer, defineComponent, h, nextTick, reactive, ref, toRaw } from 'vue'
import * as draftModel from '../assetDraft'
import * as assetMethod from '../assetMethod'
import * as assetErrors from '../assetErrors'
import * as financeErrors from '../../financeErrors'

interface Node { props: Record<string, unknown>; children: Node[]; parent: Node | null }
const node = (): Node => ({ props: {}, children: [], parent: null })
const { createApp } = createRenderer<Node, Node>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert: (child, parent, anchor) => {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, child)
  },
  remove: child => { child.parent?.children.splice(child.parent.children.indexOf(child), 1) },
  createElement: node, createText: node, createComment: node,
  setText: () => {}, setElementText: () => {},
  parentNode: el => el.parent,
  nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})
const empty = defineComponent({ render: () => null })
const pass = defineComponent({ setup: (_, { attrs, slots }) => () => h('div', attrs, slots.default?.()) })
const find = (root: Node, key: string, value: unknown): Node | undefined => root.props[key] === value ? root : root.children.map(child => find(child, key, value)).find(Boolean)

function mount(hydrated = true, pending = false) {
  const update = vi.fn().mockResolvedValue({ id: 7 })
  let pickerProps: Record<string, unknown> = {}
  let choose!: (partner: { id: number; name: string }) => void
  const picker = defineComponent({
    props: ['modelValue', 'known'], emits: ['update:modelValue', 'choose'],
    setup: (props, { emit }) => {
      choose = partner => { emit('update:modelValue', partner.id); emit('choose', partner) }
      return () => { pickerProps = { ...props }; return h('div') }
    },
  })
  const AssetForm = loadShared(resolve(import.meta.dirname, '../AssetForm.vue'), {
    hydrated,
    globals: { reactive, toRaw, useAccess: () => ({ can: () => false }), useTenantSections: () => ref({ 'finance.analytic': false }) },
    modules: {
      '@liwan/ui/app/utils/formatDate': { localIsoDay: () => '2026-01-01' },
      '@/composables/finance/useFinanceAssets': {
        useCreateFinanceAsset: () => ({ isPending: ref(false) }),
        useUpdateFinanceAsset: () => ({ isPending: ref(pending), mutateAsync: update }),
        useFinanceAssetProfiles: () => ({ data: ref(null), error: ref(null), isPending: ref(false) }),
      },
      '../invoices/PartnerPicker.vue': { __esModule: true, default: picker },
      '../financeErrors': financeErrors, './assetErrors': assetErrors, './assetDraft': draftModel, './assetMethod': assetMethod,
      './AssetAnalyticEditor.vue': { __esModule: true, default: empty },
    },
  })
  const root = node()
  const app = createApp(AssetForm, {
    backTo: '/finance/assets', recordId: 7,
    initial: { ...draftModel.emptyAssetDraft('2026-01-01'), name: 'Desk', profileId: 1, purchaseValue: '100', partnerId: 20 },
    initialPartner: { id: 20, name: 'Saved vendor' },
  })
  for (const name of ['UForm', 'UFormField', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
  for (const name of ['SharedUnsavedChanges', 'UInput', 'UTextarea', 'USelect', 'UAlert', 'SharedDateField']) app.component(name, empty)
  app.component('SharedPageState', defineComponent({
    props: { empty: Boolean, emptyText: { type: String, default: '' } },
    setup: (props, { slots }) => () => props.empty ? h('div', [props.emptyText, slots.emptyAction?.()]) : slots.default?.(),
  }))
  app.component('UButton', defineComponent({ setup: (_, { attrs }) => () => h('button', attrs) }))
  app.mount(root)
  return { root, app, update, choose, picker: () => pickerProps }
}

it('keeps a saved vendor label, then retains the newly chosen label and submits that id', async () => {
  const form = mount()
  expect(form.picker().known).toEqual({ id: 20, name: 'Saved vendor' })
  form.choose({ id: 31, name: 'New vendor' })
  await nextTick()
  expect(form.picker().known).toEqual({ id: 31, name: 'New vendor' })
  await (find(form.root, 'data-testid', 'finance-asset-form')!.props.onSubmit as () => Promise<void>)()
  expect(form.update).toHaveBeenCalledExactlyOnceWith({ id: 7, body: { partner_id: 31 } })
  form.app.unmount()
})

it('explicitly clears the optional vendor without restoring its saved label', async () => {
  const form = mount()
  const clear = find(form.root, 'label', 'financeAssets.correct.clearPartner')
  expect(clear).toBeDefined()
  ;(clear!.props.onClick as () => void)()
  await nextTick()
  expect(form.picker().modelValue).toBeNull()
  expect(form.picker().known).toBeNull()
  expect(find(form.root, 'label', 'financeAssets.correct.clearPartner')).toBeUndefined()
  await (find(form.root, 'data-testid', 'finance-asset-form')!.props.onSubmit as () => Promise<void>)()
  expect(form.update).toHaveBeenCalledExactlyOnceWith({ id: 7, body: { partner_id: null } })
  form.app.unmount()
})

it('preserves an untouched vendor and makes no update', async () => {
  const form = mount()
  await (find(form.root, 'data-testid', 'finance-asset-form')!.props.onSubmit as () => Promise<void>)()
  expect(form.update).not.toHaveBeenCalled()
  form.app.unmount()
})

it.each([[false, false], [true, true]])('disables vendor removal before hydration or during a save (%s, %s)', (hydrated, pending) => {
  const form = mount(hydrated, pending)
  expect(find(form.root, 'label', 'financeAssets.correct.clearPartner')?.props.disabled).toBe(true)
  form.app.unmount()
})

it.each([true, false])('passes the record vendor into the authorized draft editor (canEdit=%s)', (canEdit) => {
  let editorProps: Record<string, unknown> | null = null
  const editor = defineComponent({
    props: ['initialPartner'],
    setup: props => () => { editorProps = { ...props }; return h('div') },
  })
  const Body = loadShared(resolve(import.meta.dirname, '../AssetRecordBody.vue'), {
    modules: {
      './AssetDisposePanel.vue': { __esModule: true, default: empty }, './AssetBoardPanel.vue': { __esModule: true, default: empty },
      './AssetForm.vue': { __esModule: true, default: editor }, './assetDraft': draftModel,
      '../FinanceBlockedNotice.vue': { __esModule: true, default: empty },
    },
  })
  const app = createApp(Body, { record: {
    editing: true, asset: { id: 7, partner: { id: 20, name: 'Saved vendor' }, profile: { id: 1 },
      name: 'Desk', code: '', note: '', purchase_value: 100, salvage_value: 0, date_start: '2026-01-01', opening_date: null, analytic_distribution: [] },
    actions: { can: () => canEdit, reasons: [] },
  } })
  app.mount(node())
  expect(editorProps).toEqual(canEdit ? { initialPartner: { id: 20, name: 'Saved vendor' } } : null)
  app.unmount()
})
