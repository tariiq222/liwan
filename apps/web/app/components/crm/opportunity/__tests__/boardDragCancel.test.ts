import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { expect, it, vi } from 'vitest'

function load() {
  const filename = resolve(import.meta.dirname, '../CrmOpportunityBoard.vue')
  const source = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'board' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const unmount: (() => void)[] = []
  const bindings = {
    _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, nextTick: Vue.nextTick,
    onBeforeUnmount: (hook: () => void) => unmount.push(hook),
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true), useMe: () => ({ me: Vue.ref({ tz: 'UTC' }) }),
    VueDraggable: {}, CrmCallButton: {}, CrmSourceChip: {}, avatarProps: () => ({}), formatDateTime: () => '', isCallDue: () => false,
  }
  const component = new Function(...Object.keys(bindings), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText)(...Object.values(bindings))
  const props = Vue.reactive({ loading: false, stages: [], items: [] })
  const emit = vi.fn()
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup(props, { emit, expose: () => {} }))
  return { state, props, emit, unmount, stop: () => scope.stop() }
}

const item = { id: 1, stage: { id: 1 } }
const column = { key: '2', stage: { id: 2 }, items: [] }

/** A dragged card over another column: ending the drag reports the drop, as the drag library does. */
function dragged(board: ReturnType<typeof load>) {
  const events: string[] = []
  const card = {
    dispatchEvent: (event: Event) => { events.push(event.type); board.state.onAdd({ data: item }, column); board.state.onLost({ data: item }) },
    ownerDocument: { dispatchEvent: (event: Event) => { events.push(event.type) } },
  }
  board.state.startDrag({ item: card })
  return events
}

it.each(['reload', 'removal'])('cancels a running drag before a %s takes the columns away, moving nothing', async (cause) => {
  const board = load()
  const events = dragged(board)
  if (cause === 'reload') { board.props.loading = true; await Vue.nextTick() }
  else board.unmount.forEach(hook => hook())
  expect(events).toEqual(['dragend', 'touchcancel'])
  expect(board.state.dragging.value).toBe(false)
  expect(board.emit).not.toHaveBeenCalled()
  board.stop()
})

it('leaves a finished drag alone and still reports an ordinary drop', () => {
  const board = load()
  const events = dragged(board)
  board.state.endDrag()
  board.unmount.forEach(hook => hook())
  expect(events).toEqual([])
  board.state.onAdd({ data: item }, column)
  expect(board.emit).toHaveBeenCalledExactlyOnceWith('move', expect.objectContaining({ item, to: column.stage }))
  board.stop()
})
