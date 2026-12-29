import * as Vue from 'vue'
import { h, nextTick } from 'vue'
import { beforeEach, describe, expect, it } from 'vitest'
import { useFlowBoardView } from '../app/composables/useFlowBoardView'
import * as flowBoard from '../app/utils/flowBoard'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from './helpers/hostRenderer'
import { loadShared, renderShared, type SharedRenderOptions } from './helpers/renderShared'

type Node = HostNode & { props: Record<string, any>, listeners?: Record<string, ((event: any) => void)[]> }

// The suite has no DOM, so the host nodes learn what the board asks of an element: focus, attributes, listeners and a box.
// Every node is 200 by 40, the viewport is 1000 by 600 and the panel is 300 wide.
const VIEWPORT = { width: 1000, height: 600 }
const PANEL_WIDTH = 300
let focused: Node | undefined
/** What the browser decides for a focused element: true after a key, false after a pointer. */
let focusVisible = true
const captured = new Set<number>()

const slotOf = (node: Node) => node.props['data-slot']
function boxOf(node: Node) {
  if (slotOf(node) === 'flow-viewport') return VIEWPORT
  if (slotOf(node) === 'flow-panel') return { width: PANEL_WIDTH, height: VIEWPORT.height }
  return { width: 200, height: 40 }
}
const isStop = (node: HostNode) => 'data-flow-stop' in node.props

const prototype = Object.getPrototypeOf(createHostNode())
Object.assign(prototype, {
  // Vue never makes a DOM element reactive; a host node is a plain object, so it says so itself.
  __v_skip: true,
  focus(this: Node) {
    focused = this
    fire(this, 'focusin')
  },
  matches(selector: string) {
    if (selector !== ':focus-visible') throw new Error(`unexpected selector ${selector}`)
    return focusVisible
  },
  contains(this: Node, other: HostNode) { return findNode(this, node => node === other) !== undefined },
  getAttribute(this: Node, name: string) { return this.props[name] ?? null },
  hasAttribute(this: Node, name: string) { return this.props[name] !== undefined },
  querySelectorAll(this: Node, selector: string) {
    if (selector !== '[data-flow-stop]') throw new Error(`unexpected selector ${selector}`)
    return findNodes(this, isStop)
  },
  closest(this: Node, selector: string) {
    // A tag, `[name]` or `[name="value"]`.
    const matches = selector.split(', ').map((part) => {
      const [, name, value] = part.match(/^\[([\w-]+)(?:="([^"]+)")?\]$/) ?? []
      return (node: Node) => (name ? node.props?.[name] !== undefined && (value === undefined || node.props[name] === value) : node.type === part)
    })
    for (let node: Node | null = this; node; node = node.parent as Node | null) if (matches.some(match => match(node!))) return node
    return null
  },
  addEventListener(this: Node, type: string, listener: (event: any) => void) {
    this.listeners ??= {}
    ;(this.listeners[type] ??= []).push(listener)
  },
  removeEventListener(this: Node, type: string, listener: (event: any) => void) {
    if (this.listeners?.[type]) this.listeners[type] = this.listeners[type]!.filter(entry => entry !== listener)
  },
  setPointerCapture(id: number) { captured.add(id) },
  getBoundingClientRect() { return { left: 0, top: 0 } },
})
for (const [name, side] of [['offsetWidth', 'width'], ['clientWidth', 'width'], ['offsetHeight', 'height'], ['clientHeight', 'height']] as const) {
  Object.defineProperty(prototype, name, { configurable: true, get(this: Node) { return boxOf(this)[side] } })
}

const observed = new Set<unknown>()
/** A browser reports a box after the frame that drew it; while held, none is reported. */
let measuringHeld = false
/** Reports every box, those held back included. */
let reportBoxes = () => {}
Object.assign(globalThis, {
  document: { get activeElement() { return focused } },
  ResizeObserver: class {
    constructor(private readonly report: (entries: { target: unknown }[]) => void) {
      reportBoxes = () => report([...observed].map(target => ({ target })))
    }
    observe(target: unknown) {
      observed.add(target)
      if (!measuringHeld) this.report([{ target }])
    }
    unobserve(target: unknown) { observed.delete(target) }
    disconnect() { observed.clear() }
  },
})

/** Runs the handlers of `type` from the target up, as the DOM bubbles them. */
function fire(target: Node, type: string, fields: Record<string, unknown> = {}) {
  let stopped = false
  let prevented = false
  const event = {
    type, target, currentTarget: target as Node,
    get defaultPrevented() { return prevented },
    preventDefault: () => { prevented = true },
    stopPropagation: () => { stopped = true },
    ...fields,
  }
  const path: Node[] = []
  for (let node: Node | null = target; node; node = node.parent as Node | null) path.push(node)
  const name = `on${type[0]!.toUpperCase()}${type.slice(1)}`
  const run = (node: Node, handlers: unknown) => {
    event.currentTarget = node
    for (const handler of [handlers].flat()) (handler as ((event: unknown) => void) | undefined)?.(event)
  }
  for (const node of [...path].reverse()) if (!stopped) run(node, node.props[`${name}Capture`])
  for (const node of path) {
    if (stopped) break
    run(node, node.props[name])
    run(node, node.listeners?.[type])
  }
  return prevented
}

const NODES = [
  { id: 'start', kind: 'start', label: 'Message arrives', fixed: true },
  { id: 'rule', kind: 'rule', label: 'Rule', port: true, target: true },
  { id: 'end', kind: 'end', label: 'Inbox', target: true },
]
const EDGES = [
  { from: 'start', to: 'rule' },
  { from: 'rule', to: 'end', label: 'If it does not match', addLabel: 'Add a rule' },
]

const button = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: String },
  setup: (props, { attrs }) => () => h('button', attrs, props.label),
})
const tooltip = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => slots.default?.() })

