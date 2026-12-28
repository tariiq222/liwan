import { createVNode, type ComponentInternalInstance } from 'vue'
import * as Vue from 'vue'
import { renderToString } from 'vue/server-renderer'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import { createTaskControlKeys } from '../taskControlKeys'

const control = (key: string, component = {} as ComponentInternalInstance) => Object.assign(createVNode('button', { key }), { component })

describe('task control locale keys', () => {
  it('keeps emitted lifecycle handlers identical across row slot renders so idle controls stay deferred', async () => {
    const filename = resolve(import.meta.dirname, '../TaskTable.vue')
    const { descriptor } = parse(readFileSync(filename, 'utf8'))
    const compiled = compileTemplate({ source: descriptor.template!.content, filename, id: 'control-handlers' })
    expect(compiled.errors).toEqual([])
    const code = ts.transpileModule(compiled.code, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText
    const output = {} as { render: (context: object, cache: unknown[]) => Vue.VNode }
    new Function('require', 'exports', code)(() => Vue, output)
    const controls: Vue.VNode[][] = []
    const Control = Vue.defineComponent({ render: () => Vue.h('button') })
    const task = { id: 101, assignees: [], project: null, personal_stage: null, name: 'Task', description_excerpt: '' }
    const collect = (nodes: Vue.VNode[]): Vue.VNode[] => nodes.flatMap(node => node.type === Control ? [node] : Array.isArray(node.children) ? collect(node.children as Vue.VNode[]) : [])
    const Table = Vue.defineComponent({ setup: (_, { slots }) => () => {
      for (let i = 0; i < 2; i++) {
        controls.push(collect([
          ...slots['state-cell']!({ row: { original: task } }),
          ...slots['priority-cell']!({ row: { original: task } }),
          ...slots['mobile-row']!({ row: task }),
        ]))
      }
      return Vue.h('div')
    } })
    const context = {
      controlKeys: createTaskControlKeys(), locale: 'ar', props: { variant: 'mine' }, items: [], columns: [],
      t: (key: string) => key, rowTo: () => '/tasks/101', TASK_SORT_KEYS: {}, hydrated: true,
      deadlineCellView: () => null,
    }
    const app = Vue.createSSRApp({ render: () => output.render(context, []) })
    app.component('SharedDataTable', Table)
    for (const tag of ['StateMenu', 'PrioritySelect']) app.component(tag, Control)
    const Stub = Vue.defineComponent({ render: () => Vue.h('span') })
    for (const tag of ['UButton', 'NuxtLink', 'RecordNumber', 'TaskDescriptionHint', 'SharedPersonAvatar']) app.component(tag, Stub)
    await renderToString(app)
    expect(controls[0]).toHaveLength(4)
    for (let i = 0; i < 4; i++) {
      expect(controls[0]![i]!.props!.onVnodeMounted).toBe(controls[1]![i]!.props!.onVnodeMounted)
      expect(controls[0]![i]!.props!.onVnodeUnmounted).toBe(controls[1]![i]!.props!.onVnodeUnmounted)
    }
  })

  it('replaces idle SSR controls but preserves a mounted mutation observer across locale changes', () => {
    const keys = createTaskControlKeys()
    const arabic = keys.key('state', 101, 'ar')
    expect(keys.key('state', 101, 'en')).not.toBe(arabic)
    keys.mounted(control(arabic))
    expect(keys.key('state', 101, 'en')).toBe(arabic)
    expect(keys.key('priority', 101, 'en')).not.toBe(keys.key('priority', 101, 'ar'))
    expect(keys.key('mobile-state', 101, 'en')).not.toBe(keys.key('mobile-state', 101, 'ar'))
    expect(keys.key('state', 102, 'en')).not.toBe(keys.key('state', 102, 'ar'))
  })

  it('releases unmounted controls without letting an old instance erase its replacement', () => {
    const keys = createTaskControlKeys()
    const old = control(keys.key('state', 101, 'ar'))
    keys.mounted(old)
    keys.unmounted(old)
    const replacement = control(keys.key('state', 101, 'en'))
    keys.mounted(replacement)
    keys.unmounted(old)
    expect(keys.key('state', 101, 'ar')).toBe(replacement.key)
    const sameLocaleReplacement = control(replacement.key as string)
    keys.mounted(sameLocaleReplacement)
    keys.unmounted(replacement)
    expect(keys.key('state', 101, 'ar')).toBe(sameLocaleReplacement.key)
    keys.unmounted(control(sameLocaleReplacement.key as string, sameLocaleReplacement.component!))
    expect(keys.key('state', 101, 'ar')).toBe(old.key)
  })

  it('keeps table lifetimes isolated', () => {
    const first = createTaskControlKeys()
    const second = createTaskControlKeys()
    first.mounted(control(first.key('state', 101, 'ar')))
    expect(first.key('state', 101, 'en')).not.toBe(second.key('state', 101, 'en'))
  })
})
