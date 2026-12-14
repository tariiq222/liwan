import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { createRenderer, defineComponent, h, nextTick, reactive } from 'vue'
import { describe, expect, it } from 'vitest'
import * as lineEditor from '../lineEditor'

const filename = resolve(dirname(fileURLToPath(import.meta.url)), '../LinesEditor.vue')

// The component is compiled for the client, template included, with the Nuxt auto-imports it reads replaced by
// stand-ins (t(key) answers the key, hydration is done). The Nuxt UI parts become plain nodes that keep every
// attribute and listener the template gives them, so a test drives a field through its real `update:modelValue` binding.
const modules: Record<string, Record<string, unknown>> = { vue: Vue, './lineEditor': lineEditor }

function loadComponent() {
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const compiled = compileScript(descriptor, {
    id: 'lines-editor',
    inlineTemplate: true,
    templateOptions: { compilerOptions: { expressionPlugins: ['typescript'] } },
  })
  const js = ts.transpileModule(compiled.content, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText
  const body = js
    .replace(/import\s*\{([^}]*)\}\s*from\s*['"]([^'"]+)['"];?/g, (_, names: string, from: string) =>
      `const {${names.replace(/ as /g, ': ')}} = __modules['${from}'];`)
    .replace('export default', 'return')
  const factory = new Function('__modules', 'computed', 'ref', 'useHydrated', 'useI18n', body)
  return factory(modules, Vue.computed, Vue.ref, () => Vue.ref(true), () => ({ t: (key: string) => key })) as Vue.Component
}

const LinesEditor = loadComponent()

const Wrapper = defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => h('wrap', slots.default?.()) })
const Control = defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => h('control', attrs) })
const Button = defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => h('button', attrs) })
const Nothing = defineComponent({ setup: () => () => null })
const STUBS = {
  SharedSubCard: Wrapper, UFormField: Wrapper, UInput: Control, UTextarea: Control, SharedProductPicker: Control,
  UButton: Button, UIcon: Nothing,
}

interface FakeNode { type: string; props: Record<string, unknown>; children: FakeNode[] }
interface Line { key: number; name: string; quantity: string; discount: string; priceUnit: string; productId: number | null; productName: string }

const line = (key: number, change: Partial<Line> = {}): Line => ({ key, name: '', quantity: '1', discount: '0', priceUnit: '', productId: null, productName: '', ...change })

function mountEditor(lines: Line[], props: Record<string, unknown> = {}) {
  const state = reactive({ lines })
  const emitted = { update: [] as Line[][], pick: [] as Array<[number, unknown]> }
  const { createApp } = createRenderer<FakeNode, FakeNode>({
    createElement: type => ({ type, props: {}, children: [] }),
    createText: () => ({ type: '#text', props: {}, children: [] }),
    createComment: () => ({ type: '#comment', props: {}, children: [] }),
    setText: () => {},
    setElementText: () => {},
    insert: (child, parent, anchor) => {
      const at = anchor ? parent.children.indexOf(anchor) : -1
      if (at < 0) parent.children.push(child)
      else parent.children.splice(at, 0, child)
    },
    remove: child => { if (child) child.type = '#removed' },
    parentNode: () => null,
    nextSibling: () => null,
    patchProp: (node, key, _prev, next) => { node.props[key] = next },
  })
  const root: FakeNode = { type: 'root', props: {}, children: [] }
  const app = createApp({
    render: () => h(LinesEditor, {
      modelValue: state.lines,
      idPrefix: 'x',
      addActions: [],
      createLine: () => line(9),
      format: String,
      'onUpdate:modelValue': (next: Line[]) => emitted.update.push(next),
      onPick: (index: number, product: unknown) => emitted.pick.push([index, product]),
      ...props,
    }),
  })
  Object.entries(STUBS).forEach(([name, component]) => app.component(name, component))
  app.mount(root)

  const all = (node: FakeNode): FakeNode[] => [node, ...node.children.flatMap(all)].filter(item => item.type !== '#removed')
  const find = (testId: string) => all(root).find(node => node.props['data-testid'] === testId)
  const control = (testId: string) => find(testId)!
  const type = (testId: string, value: unknown) => (control(testId).props['onUpdate:modelValue'] as (value: unknown) => void)(value)
  const click = async (testId: string) => { (control(testId).props.onClick as () => void)(); await nextTick() }
  const resolvers = () => all(root).filter(node => typeof node.props.onResolve === 'function').map(node => node.props.onResolve as (product: unknown) => void)
  return { emitted, find, control, type, click, resolvers }
}

describe('LinesEditor template bindings', () => {
  const fields: Array<[string, keyof Line]> = [['name', 'name'], ['quantity', 'quantity'], ['price', 'priceUnit'], ['discount', 'discount']]

  it.each(fields)('writes what is typed in %s into its own line only', (testId, key) => {
    const first = line(1)
    const second = line(2)
    const { emitted, type } = mountEditor([first, second])
    type(`x-${testId}-1`, '12.5')
    expect(emitted.update).toEqual([[first, { ...second, [key]: '12.5' }]])
  })

  it('writes the first line when the first line is typed in', () => {
    const first = line(1)
    const second = line(2)
    const { emitted, type } = mountEditor([first, second])
    type('x-quantity-0', '7')
    expect(emitted.update).toEqual([[{ ...first, quantity: '7' }, second]])
  })

  it('writes a typed description of a text line, single and multi-line', () => {
    const first = line(1)
    const single = mountEditor([first], { textLine: () => ({ label: 'Note' }) })
    single.type('x-name-0', 'Section')
    expect(single.emitted.update).toEqual([[{ ...first, name: 'Section' }]])

    const multi = mountEditor([first], { textLine: () => ({ label: 'Note', multiline: true }) })
    multi.type('x-name-0', 'Two\nlines')
    expect(multi.emitted.update).toEqual([[{ ...first, name: 'Two\nlines' }]])
  })

  it('keeps a typed number as text', () => {
    const { emitted, type } = mountEditor([line(1)])
    type('x-quantity-0', 3)
    expect(emitted.update[0]![0]!.quantity).toBe('3')
  })

  it('reports the product picked in optional mode with its line', async () => {
    const product = { id: 5, name: 'Gas', unit_price: 3, currency: { name: 'SAR' } }
    const { emitted, click, resolvers } = mountEditor([line(1), line(2)], { productMode: 'optional' })
    expect(resolvers()).toHaveLength(0)
    await click('x-product-open-1')
    expect(resolvers()).toHaveLength(1)
    resolvers()[0]!(product)
    await nextTick()
    expect(emitted.pick).toEqual([[1, product]])
    expect(resolvers()).toHaveLength(0)
  })

  it('drops the product of its own line in optional mode', async () => {
    const { emitted, click } = mountEditor([line(1, { productId: 4, productName: 'Oil' }), line(2)], { productMode: 'optional' })
    await click('x-product-clear-0')
    expect(emitted.pick).toEqual([[0, null]])
  })

  it('reports the product picked in required mode with its line', async () => {
    const product = { id: 5, name: 'Gas', unit_price: 3, currency: { name: 'SAR' } }
    const { emitted, resolvers, click } = mountEditor([line(1), line(2, { productId: 4, productName: 'Oil' }), line(3)], { productMode: 'required' })
    expect(resolvers()).toHaveLength(2)
    resolvers()[1]!(product)
    expect(emitted.pick).toEqual([[2, product]])
    await click('x-product-clear-1')
    expect(emitted.pick[1]).toEqual([1, null])
  })
})
