import { resolve } from 'node:path'
import type { FinanceSchedule } from '@liwan/contracts'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createRenderer, defineComponent, h, nextTick, reactive, ref } from 'vue'
import * as financeErrors from '../../financeErrors'
import * as scheduleModel from '../scheduleModel'

const mutateAsync = vi.fn()

interface Node { type: string; props: Record<string, unknown>; children: Node[]; parent: Node | null; text?: string }
const makeNode = (type: string, text?: string): Node => ({ type, props: {}, children: [], parent: null, text })
const { createApp } = createRenderer<Node, Node>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert: (child, parent, anchor) => {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, child)
  },
  remove: (child) => {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = null
  },
  createElement: type => makeNode(type),
  createText: text => makeNode('text', text),
  createComment: () => makeNode('comment'),
  setText: (el, text) => { el.text = text },
  setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent,
  nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})

afterEach(() => {
  mutateAsync.mockReset()
})

const unscheduled: FinanceSchedule = {
  auto_post: 'no',
  until: null,
  origin_id: null,
  author: null,
  held: null,
}

describe('FinanceScheduleForm', () => {
  it('starts clean on mount for an unscheduled draft and turns dirty only after user input', async () => {
    const FinanceScheduleForm = loadShared(resolve(import.meta.dirname, '../FinanceScheduleForm.vue'), {
      globals: { reactive },
      modules: {
        '@/composables/finance/useFinanceRecurring': {
          useSetFinanceSchedule: () => ({ mutateAsync, isPending: ref(false) }),
        },
        '../financeErrors': financeErrors,
        './scheduleModel': scheduleModel,
      },
    })

    let dirtyState: boolean | undefined
    let onFrequencyChange: ((value: unknown) => void) | undefined
    let onUntilChange: ((value: string | null) => void) | undefined

    const app = createApp(FinanceScheduleForm, {
      family: 'entries',
      recordId: 42,
      recordDate: '2027-01-15',
      schedule: unscheduled,
      backTo: '/finance/accounting/entries/42',
    })
    const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
    for (const name of ['UForm', 'UFormField', 'SharedFormSection', 'SharedFormActions']) app.component(name, pass)
    for (const name of ['UAlert', 'UButton']) app.component(name, { render: () => null })
    app.component('SharedUnsavedChanges', defineComponent({
      props: { dirty: Boolean },
      setup: props => () => {
        dirtyState = props.dirty
        return h('div', { 'data-dirty': String(props.dirty) })
      },
    }))
    app.component('USelect', defineComponent({
      inheritAttrs: false,
      props: ['modelValue'],
      emits: ['update:modelValue'],
      setup: (_props, { emit }) => {
        onFrequencyChange = value => emit('update:modelValue', value)
        return () => h('select')
      },
    }))
    app.component('SharedDateField', defineComponent({
      inheritAttrs: false,
      props: ['modelValue', 'minValue'],
      emits: ['update:modelValue'],
      setup: (_props, { emit }) => {
        onUntilChange = value => emit('update:modelValue', value)
        return () => h('input')
      },
    }))

    const root = makeNode('root')
    app.mount(root)
    expect(dirtyState).toBe(false)

    onFrequencyChange?.('quarterly')
    await nextTick()
    expect(dirtyState).toBe(true)

    onFrequencyChange?.('monthly')
    await nextTick()
    expect(dirtyState).toBe(false)

    onUntilChange?.('2027-06-30')
    await nextTick()
    expect(dirtyState).toBe(true)

    app.unmount()
  })
})
