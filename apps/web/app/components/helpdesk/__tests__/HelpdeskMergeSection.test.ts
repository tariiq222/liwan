import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as listFormat from '../../../utils/listFormat'

const sectionFile = resolve(import.meta.dirname, '../HelpdeskMergeSection.vue')

interface HostNode {
  tag?: string
  text?: string
  props: Record<string, unknown>
  children: HostNode[]
  parent: HostNode | null
}

function walk(node: HostNode): HostNode[] {
  return [node, ...node.children.flatMap(walk)]
}

function textOf(node: HostNode): string {
  return (node.text ?? '') + node.children.map(textOf).join('')
}

function mountInteractive(renderFn: () => Vue.VNode, stubs: Record<string, Vue.Component>) {
  const root: HostNode = { tag: 'root', props: {}, children: [], parent: null }
  const makeNode = (tag?: string, text?: string): HostNode => ({ tag, text, props: {}, children: [], parent: null })
  const renderer = Vue.createRenderer<HostNode, HostNode>({
    patchProp(el, key, _prev, next) { el.props[key] = next },
    insert(child, parent, anchor) {
      if (child.parent) {
        const prev = child.parent.children.indexOf(child)
        if (prev >= 0) child.parent.children.splice(prev, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove(child) {
      if (!child.parent) return
      const idx = child.parent.children.indexOf(child)
      if (idx >= 0) child.parent.children.splice(idx, 1)
      child.parent = null
    },
    createElement: tag => makeNode(tag),
    createText: text => makeNode(undefined, text),
    createComment: () => makeNode(),
    setText(node, text) { node.text = text },
    setElementText(node, text) {
      for (const child of node.children) child.parent = null
      node.children = []
      node.text = text
    },
    parentNode: node => node.parent,
    nextSibling(node) {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null
    },
  })
  const app = renderer.createApp({ render: renderFn })
  for (const [tag, stub] of Object.entries(stubs)) app.component(tag, stub)
  app.mount(root)
  const byTestId = (id: string) => walk(root).find(node => node.props['data-testid'] === id)
  return { root, byTestId, unmount: () => app.unmount() }
}

const SharedRecordSection = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('section', attrs, [slots.actions?.(), slots.default?.()]),
})

const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: { type: String, default: '' }, disabled: { type: Boolean, default: false } },
  setup: (props, { attrs }) => () => Vue.h('button', { ...attrs, disabled: props.disabled }, props.label),
})

const UInput = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, disabled: { type: Boolean, default: false } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', {
    ...attrs,
    value: props.modelValue,
    disabled: props.disabled,
    onInput: (e: { target: { value: string } }) => emit('update:modelValue', e.target.value),
  }),
})

const UCheckbox = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: Boolean, default: false }, disabled: { type: Boolean, default: false } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', {
    ...attrs,
    type: 'checkbox',
    checked: props.modelValue,
    disabled: props.disabled,
    onChange: (e: { target: { checked: boolean } }) => emit('update:modelValue', e.target.checked),
  }),
})

const SharedInlineConfirm = Vue.defineComponent({
  inheritAttrs: false,
  props: {
    title: { type: String, default: '' },
    description: { type: String, default: '' },
    confirmLabel: { type: String, default: '' },
    cancelLabel: { type: String, default: 'إلغاء' },
  },
  emits: ['confirm', 'cancel'],
  setup: (props, { attrs, emit }) => () => Vue.h('div', { ...attrs, role: 'alert' }, [
    Vue.h('p', props.title),
    Vue.h('p', props.description),
    Vue.h('button', { 'data-testid': 'inline-confirm-cancel', onClick: () => emit('cancel') }, props.cancelLabel),
    Vue.h('button', { 'data-testid': 'inline-confirm-action', onClick: () => emit('confirm') }, props.confirmLabel),
  ]),
})

