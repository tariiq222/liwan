import * as Vue from 'vue'
import { h, nextTick } from 'vue'
import { beforeEach, describe, expect, it } from 'vitest'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from './helpers/hostRenderer'
import { loadShared, renderShared } from './helpers/renderShared'

// The suite has no DOM, so the host nodes learn the three things the tree asks of an element: take focus, find the
// editor's first control and report a box. Cards are laid out by grid column, so the connectors have real numbers.
let focused: (HostNode & { props: Record<string, any> }) | undefined
let columnDirection = 1
Object.assign(Object.getPrototypeOf(createHostNode()), {
  focus(this: HostNode & { props: Record<string, any> }) {
    focused = this
    // `focusin` bubbles.
    for (let node: HostNode | null = this; node; node = node.parent) (node.props.onFocusin as ((event: unknown) => void) | undefined)?.({ target: this })
  },
  contains(this: HostNode, other: HostNode) {
    return findNode(this, node => node === other) !== undefined
  },
  // Honours the selector's `:is(...)` tag list and its `:not([disabled])`.
  querySelector(this: HostNode, selector: string) {
    const match = selector.match(/^\[data-slot="flow-editor"\] :is\(([^)]+)\)(:not\(\[disabled\]\))?$/)
    if (!match) return null
    const [, list, skipsDisabled] = match
    const tags = list!.split(', ')
    const editor = findNode(this, node => node.props['data-slot'] === 'flow-editor')
    return (editor && findNode(editor, node => tags.includes(node.type!) && !(skipsDisabled && node.props.disabled))) ?? null
  },
  getBoundingClientRect(this: HostNode) {
    const column = (this.parent?.props.style as Record<string, number> | undefined)?.['--flow-column']
    if (this.props['data-slot'] !== 'flow-card' || !column) return { left: 0, right: 0, top: 0, height: 0 }
    const left = columnDirection * column * 300
    return { left, right: left + 200, top: 0, height: 40 }
  },
})

// What the tree asks of the browser beyond its own elements.
const observed = new Set<unknown>()
Object.assign(globalThis, {
  document: { get activeElement() { return focused } },
  ResizeObserver: class {
    observe(element: unknown) { observed.add(element) }
    unobserve(element: unknown) { observed.delete(element) }
    disconnect() { observed.clear() }
  },
})

const NODES = [
  {
    id: 'a', kind: 'service', label: 'Service A', addLabel: 'Add duration', children: [
      { id: 'a1', kind: 'duration', label: '45 min', children: [{ id: 'a1x', kind: 'price', label: 'Level 1' }] },
      { id: 'a2', kind: 'duration', label: '60 min', addLabel: 'Add price' },
    ],
  },
  { id: 'b', kind: 'service', label: 'Service B', disabled: true, addLabel: 'Add duration' },
  { id: 'c', kind: 'service', label: 'Service C', archived: true, addLabel: 'Add duration' },
]

const button = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: String },
  setup: (props, { attrs }) => () => h('button', attrs, props.label),
})

interface MountOptions {
  dir?: 'rtl' | 'ltr'
  hydrated?: boolean
  /** The first control of every editor is disabled. */
  lockedField?: boolean
}

