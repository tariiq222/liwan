import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import * as bankImportModel from '../bankImportModel'

const formFile = resolve(import.meta.dirname, '../BankImportForm.vue')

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

function mountInteractive(comp: Vue.Component, props: Record<string, unknown>, stubs: Record<string, Vue.Component>) {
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
  const app = renderer.createApp({ render: () => Vue.h(comp, props) })
  for (const [tag, stub] of Object.entries(stubs)) app.component(tag, stub)
  app.mount(root)
  const byTestId = (id: string) => walk(root).find(node => node.props['data-testid'] === id)
  return { root, byTestId, unmount: () => app.unmount() }
}

const pass = (tag = 'div') => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()),
})

const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: { type: String, default: '' }, disabled: { type: Boolean, default: false }, type: { type: String, default: 'button' } },
  setup: (props, { attrs }) => () => Vue.h('button', { ...attrs, type: props.type, disabled: props.disabled }, props.label),
})

const UAlert = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: { type: String, default: '' } },
  setup: (props, { attrs, slots }) => () => Vue.h('div', attrs, [props.title, slots.actions?.(), slots.description?.()]),
})

const MoneyStub = Vue.defineComponent({
  props: { amount: { type: Number, default: 0 } },
  setup: props => () => Vue.h('span', String(props.amount)),
})

function makeFile(name: string, bytes: Uint8Array, overrides: { size?: number; arrayBuffer?: () => Promise<ArrayBuffer> } = {}) {
  const buffer = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength)
  return {
    name,
    size: overrides.size ?? bytes.byteLength,
    arrayBuffer: overrides.arrayBuffer ?? (async () => buffer),
  }
}

function mountForm(demo = false) {
  const readMutate = vi.fn(async () => ({
    format: 'csv' as const,
    delimiter: ',',
    columns: ['Date', 'Memo', 'Amount'],
    sample: [],
    suggested_mapping: {},
    row_count: 1,
  }))
  const stubs: Record<string, Vue.Component> = {
    ...DEFAULT_STUBS,
    SharedUnsavedChanges: Vue.defineComponent({ props: ['dirty'], setup: () => () => null }),
    SharedFormSection: pass('section'),
    SharedFormActions: pass('div'),
    SharedPageState: pass('div'),
    SharedStatusBadge: pass('span'),
    UForm: pass('form'),
    UFormField: pass('div'),
    USelect: pass('select'),
    UCheckbox: pass('input'),
    UInput: pass('input'),
    UButton,
    UAlert,
  }
  const comp = loadShared(formFile, {
    globals: { reactive: Vue.reactive, useMe: () => ({ me: Vue.ref({ platform: { is_demo: demo } }) }) },
    stubs,
    modules: {
      '@/composables/finance/useFinanceBank': {
        useFinanceBankJournals: () => ({
          data: Vue.ref({ items: [{ id: 1, name: 'Main', currency: 'SAR' }] }),
          isLoading: Vue.ref(false),
          error: Vue.ref(null),
          refetch: vi.fn(),
        }),
        useFinanceBankImportRead: () => ({ mutateAsync: readMutate, isPending: Vue.ref(false) }),
        useFinanceBankImportPreview: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
        useImportFinanceBankStatement: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
      },
      '@/composables/useApi': { ApiError: class ApiError extends Error { code = ''; details?: Record<string, unknown> } },
      '../financeErrors': { financeErrorMessage: () => 'err' },
      '../invoices/formatAmount': { formatAmount: String },
      '../invoices/Money.vue': { __esModule: true, default: MoneyStub },
      './bankErrors': { bankErrorKey: () => null },
      './bankImportModel': bankImportModel,
    },
  })
  const mounted = mountInteractive(comp, { backTo: '/finance/bank' }, stubs)
  const pickFile = async (file?: ReturnType<typeof makeFile>) => {
    const input = mounted.byTestId('finance-bank-import-file')!
    await (input.props.onChange as (e: { target: { files: unknown[] } }) => Promise<void>)({ target: { files: file ? [file] : [] } })
    await Vue.nextTick()
  }
  const clickRead = async () => {
    const button = mounted.byTestId('finance-bank-import-read')!
    await (button.props.onClick as () => Promise<void>)()
    await Vue.nextTick()
  }
  return { ...mounted, readMutate, pickFile, clickRead }
}