const SharedErrorState = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: { type: String, default: '' } },
  emits: ['retry'],
  setup: (props, { attrs, emit }) => () => Vue.h('div', { ...attrs, role: 'alert' }, [
    Vue.h('p', props.title),
    Vue.h('button', { 'data-testid': 'search-retry', onClick: () => emit('retry') }, 'إعادة المحاولة'),
  ]),
})

const SharedLoadingSkeleton = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs }) => () => Vue.h('div', { ...attrs, role: 'status' }, 'loading'),
})

interface TicketRow { id: number; number: string; subject: string }

function mountSection(initialItems: TicketRow[]) {
  const ticketId = Vue.ref(101)
  const queryData = Vue.ref<{ items: TicketRow[]; total: number } | undefined>({ items: initialItems, total: initialItems.length })
  const queryError = Vue.ref<unknown>(null)
  const queryPending = Vue.ref(false)
  const queryFetching = Vue.ref(false)
  const refetch = vi.fn()
  const invalidateQueries = vi.fn(async () => {})
  const api = vi.fn(async () => ({ id: ticketId.value }))
  const merged = vi.fn()
  let searchQueryFn: (() => Promise<unknown>) | undefined

  const stubs: Record<string, Vue.Component> = {
    ...DEFAULT_STUBS,
    SharedRecordSection,
    SharedInlineConfirm,
    SharedErrorState,
    SharedLoadingSkeleton,
    UButton,
    UInput,
    UCheckbox,
  }
  const comp = loadShared(sectionFile, {
    messages: {
      'app.listSeparator': '، ',
      'app.noResults': 'لا نتائج.',
      'helpdesk.merge.confirmBody': 'ستُغلق: {tickets}',
      'helpdesk.merge.confirmAction': 'دمج وإغلاق المكرّرة',
      'helpdesk.merge.searchFailed': 'تعذّر البحث في التذاكر.',
      'helpdesk.merge.failed': 'تعذّر الدمج.',
    },
    globals: { useApi: () => ({ $api: api }) },
    stubs,
    modules: {
      '@vueuse/core': { refDebounced: <T>(source: Vue.Ref<T>) => source },
      '@tanstack/vue-query': {
        useQueryClient: () => ({ invalidateQueries }),
        useQuery: (opts: { queryFn: () => Promise<unknown> }) => {
          searchQueryFn = opts.queryFn
          return {
            data: queryData,
            error: queryError,
            isPending: queryPending,
            isFetching: queryFetching,
            refetch,
          }
        },
        useMutation: (opts: { mutationFn: (ids: number[]) => Promise<unknown>; onSuccess?: () => Promise<void> }) => ({
          isPending: Vue.ref(false),
          mutateAsync: async (ids: number[]) => {
            const result = await opts.mutationFn(ids)
            await opts.onSuccess?.()
            return result
          },
        }),
      },
      '@liwan/contracts': { HelpdeskTicketPageSchema: {}, HelpdeskTicketSchema: {} },
      '@liwan/ui/app/utils/formatDate': formatDate,
      '@/composables/helpdesk/helpdeskKeys': {
        helpdeskKeys: { all: ['helpdesk'], list: (params: unknown) => ['helpdesk', 'list', params] },
      },
      '@/utils/listFormat': listFormat,
    },
  })

  const mounted = mountInteractive(() => Vue.h(comp, { ticketId: ticketId.value, onMerged: merged }), stubs)
  return { ...mounted, ticketId, queryData, queryError, queryPending, queryFetching, refetch, invalidateQueries, api, merged, runSearch: () => searchQueryFn!() }
}

const t2: TicketRow = { id: 2, number: 'HT00002', subject: 'تعطل الطابعة' }
const t3: TicketRow = { id: 3, number: 'HT00003', subject: 'انقطاع الشبكة' }
const t4: TicketRow = { id: 4, number: 'HT00004', subject: 'مشكلة البريد' }