function mount(props: Record<string, unknown> = {}, { dir = 'rtl', hydrated = true, lockedField = false }: MountOptions = {}) {
  columnDirection = dir === 'rtl' ? -1 : 1
  const emitted: unknown[][] = []
  const component = loadShared('FlowTree', {
    hydrated,
    globals: { useI18n: () => ({ t: (key: string) => (key === 'app.list.archived' ? 'Archived' : key), localeProperties: Vue.ref({ dir }) }) },
  })
  const state = Vue.reactive<Record<string, unknown>>({ nodes: NODES, label: 'Services', editing: null, ...props })
  const caller: { refuses: boolean, accept?: (id: string | null) => void } = { refuses: false }
  const root = createHostNode()
  const app = hostRenderer.createApp({
    render: () => h(component, {
      ...state,
      'onUpdate:editing': (id: string | null) => {
        if (caller.refuses) return
        state.editing = id
        caller.accept?.(id)
      },
      onEdit: (id: string) => emitted.push(['edit', id]),
      onAdd: (id: string | null) => emitted.push(['add', id]),
    }, {
      editor: ({ node, close }: { node: { id: string }, close: () => void }) => [
        lockedField ? h('input', { disabled: true }) : null,
        h('input', { 'data-field': node.id }),
        h('button', { 'data-done': '', onClick: close }, 'Done'),
      ],
      empty: () => h('p', 'Nothing yet'),
    }),
  })
  app.component('UButton', button)
  app.mount(root)

  const all = (predicate: (node: HostNode) => boolean) => findNodes(root, predicate) as (HostNode & { props: Record<string, any> })[]
  const items = () => all(node => node.props.role === 'treeitem')
  const item = (id: string) => items().find(node => node.props['data-node-id'] === id)!
  const ids = () => items().map(node => node.props['data-node-id'])
  const tabStops = () => items().filter(node => node.props.tabindex === 0).map(node => node.props['data-node-id'])
  const fields = () => all(node => 'data-field' in node.props).map(node => node.props['data-field'])
  const slot = (name: string) => all(node => node.props['data-slot'] === name)

  const flush = async () => { for (let tick = 0; tick < 3; tick += 1) await nextTick() }
  async function press(key: string, target: HostNode & { props: Record<string, any> } = focused!, handler = target) {
    let prevented = false
    handler.props.onKeydown({ key, target, currentTarget: handler, get defaultPrevented() { return prevented }, preventDefault: () => { prevented = true }, stopPropagation: () => {} })
    await flush()
    return prevented
  }
  async function click(node: HostNode & { props: Record<string, any> }, insideControl = false) {
    node.props.onClick({ target: { closest: () => (insideControl ? {} : null) }, stopPropagation: () => {} })
    await flush()
  }
  /** Whether pressing on the node would move focus to it (the browser's default for `mousedown`). */
  function pressKeepsFocus(node: HostNode & { props: Record<string, any> }) {
    let prevented = false
    node.props.onMousedown({ target: { closest: () => null }, preventDefault: () => { prevented = true } })
    return prevented
  }
  const focusedId = () => focused?.props['data-node-id']
  return { caller, state, emitted, all, items, item, ids, tabStops, fields, slot, press, click, pressKeepsFocus, flush, focusedId }
}

beforeEach(() => {
  focused = undefined
  observed.clear()
})

/** `NODES` with a new price under the 60 minute duration. */
const withNewPrice = () => NODES.map(node => node.id !== 'a' ? node : {
  ...node,
  children: node.children!.map(child => child.id !== 'a2' ? child : { ...child, children: [{ id: 'new', kind: 'price', label: 'New price' }] }),
})