interface MountOptions { dir?: 'rtl' | 'ltr', hydrated?: boolean, wide?: boolean }

function boardOptions({ dir = 'ltr', hydrated = true, wide = true }: MountOptions = {}): SharedRenderOptions {
  return {
    hydrated,
    modules: { '../../../utils/flowBoard': flowBoard, '@vueuse/core': { useMediaQuery: () => Vue.ref(wide) } },
    globals: {
      useFlowBoardView,
      useI18n: () => ({
        t: (key: string, params: Record<string, string> = {}) => [key, ...Object.values(params)].join(' '),
        localeProperties: Vue.ref({ dir }),
      }),
    },
  }
}

const flush = async () => { for (let tick = 0; tick < 5; tick += 1) await nextTick() }

async function mount(props: Record<string, unknown> = {}, options: MountOptions = {}) {
  const emitted: unknown[][] = []
  const component = loadShared('FlowBoard', boardOptions(options))
  const state = Vue.reactive<Record<string, unknown>>({ nodes: NODES, edges: EDGES, positions: {}, label: 'Journey', selected: null, ...props })
  const caller = { refuses: false }
  const exposed = Vue.ref<{ start: () => void }>()
  const root = createHostNode() as Node
  const app = hostRenderer.createApp({
    render: () => h(component, {
      ...state,
      'ref': exposed,
      'onUpdate:selected': (id: string | null) => {
        emitted.push(['select', id])
        if (!caller.refuses) state.selected = id
      },
      onMove: (id: string, point: unknown) => emitted.push(['move', id, point]),
      onConnect: (from: string, to: string) => emitted.push(['connect', from, to]),
      onAdd: (edge: unknown) => emitted.push(['add', edge]),
      onArrange: () => emitted.push(['arrange']),
    }, {
      // The rule has two stops of its own; the other nodes are one stop each.
      node: ({ node, stop, open }: { node: { id: string, label: string }, stop: (id: string) => Record<string, unknown>, open: (id: string) => void }) => node.id === 'rule'
        ? [h('div', stop('rule.when'), 'When'), h('div', stop('rule.then'), 'Then'), h('span', { 'data-shortcut': '', 'onClick': () => open('rule.then') }, 'Team')]
        : h('p', node.label),
      panel: ({ close }: { close: () => void }) => [h('input', { 'data-field': '' }), h('button', { 'data-close': '', onClick: close }, 'Done')],
      empty: () => h('p', 'Nothing yet'),
    }),
  })
  app.component('UButton', button)
  app.component('UTooltip', tooltip)
  app.mount(root)
  await flush()

  const all = (predicate: (node: Node) => boolean) => findNodes(root, predicate as (node: HostNode) => boolean) as Node[]
  const slot = (name: string) => all(node => slotOf(node) === name)
  const node = (id: string) => slot('flow-node').find(entry => entry.props['data-node-id'] === id)!
  const stops = () => all(isStop)
  const stop = (id: string) => stops().find(entry => entry.props['data-flow-stop'] === id)!
  const field = () => all(entry => 'data-field' in entry.props)[0]
  const place = (id: string) => [node(id).props.style['--flow-x'], node(id).props.style['--flow-y']]
  const tabStops = () => stops().filter(entry => entry.props.tabindex === 0).map(entry => entry.props['data-flow-stop'])
  const focusedStop = () => focused?.props['data-flow-stop']
  async function press(key: string, target = focused!) {
    const prevented = fire(target, 'keydown', { key })
    await flush()
    return prevented
  }
  async function click(target: Node) {
    fire(target, 'click')
    await flush()
  }
  /** One pointer from `from`, through every point, released at the last one, followed by the browser's click. */
  async function drag(target: Node, from: [number, number], ...to: [number, number][]) {
    const pointer = (point: [number, number]) => ({ pointerId: 1, isPrimary: true, button: 0, clientX: point[0], clientY: point[1] })
    fire(target, 'pointerdown', pointer(from))
    for (const point of to) fire(target, 'pointermove', pointer(point))
    await flush()
    fire(target, 'pointerup', pointer(to.at(-1) ?? from))
    fire(target, 'click')
    await flush()
  }
  return { app, state, caller, exposed, emitted, all, slot, node, stops, stop, field, place, tabStops, focusedStop, press, click, drag }
}