describe('HelpdeskMergeSection', () => {
  it('keeps chosen tickets visible and removable across search changes, without repeating them in results', async () => {
    const view = mountSection([t2, t3])
    try {
      const box2 = view.byTestId('helpdesk-merge-2')!
      ;(box2.props.onChange as (e: { target: { checked: boolean } }) => void)({ target: { checked: true } })
      await Vue.nextTick()

      const chosen = view.byTestId('helpdesk-merge-chosen-2')
      expect(chosen).toBeDefined()
      expect(textOf(chosen!)).toContain('HT00002')
      expect(textOf(chosen!)).toContain('تعطل الطابعة')
      expect(view.byTestId('helpdesk-merge-2')).toBeUndefined()

      // Search changes so HT00002 is no longer among the results
      const searchInput = view.byTestId('helpdesk-merge-search')!
      ;(searchInput.props.onInput as (e: { target: { value: string } }) => void)({ target: { value: 'البريد' } })
      view.queryData.value = { items: [t4], total: 1 }
      await Vue.nextTick()

      expect(view.byTestId('helpdesk-merge-chosen-2')).toBeDefined()
      expect(textOf(view.byTestId('helpdesk-merge-chosen-2')!)).toContain('HT00002')
      expect(view.byTestId('helpdesk-merge-4')).toBeDefined()

      // Removing drops it from the chosen list
      ;(view.byTestId('helpdesk-merge-remove-2')!.props.onClick as () => void)()
      await Vue.nextTick()
      expect(view.byTestId('helpdesk-merge-selected')).toBeUndefined()
      expect(view.byTestId('helpdesk-merge-submit')!.props.disabled).toBe(true)
    } finally {
      view.unmount()
    }
  })

  it('asks inline with SharedInlineConfirm naming the closed tickets before merging, with cancel first', async () => {
    const view = mountSection([t2, t3])
    try {
      ;(view.byTestId('helpdesk-merge-2')!.props.onChange as (e: { target: { checked: boolean } }) => void)({ target: { checked: true } })
      ;(view.byTestId('helpdesk-merge-3')!.props.onChange as (e: { target: { checked: boolean } }) => void)({ target: { checked: true } })
      await Vue.nextTick()

      ;(view.byTestId('helpdesk-merge-submit')!.props.onClick as () => void)()
      await Vue.nextTick()

      expect(view.api).not.toHaveBeenCalled()
      const confirm = view.byTestId('helpdesk-merge-confirm')
      expect(confirm).toBeDefined()
      const confirmText = textOf(confirm!)
      expect(confirmText).toContain('\u2066HT00002\u2069 · تعطل الطابعة')
      expect(confirmText).toContain('\u2066HT00003\u2069 · انقطاع الشبكة')
      expect(confirmText).not.toContain('—')

      const buttons = walk(confirm!).filter(node => node.tag === 'button')
      expect(buttons.map(node => node.props['data-testid'])).toEqual(['inline-confirm-cancel', 'inline-confirm-action'])

      ;(view.byTestId('inline-confirm-cancel')!.props.onClick as () => void)()
      await Vue.nextTick()
      expect(view.byTestId('helpdesk-merge-confirm')).toBeUndefined()
      expect(view.api).not.toHaveBeenCalled()

      ;(view.byTestId('helpdesk-merge-submit')!.props.onClick as () => void)()
      await Vue.nextTick()
      ;(view.byTestId('inline-confirm-action')!.props.onClick as () => void)()
      await vi.waitFor(() => {
        expect(view.merged).toHaveBeenCalledTimes(1)
      })
      await Vue.nextTick()

      expect(view.api).toHaveBeenCalledWith('/api/v1/helpdesk/tickets/101/merge', {
        method: 'POST',
        body: { source_ids: [2, 3] },
        schema: {},
      })
      expect(view.invalidateQueries).toHaveBeenCalled()
      expect(view.byTestId('helpdesk-merge-selected')).toBeUndefined()
    } finally {
      view.unmount()
    }
  })

  it('shows SharedErrorState with retry on a failed search and never claims no results while loading', async () => {
    const view = mountSection([])
    try {
      const searchInput = view.byTestId('helpdesk-merge-search')!
      ;(searchInput.props.onInput as (e: { target: { value: string } }) => void)({ target: { value: 'طابعة' } })
      view.queryData.value = undefined
      view.queryPending.value = true
      view.queryFetching.value = true
      await Vue.nextTick()

      expect(view.byTestId('helpdesk-merge-loading')).toBeDefined()
      expect(view.byTestId('helpdesk-merge-empty')).toBeUndefined()

      view.queryPending.value = false
      view.queryFetching.value = false
      view.queryError.value = new Error('500')
      await Vue.nextTick()

      const err = view.byTestId('helpdesk-merge-search-error')
      expect(err).toBeDefined()
      expect(textOf(err!)).toContain('تعذّر البحث في التذاكر.')
      expect(view.byTestId('helpdesk-merge-empty')).toBeUndefined()

      ;(view.byTestId('search-retry')!.props.onClick as () => void)()
      expect(view.refetch).toHaveBeenCalledTimes(1)
    } finally {
      view.unmount()
    }
  })

  it('resets the selection when ticketId changes', async () => {
    const view = mountSection([t2, t3])
    try {
      ;(view.byTestId('helpdesk-merge-2')!.props.onChange as (e: { target: { checked: boolean } }) => void)({ target: { checked: true } })
      await Vue.nextTick()
      ;(view.byTestId('helpdesk-merge-submit')!.props.onClick as () => void)()
      await Vue.nextTick()

      expect(view.byTestId('helpdesk-merge-chosen-2')).toBeDefined()
      expect(view.byTestId('helpdesk-merge-confirm')).toBeDefined()

      view.ticketId.value = 202
      await Vue.nextTick()

      expect(view.byTestId('helpdesk-merge-selected')).toBeUndefined()
      expect(view.byTestId('helpdesk-merge-confirm')).toBeUndefined()
      expect(view.byTestId('helpdesk-merge-submit')!.props.disabled).toBe(true)
    } finally {
      view.unmount()
    }
  })

  it('searches only open tickets', async () => {
    const view = mountSection([t2])
    try {
      await view.runSearch()
      expect(view.api).toHaveBeenCalledWith('/api/v1/helpdesk/tickets', {
        query: { q: '', state: 'open', limit: 8 },
        schema: {},
      })
    } finally {
      view.unmount()
    }
  })

  it('closes the confirmation, keeps the selection, and shows the error when merge fails', async () => {
    const view = mountSection([t2, t3])
    view.api.mockRejectedValueOnce(new Error('التذكرة مغلقة بالفعل'))
    try {
      ;(view.byTestId('helpdesk-merge-2')!.props.onChange as (e: { target: { checked: boolean } }) => void)({ target: { checked: true } })
      await Vue.nextTick()
      ;(view.byTestId('helpdesk-merge-submit')!.props.onClick as () => void)()
      await Vue.nextTick()
      expect(view.byTestId('helpdesk-merge-confirm')).toBeDefined()

      ;(view.byTestId('inline-confirm-action')!.props.onClick as () => void)()
      await vi.waitFor(() => {
        expect(view.byTestId('helpdesk-merge-error')).toBeDefined()
      })
      await Vue.nextTick()

      expect(view.byTestId('helpdesk-merge-confirm')).toBeUndefined()
      expect(view.byTestId('helpdesk-merge-chosen-2')).toBeDefined()
      expect(textOf(view.byTestId('helpdesk-merge-error')!)).toContain('التذكرة مغلقة بالفعل')
      expect(view.byTestId('helpdesk-merge-submit')!.props.disabled).toBe(false)
      expect(view.merged).not.toHaveBeenCalled()
      expect(view.invalidateQueries).not.toHaveBeenCalled()
    } finally {
      view.unmount()
    }
  })
})