describe('SharedFlowTree', () => {
  it('is one named tree with level, position, set size and expanded state, and one tab stop', () => {
    const tree = mount()
    expect(tree.all(node => node.props.role === 'tree')).toHaveLength(1)
    expect(tree.all(node => node.props.role === 'tree')[0]!.props['aria-label']).toBe('Services')
    expect(tree.ids()).toEqual(['a', 'a1', 'a1x', 'a2', 'b', 'c'])
    expect(tree.items().map(node => node.props['aria-level'])).toEqual([1, 2, 3, 2, 1, 1])
    expect(tree.item('a2').props).toMatchObject({ 'aria-posinset': 2, 'aria-setsize': 2 })
    expect(tree.item('a').props['aria-expanded']).toBe(true)
    expect(tree.item('a1x').props['aria-expanded']).toBeUndefined()
    expect(tree.item('b').props['aria-disabled']).toBe(true)
    // A node is named by what it shows; an archived one also says so to a screen reader.
    expect(tree.item('a').props['aria-label']).toBeUndefined()
    expect(findNode(tree.item('c'), node => node.props.class === 'sr-only')!.text).toBe('Archived')
    expect(tree.tabStops()).toEqual(['a'])
  })

  it.each([
    { dir: 'rtl' as const, inward: 'ArrowLeft', outward: 'ArrowRight' },
    { dir: 'ltr' as const, inward: 'ArrowRight', outward: 'ArrowLeft' },
  ])('moves focus with the arrows, Home and End following $dir', async ({ dir, inward, outward }) => {
    const tree = mount({}, { dir })
    tree.item('a').props.onFocusin()
    const walk = async (key: string) => {
      await tree.press(key, focused ?? tree.item('a'))
      return tree.focusedId()
    }
    expect(await walk(inward)).toBe('a1')
    expect(await walk(inward)).toBe('a1x')
    expect(await walk(outward)).toBe('a1')
    expect(await walk('ArrowDown')).toBe('a1x')
    expect(await walk('ArrowDown')).toBe('a2')
    expect(await walk('ArrowUp')).toBe('a1x')
    expect(await walk('End')).toBe('c')
    expect(await walk('Home')).toBe('a')
    expect(tree.tabStops()).toEqual(['a'])
    // The arrow away from the children collapses an expanded node, then the other one expands it again.
    await walk(outward)
    expect(tree.ids()).toEqual(['a', 'b', 'c'])
    expect(tree.item('a').props['aria-expanded']).toBe(false)
    await walk(inward)
    expect(tree.ids()).toContain('a1x')
  })

  it.each(['Enter', ' '])('opens the focused node with %j and Escape closes it with focus back on the node', async (key) => {
    const tree = mount()
    tree.item('a2').focus()
    await tree.press(key)
    expect(tree.emitted).toEqual([['edit', 'a2']])
    expect(tree.fields()).toEqual(['a2'])
    expect(focused?.props['data-field']).toBe('a2')
    // The editor's fields are not the node's name.
    expect(tree.items().find(node => node.props['data-node-id'] === 'a2')!.props['aria-label']).toBe('60 min')
    const editor = tree.slot('flow-editor')[0]!
    expect(await tree.press('Escape', focused!, editor)).toBe(true)
    expect(tree.fields()).toEqual([])
    expect(tree.state.editing).toBeNull()
    expect(tree.focusedId()).toBe('a2')
  })

  it('closes from the editor slot, leaves other keys to the controls and lets an unused Escape pass', async () => {
    const tree = mount({ editing: 'a2' })
    const editorItem = tree.item('a2')
    const field = tree.all(node => node.props['data-field'] === 'a2')[0]!
    // A key from a control inside the node never moves the tree.
    expect(await tree.press('ArrowDown', field, editorItem)).toBe(false)
    await tree.click(tree.all(node => 'data-done' in node.props)[0]!)
    expect(tree.fields()).toEqual([])
    expect(tree.focusedId()).toBe('a2')
    expect(await tree.press('Escape')).toBe(false)
  })

  it('edits one node at a time, by click as well', async () => {
    const tree = mount()
    const card = (id: string) => findNode(tree.item(id), node => node.props['data-slot'] === 'flow-card') as HostNode & { props: Record<string, any> }
    await tree.click(card('a1'))
    expect(tree.fields()).toEqual(['a1'])
    await tree.click(card('a2'))
    expect(tree.fields()).toEqual(['a2'])
    // A control the caller put inside the node keeps its click.
    await tree.click(card('a'), true)
    expect(tree.fields()).toEqual(['a2'])
    expect(tree.emitted).toEqual([['edit', 'a1'], ['edit', 'a2']])
  })

  it('a caller that refuses the change keeps the open editor and its focus', async () => {
    const tree = mount()
    const card = (id: string) => findNode(tree.item(id), node => node.props['data-slot'] === 'flow-card') as HostNode & { props: Record<string, any> }
    const fieldOf = (id: string) => tree.all(node => node.props['data-field'] === id)[0]!
    tree.item('a1').focus()
    await tree.press('Enter')
    const field = fieldOf('a1')
    tree.caller.refuses = true

    // Pressing another card does not move focus, and the click opens nothing.
    expect(tree.pressKeepsFocus(card('a2'))).toBe(true)
    await tree.click(card('a2'))
    expect(tree.fields()).toEqual(['a1'])
    expect(focused).toBe(field)

    // Enter on another node, reached with the keyboard, brings focus back into the editor.
    tree.item('a2').focus()
    await tree.press('Enter')
    expect(tree.fields()).toEqual(['a1'])
    expect(focused).toBe(field)

    expect(await tree.press('Escape', field, tree.slot('flow-editor')[0]!)).toBe(true)
    expect(tree.fields()).toEqual(['a1'])
    expect(focused).toBe(field)

    // Collapsing over the editor is a close too.
    await tree.click(findNode(tree.item('a'), node => node.props['data-slot'] === 'flow-toggle') as HostNode & { props: Record<string, any> })
    expect(tree.ids()).toContain('a1')
    expect(tree.fields()).toEqual(['a1'])
    expect(tree.emitted).toEqual([['edit', 'a1']])

    // The caller accepts the last request later (after its confirm): focus follows then.
    tree.state.editing = null
    await tree.flush()
    expect(tree.fields()).toEqual([])
    expect(tree.focusedId()).toBe('a1')
  })

  it('moves focus to the editor the caller accepts after first refusing it', async () => {
    const tree = mount({ editing: 'a1' })
    tree.caller.refuses = true
    tree.item('a2').focus()
    await tree.press('Enter')
    tree.state.editing = 'a2'
    await tree.flush()
    expect(focused?.props['data-field']).toBe('a2')
    expect(tree.emitted).toEqual([['edit', 'a2']])
  })

  it('draws one guide per ancestor in the list layout only', () => {
    const tree = mount()
    const guides = (id: string) => findNodes(tree.item(id), node => node.props['data-slot'] === 'flow-guide') as (HostNode & { props: Record<string, any> })[]
    expect(['a', 'a1', 'a1x'].map(id => guides(id).length)).toEqual([0, 1, 2])
    expect(guides('a1x').every(node => String(node.props.class).includes('md:hidden'))).toBe(true)
  })

  it('gives every level column the same width, for content and editor alike', async () => {
    const html = await renderShared('FlowTree', { nodes: NODES, label: 'Services', editing: 'a1' }, { editor: () => h('input') })
    expect(html).toContain('md:auto-cols-[var(--flow-column-width,16rem)]')
    expect(html).not.toMatch(/md:w-(?:\d|\[)/)
  })

  it('moves focus into the editor of a node the caller adds and opens', async () => {
    const tree = mount()
    tree.item('a2').focus()
    Object.assign(tree.state, { nodes: withNewPrice(), editing: 'new' })
    await tree.flush()
    expect(focused?.props['data-field']).toBe('new')
    // `edit` answers the reader's own request only.
    expect(tree.emitted).toEqual([])
  })

  it('opens the collapsed ancestors of a node the caller opens', async () => {
    const tree = mount()
    tree.item('a').focus()
    await tree.press('ArrowRight')
    expect(tree.ids()).toEqual(['a', 'b', 'c'])
    tree.state.editing = 'a1x'
    await tree.flush()
    expect(tree.ids()).toContain('a1x')
    expect(focused?.props['data-field']).toBe('a1x')
  })

  it('gives focus to the parent when a close removes the node', async () => {
    const tree = mount({ nodes: withNewPrice(), editing: null })
    tree.state.editing = 'new'
    await tree.flush()
    // The reader cancels; the caller accepts and drops the node it had added.
    tree.caller.accept = () => { tree.state.nodes = NODES }
    await tree.click(tree.all(node => 'data-done' in node.props)[0]!)
    expect(tree.ids()).not.toContain('new')
    expect(tree.focusedId()).toBe('a2')
  })

  it('refocuses the node when the caller closes the editor itself with focus inside', async () => {
    const tree = mount()
    tree.item('a2').focus()
    await tree.press('Enter')
    tree.state.editing = null
    await tree.flush()
    expect(tree.focusedId()).toBe('a2')
  })

  it('leaves focus alone when the caller closes an editor that does not hold it', async () => {
    const tree = mount({ editing: 'a2' })
    tree.item('b').focus()
    tree.state.editing = null
    await tree.flush()
    expect(tree.focusedId()).toBe('b')
  })

  it('enters the editor at its first enabled control', async () => {
    const tree = mount({}, { lockedField: true })
    tree.item('a2').focus()
    await tree.press('Enter')
    expect(focused?.props['data-field']).toBe('a2')
  })

  it('opens nothing and keeps its buttons disabled before hydration', async () => {
    const tree = mount({ addLabel: 'Add service' }, { hydrated: false })
    const buttons = ['flow-add', 'flow-add-root', 'flow-toggle'].flatMap(name => tree.slot(name) as (HostNode & { props: Record<string, any> })[])
    expect(buttons.every(node => node.props.disabled === true)).toBe(true)
    tree.item('a2').focus()
    await tree.press('Enter')
    expect(tree.fields()).toEqual([])
    expect(tree.emitted).toEqual([])
  })

  it('keeps focus where it is when the chevron is pressed', () => {
    const tree = mount()
    const toggle = tree.slot('flow-toggle')[0] as HostNode & { props: Record<string, any> }
    let prevented = false
    toggle.props.onMousedown({ preventDefault: () => { prevented = true } })
    expect(prevented).toBe(true)
  })

  it('stops observing the card of a removed node', async () => {
    const tree = mount()
    const card = findNode(tree.item('c'), node => node.props['data-slot'] === 'flow-card')!
    expect(observed.has(card)).toBe(true)
    tree.state.nodes = NODES.slice(0, 2)
    await tree.flush()
    expect(observed.has(card)).toBe(false)
  })

  it('hides a collapsed subtree, closes an editor inside it and keeps the tab stop visible', async () => {
    const tree = mount({ editing: 'a1x' })
    tree.item('a1x').focus()
    const toggle = findNode(tree.item('a'), node => node.props['data-slot'] === 'flow-toggle') as HostNode & { props: Record<string, any> }
    await tree.click(toggle)
    expect(tree.ids()).toEqual(['a', 'b', 'c'])
    expect(tree.state.editing).toBeNull()
    expect(tree.focusedId()).toBe('a')
    expect(tree.tabStops()).toEqual(['a'])
    // The collapsed node offers no add action.
    expect(tree.slot('flow-add')).toHaveLength(0)
  })

  it('offers add only where the caller allows it, never on a disabled or archived node', async () => {
    const tree = mount({ addLabel: 'Add service' })
    const adds = tree.slot('flow-add') as (HostNode & { props: Record<string, any> })[]
    expect(adds.map(node => node.text)).toEqual(['Add duration', 'Add price'])
    expect(adds.map(node => node.props.tabindex)).toEqual([0, -1])
    await tree.click(adds[0]!)
    await tree.click(tree.slot('flow-add-root')[0] as HostNode & { props: Record<string, any> })
    expect(tree.emitted).toEqual([['add', 'a'], ['add', null]])
  })

  it('does not open a disabled node', async () => {
    const tree = mount()
    tree.item('b').focus()
    await tree.press('Enter')
    expect(tree.fields()).toEqual([])
    expect(tree.emitted).toEqual([])
  })

  it('blocks every edit and add when readonly', async () => {
    const tree = mount({ readonly: true, addLabel: 'Add service', editing: 'a' })
    expect(tree.fields()).toEqual([])
    expect(tree.slot('flow-add')).toHaveLength(0)
    expect(tree.slot('flow-add-root')).toHaveLength(0)
    tree.item('a2').focus()
    await tree.press('Enter')
    await tree.click(findNode(tree.item('a2'), node => node.props['data-slot'] === 'flow-card') as HostNode & { props: Record<string, any> })
    expect(tree.fields()).toEqual([])
    expect(tree.emitted).toEqual([])
  })

  it.each(['rtl' as const, 'ltr' as const])('joins each child to its parent with a curve from the reading-direction edge in %s', async (dir) => {
    const tree = mount({}, { dir })
    await nextTick()
    const paths = tree.all(node => node.type === 'path').map(node => node.props.d as string)
    expect(paths).toHaveLength(3)
    // Parent in column 1, child in column 2: the curve leaves the parent's far edge and ends on the child's near edge.
    expect(paths[0]).toBe(dir === 'rtl' ? 'M -300 20 C -350 20 -350 20 -400 20' : 'M 500 20 C 550 20 550 20 600 20')
  })

  it('shows the empty slot and the root add action for an empty tree', () => {
    const tree = mount({ nodes: [], addLabel: 'Add service' })
    expect(tree.all(node => node.props.role === 'tree')).toHaveLength(0)
    expect(tree.all(node => node.text === 'Nothing yet')).toHaveLength(1)
    expect(tree.slot('flow-add-root')).toHaveLength(1)
  })

  it('is an indented list below 768px with the same roles: columns and curves are md-only', async () => {
    const html = await renderShared('FlowTree', { nodes: NODES, label: 'Services' })
    expect(html).toMatch(/<ul role="tree"[^>]*class="[^"]*\bflex flex-col\b[^"]*\bmd:grid\b/)
    expect(html.match(/role="treeitem"/g)).toHaveLength(6)
    expect(html).toMatch(/<svg[^>]*class="[^"]*\bhidden\b[^"]*\bmd:block\b/)
    const item = html.match(/<li[^>]*data-node-id="a1x"[^>]*>/)![0]
    expect(item).toContain('ps-[calc(var(--flow-depth)*1.5rem)]')
    expect(item).toContain('md:ps-0')
    expect(item).toContain('--flow-depth:2')
  })

  it('places each level in its own column and lets a parent span the rows of its subtree', async () => {
    const html = await renderShared('FlowTree', { nodes: NODES, label: 'Services' })
    const style = (id: string) => html.match(new RegExp(`<li[^>]*data-node-id="${id}"[^>]*style="([^"]*)"`))![1]
    expect(style('a')).toContain('--flow-column:1;--flow-row:1;--flow-span:2')
    expect(style('a1x')).toContain('--flow-column:3;--flow-row:1')
    expect(style('a2')).toContain('--flow-column:2;--flow-row:2')
    expect(style('b')).toContain('--flow-row:3')
  })
})