describe('BankImportForm file selection', () => {
  it('explains why demo bank-file imports are unavailable and offers no file chooser', () => {
    const form = mountForm(true)
    try {
      expect(form.byTestId('finance-bank-import-file')).toBeUndefined()
      expect(textOf(form.root)).toContain('errors.codes.demo_upload_disabled')
      expect(form.readMutate).not.toHaveBeenCalled()
    } finally { form.unmount() }
  })

  it('clears a previous valid file when a file above IMPORT_MAX_BYTES is chosen, so Read does nothing', async () => {
    const form = mountForm()
    try {
      const valid = makeFile('first.csv', new TextEncoder().encode('Date,Memo,Amount\n2026-01-01,Fee,10'))
      await form.pickFile(valid)
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(false)

      const tooLarge = makeFile('huge.csv', new Uint8Array(0), { size: bankImportModel.IMPORT_MAX_BYTES + 1 })
      await form.pickFile(tooLarge)

      const alert = form.byTestId('finance-bank-import-error')
      expect(alert).toBeDefined()
      expect(textOf(alert!)).toContain('financeBank.import.tooLarge')
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(true)

      await form.clickRead()
      expect(form.readMutate).not.toHaveBeenCalled()
    } finally {
      form.unmount()
    }
  })

  it('clears the previous file when the file input is cleared', async () => {
    const form = mountForm()
    try {
      const valid = makeFile('first.csv', new TextEncoder().encode('Date,Memo,Amount\n2026-01-01,Fee,10'))
      await form.pickFile(valid)
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(false)

      await form.pickFile(undefined)
      expect(form.byTestId('finance-bank-import-error')).toBeUndefined()
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(true)

      await form.clickRead()
      expect(form.readMutate).not.toHaveBeenCalled()
    } finally {
      form.unmount()
    }
  })

  it('lets only the last chosen file win when two files are chosen quickly', async () => {
    const form = mountForm()
    try {
      let resolveFirst!: (buffer: ArrayBuffer) => void
      const firstPromise = new Promise<ArrayBuffer>(resolve => { resolveFirst = resolve })
      const firstBytes = new TextEncoder().encode('Date,Memo,Amount\n2026-01-01,First,10')
      const secondBytes = new TextEncoder().encode('Date,Memo,Amount\n2026-01-02,Second,20')
      const firstFile = makeFile('first.csv', firstBytes, { arrayBuffer: () => firstPromise })
      const secondFile = makeFile('second.csv', secondBytes)

      const input = form.byTestId('finance-bank-import-file')!
      const onChange = input.props.onChange as (e: { target: { files: unknown[] } }) => Promise<void>
      const firstRun = onChange({ target: { files: [firstFile] } })
      await onChange({ target: { files: [secondFile] } })
      resolveFirst(firstBytes.buffer.slice(firstBytes.byteOffset, firstBytes.byteOffset + firstBytes.byteLength))
      await firstRun
      await Vue.nextTick()

      await form.clickRead()
      expect(form.readMutate).toHaveBeenCalledTimes(1)
      expect(form.readMutate).toHaveBeenCalledWith({
        journal_id: 1,
        content: 'Date,Memo,Amount\n2026-01-02,Second,20',
      })
    } finally {
      form.unmount()
    }
  })

  it('shows unreadableText when reading the file fails, and ignores a stale rejection after another file is chosen', async () => {
    const form = mountForm()
    try {
      const valid = makeFile('first.csv', new TextEncoder().encode('Date,Memo,Amount\n2026-01-01,Fee,10'))
      await form.pickFile(valid)
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(false)

      const unreadable = makeFile('broken.csv', new Uint8Array(4), {
        arrayBuffer: () => Promise.reject(new Error('disk error')),
      })
      await form.pickFile(unreadable)

      const alert = form.byTestId('finance-bank-import-error')
      expect(alert).toBeDefined()
      expect(textOf(alert!)).toContain('financeBank.import.unreadableText')
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(true)

      await form.clickRead()
      expect(form.readMutate).not.toHaveBeenCalled()

      // A stale rejection after a newer valid file must not overwrite the newer selection or error state.
      let rejectSlow!: (cause: Error) => void
      const slowPromise = new Promise<ArrayBuffer>((_resolve, reject) => { rejectSlow = reject })
      const slowFile = makeFile('slow.csv', new Uint8Array(4), { arrayBuffer: () => slowPromise })
      const input = form.byTestId('finance-bank-import-file')!
      const onChange = input.props.onChange as (e: { target: { files: unknown[] } }) => Promise<void>
      const slowRun = onChange({ target: { files: [slowFile] } })
      await onChange({ target: { files: [valid] } })
      rejectSlow(new Error('late disk error'))
      await slowRun
      await Vue.nextTick()

      expect(form.byTestId('finance-bank-import-error')).toBeUndefined()
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(false)
    } finally {
      form.unmount()
    }
  })

  it('clears a previous valid file and shows unreadableText when a lossy file is chosen', async () => {
    const form = mountForm()
    try {
      const valid = makeFile('first.csv', new TextEncoder().encode('Date,Memo,Amount\n2026-01-01,Fee,10'))
      await form.pickFile(valid)
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(false)

      const lossy = makeFile('lossy.csv', new Uint8Array([0x80, 0xFF]))
      await form.pickFile(lossy)

      const alert = form.byTestId('finance-bank-import-error')
      expect(alert).toBeDefined()
      expect(textOf(alert!)).toContain('financeBank.import.unreadableText')
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(true)

      await form.clickRead()
      expect(form.readMutate).not.toHaveBeenCalled()
    } finally {
      form.unmount()
    }
  })

  it('keeps the tooLarge error and empty file when a too-large file is chosen while an earlier read is still running', async () => {
    const form = mountForm()
    try {
      let resolveFirst!: (buffer: ArrayBuffer) => void
      const firstPromise = new Promise<ArrayBuffer>(resolve => { resolveFirst = resolve })
      const firstBytes = new TextEncoder().encode('Date,Memo,Amount\n2026-01-01,First,10')
      const firstFile = makeFile('first.csv', firstBytes, { arrayBuffer: () => firstPromise })
      const tooLarge = makeFile('huge.csv', new Uint8Array(0), { size: bankImportModel.IMPORT_MAX_BYTES + 1 })

      const input = form.byTestId('finance-bank-import-file')!
      const onChange = input.props.onChange as (e: { target: { files: unknown[] } }) => Promise<void>
      const firstRun = onChange({ target: { files: [firstFile] } })
      await onChange({ target: { files: [tooLarge] } })
      resolveFirst(firstBytes.buffer.slice(firstBytes.byteOffset, firstBytes.byteOffset + firstBytes.byteLength))
      await firstRun
      await Vue.nextTick()

      const alert = form.byTestId('finance-bank-import-error')
      expect(alert).toBeDefined()
      expect(textOf(alert!)).toContain('financeBank.import.tooLarge')
      expect(form.byTestId('finance-bank-import-read')!.props.disabled).toBe(true)

      await form.clickRead()
      expect(form.readMutate).not.toHaveBeenCalled()
    } finally {
      form.unmount()
    }
  })
})
