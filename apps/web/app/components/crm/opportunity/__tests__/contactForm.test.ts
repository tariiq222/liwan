import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import type { CrmOpportunity } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
// The component's own `@/utils/crmErrors` import, resolved the way the sibling component tests do it.
vi.mock('@/utils/crmErrors', () => import('../../../../utils/crmErrors'))
import { crmErrorMessage } from '../../../../utils/crmErrors'
import { contactDraftErrors, contactPatch } from '../CrmOpportunityContactForm.vue'

const record: Pick<CrmOpportunity, 'contact_name' | 'phone' | 'email' | 'source'> = {
  contact_name: 'أحمد العتيبي',
  phone: '+966501234567',
  email: 'ahmad@example.com',
  source: { id: 2, name: 'معرض' },
}
const draft = { contact_name: record.contact_name, phone: record.phone, email: record.email, source_id: 2 }

describe('contactPatch', () => {
  it('sends nothing while the draft still matches the record', () => {
    expect(contactPatch(record, draft)).toEqual({})
  })

  it('sends only the fields the user changed', () => {
    expect(contactPatch(record, { ...draft, phone: '0507654321' })).toEqual({ phone: '0507654321' })
    expect(contactPatch(record, { ...draft, contact_name: 'أحمد', email: '' })).toEqual({ contact_name: 'أحمد', email: '' })
  })

  it('sends an empty email as the empty string and a cleared source as null', () => {
    expect(contactPatch(record, { ...draft, email: '' }).email).toBe('')
    expect(contactPatch(record, { ...draft, source_id: null })).toEqual({ source_id: null })
    expect(contactPatch({ ...record, source: null }, draft)).toEqual({ source_id: 2 })
  })
})

describe('contactDraftErrors', () => {
  it('requires a name and a phone and accepts an empty email', () => {
    expect(contactDraftErrors({ ...draft, contact_name: '  ', phone: '' })).toEqual({ contact_name: 'required', phone: 'required' })
    expect(contactDraftErrors({ ...draft, email: '' })).toEqual({})
  })

  it('refuses an email that is not an address', () => {
    for (const email of ['not-an-email', 'a@', 'a@b', '@example.com']) {
      expect(contactDraftErrors({ ...draft, email }).email, email).toBe('invalid')
    }
    expect(contactDraftErrors({ ...draft, email: 'sara@example.test' })).toEqual({})
  })
})

describe('CrmOpportunityContactForm', () => {
  const filename = resolve(import.meta.dirname, '../CrmOpportunityContactForm.vue')
  // The native select the shared stub leaves as a bare element, so the offered choices are actually rendered.
  const SourceSelect = Vue.defineComponent({
    inheritAttrs: false,
    props: { items: { type: Array, default: () => [] } },
    setup(props, { attrs }) {
      const items = props.items as Array<{ value: number | null, label: string }>
      return () => Vue.h('select', attrs, items.map(item => Vue.h('option', { value: item.value ?? '' }, item.label)))
    },
  })

  async function render(error?: unknown) {
    return renderShared(filename, {
      record: { ...record, source: null, notes: '' },
      sources: [{ id: 1, name: 'الموقع', active: true }, { id: 2, name: 'معرض', active: true }],
      error,
    }, {}, {
      modules: { '@/utils/crmErrors': { crmErrorMessage } },
      stubs: {
        USelect: SourceSelect,
        ...Object.fromEntries(['UInput', 'UFormField', 'UForm', 'SharedRecordSection'].map(tag => [tag, Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })])),
      },
      messages: {
        'crm.opportunities.form.contact': 'الاسم',
        'crm.opportunities.form.phone': 'الهاتف',
        'crm.opportunities.form.email': 'البريد الإلكتروني',
        'crm.opportunities.form.source': 'المصدر',
        'crm.opportunities.form.sourceNone': 'بلا مصدر',
        'crm.opportunities.contact.title': 'تصحيح بيانات الاتصال',
        'crm.opportunities.contact.submit': 'حفظ بيانات الاتصال',
        'crm.opportunities.errors.duplicatePhone': 'هذا الهاتف مسجل لدى سجل آخر.',
        'app.cancel': 'إلغاء',
      },
    })
  }

  it('draws the four contact fields, the phone and email left-to-right, and the no-source choice', async () => {
    const html = await render()
    expect(html).toContain('data-testid="crm-contact-form"')
    expect(html).toContain('id="contact-edit-name"')
    expect(html).toContain('id="contact-edit-phone"')
    expect(html).toContain('type="tel"')
    expect(html).toContain('id="contact-edit-email"')
    expect(html).toContain('type="email"')
    expect(html).toContain('id="contact-edit-source"')
    expect(html).toContain('بلا مصدر')
    expect(html).toContain('معرض')
  })

  it('shows the server refusal of the phone under its field, in the user words', async () => {
    const html = await render({ status: 422, field: 'phone', details: { reason: 'duplicate_phone' } })
    expect(html).toContain('هذا الهاتف مسجل لدى سجل آخر.')
  })

  it('shows a refusal that belongs to no contact field', async () => {
    const html = await render({ status: 409, code: 'conflict' })
    expect(html).toContain('crm.opportunities.errors.conflict')
  })

  it('keeps the original source snapshot when a background refetch changes the source', async () => {
    const current = Vue.ref({ ...record, notes: '' })
    let dirty = false
    let submit: (() => void) | undefined
    let typePhone: ((value: string) => void) | undefined
    const save = vi.fn()
    // Only component state is needed: host nodes carry no browser side effects.
    interface Node { parent: Node | null; children: Node[] }
    const node = (): Node => ({ parent: null, children: [] })
    const renderer = Vue.createRenderer<Node, Node>({
      patchProp() {}, insert(child, parent) { child.parent = parent; parent.children.push(child) },
      remove() {}, createElement: node, createText: node, createComment: node,
      setText() {}, setElementText() {}, parentNode: value => value.parent, nextSibling: () => null,
    })
    const Form = loadShared(filename, { modules: { '@/utils/crmErrors': { crmErrorMessage } } })
    const app = renderer.createApp({ setup: () => () => Vue.h(Form, { record: current.value, sources: [], onSave: save, 'onUpdate:dirty': (value: boolean) => { dirty = value } }) })
    const passthrough = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
    for (const tag of ['SharedRecordSection', 'UFormField', 'USelect']) app.component(tag, passthrough)
    for (const [tag, stub] of Object.entries(DEFAULT_STUBS)) app.component(tag, stub)
    app.component('UForm', Vue.defineComponent({ setup: (_, { slots, emit }) => {
      submit = () => emit('submit')
      return () => Vue.h('form', slots.default?.())
    } }))
    app.component('UInput', Vue.defineComponent({ props: ['id'], setup: (props, { emit }) => {
      if (props.id === 'contact-edit-phone') typePhone = value => emit('update:modelValue', value)
      return () => null
    } }))
    app.mount(node())
    await Vue.nextTick()
    current.value = { ...current.value, source: { id: 3, name: 'موقع' } }
    await Vue.nextTick()
    expect(dirty).toBe(false)
    typePhone?.('0509999999')
    await Vue.nextTick()
    submit?.()
    expect(save).toHaveBeenCalledWith({ phone: '0509999999' })
    app.unmount()
  })
})
