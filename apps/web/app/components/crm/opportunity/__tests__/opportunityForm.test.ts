import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as formErrors from '@liwan/ui/app/utils/formErrors'
import * as crmErrors from '../../../../utils/crmErrors'

// Real in-memory tree renderer so Vue fragments, v-if unmounts, watchers and prop updates execute accurately without jsdom.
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

const formFile = resolve(import.meta.dirname, '../CrmOpportunityForm.vue')

describe('CrmOpportunityForm async presetStageId & dirty state', () => {
  it('syncs stageId when presetStageId arrives asynchronously while keeping the untouched form clean, and preserves explicit user picks', async () => {
    const presetStageId = Vue.ref<number | undefined>(undefined)
    const dirtySeen: boolean[] = []
    let latestStageValue: unknown
    let triggerStageUpdate: ((value: unknown) => void) | undefined
    let triggerSubmit: (() => void) | undefined
    let setContactName: ((value: string) => void) | undefined
    let setPhone: ((value: string) => void) | undefined
    const save = vi.fn(async (_body, _stageId?: number) => ({ id: 42 } as never))

    const Form = loadShared(formFile, {
      modules: {
        '@liwan/ui/app/utils/formErrors': formErrors,
        '@/utils/crmErrors': crmErrors,
      },
    })

    const app = createHeadlessApp({
      setup() {
        const stages = [
          { id: 1, name: 'جديد', active: true, sequence: 1, is_won: false },
          { id: 2, name: 'تم التواصل', active: true, sequence: 2, is_won: false },
          { id: 3, name: 'مهتم', active: true, sequence: 3, is_won: false },
        ]
        return () => Vue.h(Form, {
          sources: [],
          stages,
          presetStageId: presetStageId.value,
          canSetStage: true,
          canAssign: false,
          save,
          cancelTo: '/crm/opportunities',
        })
      },
    })

    const passthrough = Vue.defineComponent({
      inheritAttrs: false,
      setup: (_, { slots }) => () => Vue.h('div', slots.default?.()),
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
          dirtySeen.push(props.dirty)
          return null
        }
      },
    }))
    app.component('SharedErrorSummary', passthrough)
    app.component('SharedFormSection', passthrough)
    app.component('SharedFormActions', passthrough)
    app.component('UFormField', passthrough)
    app.component('UAlert', passthrough)
    app.component('UButton', passthrough)
    app.component('USwitch', passthrough)
    app.component('SharedPersonPicker', passthrough)
    app.component('UInput', Vue.defineComponent({
      inheritAttrs: false,
      props: { id: String, modelValue: String },
      emits: ['update:modelValue'],
      setup(props, { emit }) {
        if (props.id === 'contact-name') setContactName = value => emit('update:modelValue', value)
        if (props.id === 'contact-phone') setPhone = value => emit('update:modelValue', value)
        return () => null
      },
    }))
    app.component('USelect', Vue.defineComponent({
      inheritAttrs: false,
      props: { id: String, modelValue: [Number, String] },
      emits: ['update:modelValue'],
      setup(props, { emit }) {
        return () => {
          if (props.id === 'contact-stage') {
            latestStageValue = props.modelValue
            triggerStageUpdate = value => emit('update:modelValue', value)
          }
          return null
        }
      },
    }))

    app.mount(makeNode())
    await Vue.nextTick()

    expect(latestStageValue).toBeUndefined()
    expect(dirtySeen.at(-1)).toBe(false)

    // Cold query cache finishes loading stages: presetStageId flips undefined -> 2.
    presetStageId.value = 2
    await Vue.nextTick()
    expect(latestStageValue).toBe(2)
    expect(dirtySeen.at(-1)).toBe(false)

    // Explicit user selection marks the form dirty and survives later prop changes.
    triggerStageUpdate?.(3)
    await Vue.nextTick()
    expect(latestStageValue).toBe(3)
    expect(dirtySeen.at(-1)).toBe(true)

    presetStageId.value = 1
    await Vue.nextTick()
    expect(latestStageValue).toBe(3)

    // Submitting passes the user-selected stageId to save().
    setContactName?.('سارة')
    setPhone?.('0501234567')
    await Vue.nextTick()
    triggerSubmit?.()
    await Vue.nextTick()
    expect(save).toHaveBeenCalledWith({ contact_name: 'سارة', phone: '0501234567' }, 3)

    app.unmount()
  })
})