/** Where a logical point of the board is on the screen. */
function onScreen(world: Node, x: number, y: number): [number, number] {
  const [viewX, viewY, scale] = ['--flow-view-x', '--flow-view-y', '--flow-scale'].map(name => Number.parseFloat(world.props.style[name]))
  return [viewX! + x * scale!, viewY! + y * scale!]
}

beforeEach(() => {
  focused = undefined
  focusVisible = true
  measuringHeld = false
  observed.clear()
  captured.clear()
})

describe('SharedFlowBoard', () => {
  it('is one named region with a single tab stop that walks the stops in node order', async () => {
    const board = await mount()
    const regions = board.all(node => node.props.role === 'region')
    expect(regions.map(node => node.props['aria-label'])).toEqual(['Journey'])
    // A node whose content binds no stop is one itself.
    expect(board.stops().map(node => node.props['data-flow-stop'])).toEqual(['start', 'rule.when', 'rule.then', 'end'])
    expect(board.stops().every(node => node.props.role === 'button')).toBe(true)
    expect(board.tabStops()).toEqual(['start'])

    board.stop('start').focus()
    const walk = async (key: string) => {
      await board.press(key)
      return board.focusedStop()
    }
    expect(await walk('ArrowDown')).toBe('rule.when')
    expect(await walk('ArrowRight')).toBe('rule.then')
    expect(await walk('ArrowDown')).toBe('end')
    expect(await walk('ArrowDown')).toBe('end')
    expect(await walk('ArrowUp')).toBe('rule.then')
    expect(await walk('Home')).toBe('start')
    expect(await walk('End')).toBe('end')
    expect(board.tabStops()).toEqual(['end'])
  })

  it('follows the reading direction with the side arrows', async () => {
    const board = await mount({}, { dir: 'rtl' })
    board.stop('start').focus()
    await board.press('ArrowLeft')
    expect(board.focusedStop()).toBe('rule.when')
    await board.press('ArrowRight')
    expect(board.focusedStop()).toBe('start')
  })

  it('reveals a stop focused by key, also after a press nobody released, and never one focused by a pointer', async () => {
    const board = await mount({ positions: { end: { x: 0, y: 5000 } } })
    const world = board.slot('flow-world')[0]!
    const view = () => onScreen(world, 0, 0)
    const before = view()
    // Released outside the board, or a right click whose release macOS never sends.
    fire(board.slot('flow-viewport')[0]!, 'pointerdown', { pointerId: 1, isPrimary: true, button: 0, clientX: 900, clientY: 500 })
    board.stop('end').focus()
    await flush()
    const revealed = view()
    expect(revealed).not.toEqual(before)

    focusVisible = false
    board.stop('start').focus()
    await flush()
    expect(view()).toEqual(revealed)
  })

  it('reveals a step added and selected at once as soon as it is measured', async () => {
    const board = await mount()
    const world = board.slot('flow-world')[0]!
    const before = onScreen(world, 0, 0)
    measuringHeld = true
    board.state.positions = { late: { x: 0, y: 5000 } }
    board.state.nodes = [...NODES, { id: 'late', kind: 'rule', label: 'New rule' }]
    board.state.selected = 'late'
    await flush()
    expect(onScreen(world, 0, 0)).toEqual(before)

    reportBoxes()
    await flush()
    const [x, y] = onScreen(world, 0, 5000)
    expect(x).toBeLessThan(VIEWPORT.width - PANEL_WIDTH)
    expect(y).toBeGreaterThan(0)
    expect(y).toBeLessThan(VIEWPORT.height)

    // Once: another box does not pull the view back.
    fire(board.slot('flow-viewport')[0]!, 'wheel', { deltaX: 0, deltaY: 900, deltaMode: 0, clientX: 0, clientY: 0 })
    reportBoxes()
    await flush()
    expect(onScreen(world, 0, 5000)[1]).toBe(y - 900)
  })

  it('forgets a step that was closed before it was measured', async () => {
    const board = await mount()
    const world = board.slot('flow-world')[0]!
    const before = onScreen(world, 0, 0)
    measuringHeld = true
    board.state.positions = { late: { x: 0, y: 5000 } }
    board.state.nodes = [...NODES, { id: 'late', kind: 'rule', label: 'New rule' }]
    board.state.selected = 'late'
    await flush()
    board.state.selected = null
    await flush()
    reportBoxes()
    await flush()
    expect(onScreen(world, 0, 0)).toEqual(before)
  })

  it('keeps a tab stop when the focused node goes', async () => {
    const board = await mount()
    board.stop('end').focus()
    await flush()
    board.state.nodes = NODES.slice(0, 2)
    await flush()
    expect(board.tabStops()).toEqual(['start'])
  })

  it.each(['Enter', ' '])('%j on a stop asks to select it, and a refusing caller keeps selection and focus', async (key) => {
    const board = await mount()
    board.stop('rule.when').focus()
    expect(await board.press(key)).toBe(true)
    expect(board.state.selected).toBe('rule.when')
    expect(board.stop('rule.when').props['aria-expanded']).toBe(true)
    expect(slotOf(focused!)).toBe('flow-panel')

    board.caller.refuses = true
    board.stop('end').focus()
    await board.press(key)
    expect(board.emitted).toEqual([['select', 'rule.when'], ['select', 'end']])
    expect(board.state.selected).toBe('rule.when')
    expect(board.focusedStop()).toBe('end')

    // The caller accepts later, after its own question: focus follows then.
    board.state.selected = 'end'
    await flush()
    expect(slotOf(focused!)).toBe('flow-panel')
  })

  it('content may open a stop from another place without being one itself', async () => {
    const board = await mount()
    const shortcut = () => board.all(node => 'data-shortcut' in node.props)[0]!
    expect(board.stops().map(node => node.props['data-flow-stop'])).toEqual(['start', 'rule.when', 'rule.then', 'end'])
    await board.click(shortcut())
    expect(board.state.selected).toBe('rule.then')
    expect(slotOf(focused!)).toBe('flow-panel')
    await board.press('Escape')
    expect(board.focusedStop()).toBe('rule.then')

    const early = await mount({}, { hydrated: false })
    await early.click(early.all(node => 'data-shortcut' in node.props)[0]!)
    expect(early.emitted).toEqual([])
  })

  it('a press on the board leaves the focus in an open panel until the caller answers', async () => {
    const board = await mount({ selected: 'end' })
    board.caller.refuses = true
    board.field()!.focus()
    expect(fire(board.stop('start'), 'mousedown')).toBe(true)
    await board.click(board.stop('start'))
    expect(focused).toBe(board.field())
  })

  it('Escape closes the panel and returns focus to the stop that opened it', async () => {
    const board = await mount()
    board.stop('rule.then').focus()
    await board.press('Enter')
    board.field()!.focus()
    expect(await board.press('Escape')).toBe(true)
    expect(board.state.selected).toBeNull()
    expect(board.slot('flow-panel')).toHaveLength(0)
    expect(board.focusedStop()).toBe('rule.then')
    // An Escape with nothing to close belongs to the page.
    expect(await board.press('Escape')).toBe(false)

    await board.press('Enter')
    await board.click(board.all(node => 'data-close' in node.props)[0]!)
    expect(board.focusedStop()).toBe('rule.then')
  })

  it('a refused Escape keeps the panel and its focus, and a control may keep Escape for itself', async () => {
    const board = await mount({ selected: 'end' })
    board.caller.refuses = true
    const field = board.field()!
    field.focus()
    await board.press('Escape')
    expect(board.slot('flow-panel')).toHaveLength(1)
    expect(focused).toBe(field)

    field.props.onKeydown = (event: Event) => event.preventDefault()
    await board.press('Escape', field)
    expect(board.emitted).toEqual([['select', null]])
  })

  it.each([
    ['a field whose list is open', { 'aria-expanded': 'true' }, {}],
    ['a field inside an open popup', {}, { 'data-state': 'open' }],
  ])('Escape belongs to %s in the panel', async (_name, own, around) => {
    const board = await mount({ selected: 'end' })
    const field = board.field()!
    const holder = createHostNode('div') as Node
    Object.assign(holder.props, around)
    Object.assign(field.props, own)
    const form = field.parent!
    form.children.splice(form.children.indexOf(field), 1, holder)
    Object.assign(holder, { parent: form, children: [field] })
    field.parent = holder
    field.focus()
    expect(await board.press('Escape')).toBe(false)
    expect(board.emitted).toEqual([])

    // The same key closes the panel once nothing is open.
    Object.assign(holder.props, { 'data-state': undefined })
    Object.assign(field.props, { 'aria-expanded': 'false' })
    expect(await board.press('Escape')).toBe(true)
    expect(board.emitted).toEqual([['select', null]])
  })

  it('Escape on the open stop itself still closes the panel', async () => {
    const board = await mount({ selected: 'end' })
    expect(board.stop('end').props['aria-expanded']).toBe(true)
    board.stop('end').focus()
    expect(await board.press('Escape')).toBe(true)
    expect(board.state.selected).toBeNull()
  })

  it('takes no focus for a selection the caller makes, and gives it back when the caller closes a focused panel', async () => {
    const board = await mount()
    board.state.selected = 'end'
    await flush()
    expect(focused).toBeUndefined()
    board.field()!.focus()
    board.state.selected = null
    await flush()
    expect(board.focusedStop()).toBe('end')
  })

  it('a pointer move under 4px is a click; past it emits move once with rounded logical coordinates and selects nothing', async () => {
    const board = await mount({ positions: { rule: { x: 10, y: 300 } } })
    await board.drag(board.stop('rule.when'), [500, 300], [502, 302])
    expect(board.emitted).toEqual([['select', 'rule.when']])
    expect(captured.size).toBe(0)

    board.emitted.length = 0
    board.state.selected = null
    await flush()
    await board.drag(board.stop('rule.when'), [500, 300], [520, 310], [560.4, 330.2])
    expect(board.emitted).toEqual([['move', 'rule', { x: 70, y: 330 }]])
    expect(captured.has(1)).toBe(true)
  })

  it('emits the mirrored x in a right-to-left board and divides the distance by the zoom', async () => {
    const board = await mount({ positions: { rule: { x: 10, y: 300 } } }, { dir: 'rtl' })
    expect(board.place('rule')).toEqual(['-10px', '300px'])
    await board.drag(board.stop('rule.when'), [500, 300], [560, 330])
    expect(board.emitted).toEqual([['move', 'rule', { x: -50, y: 330 }]])

    const zoomOut = board.all(node => node.props['data-value'] === 'zoomOut')[0]!
    await board.click(zoomOut)
    const scale = Number.parseFloat(board.slot('flow-world')[0]!.props.style['--flow-scale'])
    expect(scale).toBeLessThan(1)
    board.emitted.length = 0
    await board.drag(board.stop('rule.when'), [500, 300], [500, 330])
    expect(board.emitted).toEqual([['move', 'rule', { x: 10, y: Math.round(300 + 30 / scale) }]])
  })

  it('never moves a fixed node, and a cancelled drag emits nothing', async () => {
    const board = await mount()
    await board.drag(board.stop('start'), [500, 20], [600, 200])
    const pointer = (x: number) => ({ pointerId: 1, isPrimary: true, button: 0, clientX: x, clientY: 0 })
    fire(board.node('end'), 'pointerdown', pointer(0))
    fire(board.node('end'), 'pointermove', pointer(90))
    fire(board.node('end'), 'pointercancel', pointer(90))
    await flush()
    expect(board.place('end')).toEqual(['0px', '208px'])
    expect(board.emitted.filter(([name]) => name === 'move')).toEqual([])
  })

  it('a second finger turns a drag into a pinch', async () => {
    const board = await mount()
    const world = board.slot('flow-world')[0]!
    const finger = (pointerId: number, clientX: number) => ({ pointerId, isPrimary: pointerId === 1, button: 0, clientX, clientY: 100 })
    const before = Number.parseFloat(world.props.style['--flow-scale'])
    fire(board.node('rule'), 'pointerdown', finger(1, 400))
    fire(board.node('rule'), 'pointermove', finger(1, 420))
    fire(board.slot('flow-viewport')[0]!, 'pointerdown', finger(2, 520))
    fire(board.slot('flow-viewport')[0]!, 'pointermove', finger(2, 470))
    fire(board.node('rule'), 'pointerup', finger(1, 420))
    fire(board.slot('flow-viewport')[0]!, 'pointerup', finger(2, 470))
    await flush()
    expect(Number.parseFloat(world.props.style['--flow-scale'])).toBeCloseTo(before / 2)
    expect(board.emitted).toEqual([])
  })

  it('pans with the wheel and a background drag, and zooms with ctrl or meta and the wheel', async () => {
    const board = await mount()
    const viewport = board.slot('flow-viewport')[0]!
    const world = board.slot('flow-world')[0]!
    const start = onScreen(world, 0, 0)
    expect(fire(viewport, 'wheel', { deltaX: 10, deltaY: 30, deltaMode: 0, clientX: 0, clientY: 0 })).toBe(true)
    await flush()
    expect(onScreen(world, 0, 0)).toEqual([start[0] - 10, start[1] - 30])

    await board.drag(viewport, [900, 500], [910, 530])
    expect(onScreen(world, 0, 0)).toEqual(start)

    for (const modifier of ['ctrlKey', 'metaKey']) {
      const scale = Number.parseFloat(world.props.style['--flow-scale'])
      fire(viewport, 'wheel', { deltaX: 0, deltaY: 10, deltaMode: 0, clientX: 500, clientY: 0, [modifier]: true })
      await flush()
      expect(Number.parseFloat(world.props.style['--flow-scale'])).toBeLessThan(scale)
    }
    expect(board.emitted).toEqual([])
  })

  it.each([
    { name: 'on a phone', props: {}, options: { wide: false }, stop: 'rule.when' },
    { name: 'in a readonly board', props: { readonly: true }, options: {}, stop: 'rule.when' },
    { name: 'on a fixed node', props: {}, options: {}, stop: 'start' },
  ])('a drag from a node that stays in place pans the board $name, and a tap still opens it', async ({ props, options, stop }) => {
    const board = await mount(props, options)
    const world = board.slot('flow-world')[0]!
    const before = onScreen(world, 0, 0)
    await board.drag(board.stop(stop), [500, 300], [502, 302])
    expect(board.emitted).toEqual([['select', stop]])
    expect(captured.size).toBe(0)

    board.emitted.length = 0
    board.state.selected = null
    await flush()
    expect(onScreen(world, 0, 0)).toEqual(before)
    await board.drag(board.stop(stop), [500, 300], [510, 280], [530, 240])
    expect(onScreen(world, 0, 0)).toEqual([before[0] + 30, before[1] - 60])
    expect(captured.has(1)).toBe(true)
    expect(board.emitted).toEqual([])
  })

  it('a node being dragged and a port do not pan the board', async () => {
    const board = await mount()
    const world = board.slot('flow-world')[0]!
    const before = onScreen(world, 0, 0)
    await board.drag(board.stop('rule.when'), [500, 300], [560, 330])
    await board.drag(board.slot('flow-port')[0]!, [500, 300], [560, 330])
    expect(onScreen(world, 0, 0)).toEqual(before)
  })

  it('a drag from a port onto a target emits connect; a drop anywhere else emits nothing', async () => {
    const nodes = [NODES[0], NODES[1], { ...NODES[2]!, id: 'plain', target: false }, NODES[2]]
    const board = await mount({ nodes })
    const world = board.slot('flow-world')[0]!
    const port = findNode(board.node('rule'), node => node.props['data-slot'] === 'flow-port') as Node
    const from = onScreen(world, 0, 144)
    await board.drag(port, from, onScreen(world, 40, 330))
    expect(board.emitted).toEqual([['connect', 'rule', 'end']])

    board.emitted.length = 0
    // Empty board, a node that takes no connection, the node itself, a press without a drag.
    await board.drag(port, from, onScreen(world, 400, 330))
    await board.drag(port, from, onScreen(world, 0, 220))
    await board.drag(port, from, onScreen(world, 0, 110))
    await board.drag(port, from)
    expect(board.emitted).toEqual([])
  })

  it('a drop outside the visible board connects nothing', async () => {
    const board = await mount({ positions: { end: { x: 0, y: 5000 } } })
    const world = board.slot('flow-world')[0]!
    const port = findNode(board.node('rule'), node => node.props['data-slot'] === 'flow-port') as Node
    await board.drag(port, onScreen(world, 0, 144), onScreen(world, 0, 5010))
    expect(board.emitted).toEqual([])
  })

  it('the plus on an edge emits add with that edge', async () => {
    const board = await mount()
    const adds = board.slot('flow-add')
    expect(adds).toHaveLength(1)
    // The name says which connection it is, for a reader who does not see the drawing.
    expect(adds[0]!.props['aria-label']).toContain('Add a rule Rule')
    await board.click(adds[0]!)
    expect(board.emitted).toEqual([['add', { from: 'rule', to: 'end' }]])
    // It is in the tab order only beside the node that holds the tab stop.
    expect(adds[0]!.props.tabindex).toBe(-1)
    board.stop('rule.when').focus()
    await flush()
    expect(board.slot('flow-add')[0]!.props.tabindex).toBe(0)
  })

  it('readonly: no drag, no port, no plus, and stops still open the panel', async () => {
    const board = await mount({ readonly: true })
    expect(board.slot('flow-port')).toHaveLength(0)
    expect(board.slot('flow-add')).toHaveLength(0)
    expect(board.all(node => node.props['data-value'] === 'arrange')).toHaveLength(0)
    expect(board.slot('flow-node').some(node => node.props['data-draggable'])).toBe(false)
    await board.drag(board.stop('rule.when'), [500, 300], [600, 400])
    expect(board.emitted.filter(([name]) => name === 'move')).toEqual([])
    board.stop('end').focus()
    await board.press('Enter')
    expect(board.state.selected).toBe('end')
    expect(board.slot('flow-panel')).toHaveLength(1)
  })

  it('below 768px stored positions are ignored and the panel is full width', async () => {
    const board = await mount({ positions: { rule: { x: 400, y: 900 } }, selected: 'rule.when' }, { wide: false })
    expect(NODES.map(node => board.place(node.id))).toEqual([['0px', '0px'], ['0px', '104px'], ['0px', '208px']])
    expect(board.slot('flow-node').some(node => node.props['data-draggable'])).toBe(false)
    expect(board.all(node => node.props['data-value'] === 'arrange')).toHaveLength(0)
    // The width is CSS, so the server draws the panel the client keeps; what it covers leaves the tab order.
    expect(board.slot('flow-panel')[0]!.props.class).toMatch(/\bw-full\b.*\bmd:w-/)
    expect(board.slot('flow-viewport')[0]!.props.inert).toBe(true)
  })

  it('nothing is draggable and every button is disabled before hydration', async () => {
    const board = await mount({ selected: 'end' }, { hydrated: false })
    const ownButtons = board.all(node => node.type === 'button' && !('data-close' in node.props))
    expect(ownButtons.length).toBeGreaterThan(0)
    expect(ownButtons.every(node => node.props.disabled === true)).toBe(true)
    expect(board.slot('flow-node').some(node => node.props['data-draggable'])).toBe(false)
    expect(board.slot('flow-port')).toHaveLength(0)
    await board.drag(board.node('rule'), [500, 300], [600, 400])
    await board.click(board.stop('start'))
    expect(board.emitted).toEqual([])
  })

  it('highlighted dims every node outside the set', async () => {
    const board = await mount({ highlighted: ['start', 'end'] })
    const dimmed = () => board.slot('flow-node').filter(node => node.props['data-dimmed']).map(node => node.props['data-node-id'])
    expect(dimmed()).toEqual(['rule'])
    board.state.highlighted = []
    await flush()
    expect(dimmed()).toEqual(['start', 'rule', 'end'])
    board.state.highlighted = null
    await flush()
    expect(dimmed()).toEqual([])
  })

  it('draws one connector per edge between drawn nodes and says its label', async () => {
    const board = await mount({ edges: [...EDGES, { from: 'end', to: 'gone' }] })
    expect(board.slot('flow-connector').map(node => node.props.d)).toEqual([
      'M 0 40 C 0 80 0 64 0 104',
      'M 0 144 C 0 184 0 168 0 208',
    ])
    expect(board.slot('flow-edge-label').map(node => node.text)).toEqual(['If it does not match'])
  })

  it('frames the drawn nodes at the start and again when asked, beside an open panel', async () => {
    const board = await mount({ positions: { gone: { x: 9000, y: 9000 } } })
    const world = board.slot('flow-world')[0]!
    expect(onScreen(world, 0, 0)[0]).toBe(500)
    board.state.selected = 'end'
    await flush()
    await board.click(board.all(node => node.props['data-value'] === 'fit')[0]!)
    expect(onScreen(world, 0, 0)[0]).toBe((VIEWPORT.width - PANEL_WIDTH) / 2)
  })

  it('opens at a readable scale from the top, and the fit button frames everything', async () => {
    const board = await mount({ positions: { end: { x: 0, y: 5000 } } })
    const world = board.slot('flow-world')[0]!
    const scale = () => Number.parseFloat(world.props.style['--flow-scale'])
    expect(scale()).toBe(1)
    expect(onScreen(world, 0, 0)).toEqual([500, 32])
    await board.click(board.all(node => node.props['data-value'] === 'fit')[0]!)
    expect(scale()).toBe(flowBoard.FLOW_BOARD_MIN_ZOOM)
  })

  it('starts over with the first view when the caller arranged the steps, waiting for the new ones', async () => {
    const board = await mount({ positions: { end: { x: 0, y: 5000 } } })
    const world = board.slot('flow-world')[0]!
    await board.click(board.all(node => node.props['data-value'] === 'fit')[0]!)
    measuringHeld = true
    board.state.nodes = [...NODES, { id: 'late', kind: 'rule', label: 'New rule' }]
    board.exposed.value!.start()
    await flush()
    expect(Number.parseFloat(world.props.style['--flow-scale'])).toBe(flowBoard.FLOW_BOARD_MIN_ZOOM)
    reportBoxes()
    await flush()
    expect(Number.parseFloat(world.props.style['--flow-scale'])).toBe(1)
    expect(onScreen(world, 0, 0)).toEqual([500, 32])
    expect(world.props['data-gliding']).toBe(true)
  })

  it('leaves the panel side free in a right-to-left board', async () => {
    const board = await mount({ selected: 'end' }, { dir: 'rtl' })
    await board.click(board.all(node => node.props['data-value'] === 'fit')[0]!)
    expect(onScreen(board.slot('flow-world')[0]!, 0, 0)[0]).toBe(PANEL_WIDTH + (VIEWPORT.width - PANEL_WIDTH) / 2)
  })

  it('arranges on request, and shows the empty slot for a board without nodes', async () => {
    const board = await mount()
    // The view buttons have a name of their own, not the one of a list's view switch.
    expect(board.all(node => node.props['aria-label'] === 'app.flow.controls')).toHaveLength(1)
    await board.click(board.all(node => node.props['data-value'] === 'arrange')[0]!)
    expect(board.emitted).toEqual([['arrange']])
    board.state.nodes = []
    await flush()
    expect(board.slot('flow-viewport')).toHaveLength(0)
    expect(board.all(node => node.text === 'Nothing yet')).toHaveLength(1)
  })

  it('stops observing the box of a removed node', async () => {
    const board = await mount()
    const removed = board.node('end')
    expect(observed.has(removed)).toBe(true)
    board.state.nodes = NODES.slice(0, 2)
    await flush()
    expect(observed.has(removed)).toBe(false)
  })

  it('measures a node again when its id returns, so the old box is never framed', async () => {
    const board = await mount()
    board.state.nodes = NODES.slice(0, 2)
    await flush()
    measuringHeld = true
    board.state.nodes = NODES
    await flush()
    expect(board.node('end').props['data-measuring']).toBe(true)
  })

  it('renders on the server without a layout', async () => {
    const html = await renderShared('FlowBoard', { nodes: NODES, edges: EDGES, positions: {}, label: 'Journey' }, {}, {
      ...boardOptions({ hydrated: false }),
      stubs: { UTooltip: tooltip },
    })
    expect(html).toContain('role="region"')
    expect(html.match(/data-slot="flow-node"/g)).toHaveLength(3)
    expect(html).not.toContain('data-flow-stop')
  })
})
